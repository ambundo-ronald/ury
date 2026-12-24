import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@ury/ui';
import { Button } from '@ury/ui';
import { Spinner } from '@ury/ui';
import { call, db, formatCurrency } from '@ury/core';
import { t } from '../i18n';
import { usePOSStore } from '../store/pos-store';
import { useRootStore } from '../store/root-store';
import ClosingPaymentTable from './ClosingPaymentTable';
import ChecklistGateDialog from './ChecklistGateDialog';
import { getChecklist } from '../lib/checklist-api';
import { signOutAfterShift } from '../lib/station';
import {
  getOpenPosOpeningEntries,
  getSubCashierPosInvoices,
  getMainCashierPosInvoices,
  createSubPosClosing,
  submitSubPosClosing,
  createPosClosingEntry,
  submitPosClosingEntry,
  type OpenPosOpeningEntry,
  type POSClosingInvoice,
  type ClosingPaymentSummary,
} from '../lib/pos-closing-api';
import {
  explainCloseError,
  getCloseState,
  getUnfinishedClose,
  retryClose,
  waitForClose,
  type CloseProblem,
  type CloseState,
} from '../lib/close-status';

interface POSClosingDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * Extension point for the CLOSING checklist gate (task E3). Called after
   * the cashier clears the Closing checklist (post successful POS close
   * submission), right before the dialog itself closes.
   */
  onClosingSubmitted?: () => void | Promise<void>;
}

interface OpeningBalanceDetail {
  mode_of_payment: string;
  opening_amount: number;
}

interface OpeningEntryDoc {
  name: string;
  balance_details?: OpeningBalanceDetail[];
}

const pad = (value: number) => String(value).padStart(2, '0');

/** Formats a Date as 'YYYY-MM-DD HH:mm:ss', matching the backend's expected format. */
function formatDateTime(date: Date): string {
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}

function formatDate(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function formatTime(date: Date): string {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/**
 * Extracts a human-readable message from a Frappe API error, unwrapping
 * `_server_messages` when present (e.g. frappe.throw("Submit/Delete Draft
 * Invoices") raised by SubPOSClosing.validate()). Falls back to the error's
 * own message, then to a generic string.
 */
function extractServerErrorMessage(error: unknown, fallback: string): string {
  if (error && typeof error === 'object' && '_server_messages' in error) {
    const raw = (error as { _server_messages?: unknown })._server_messages;
    if (typeof raw === 'string') {
      try {
        const messages = JSON.parse(raw);
        const first = JSON.parse(messages[0]);
        if (first?.message) return first.message as string;
      } catch {
        // fall through to other extraction strategies
      }
    }
  }
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

interface AggregatedTotals {
  grandTotal: number;
  netTotal: number;
  totalQty: number;
}

/**
 * Aggregates raw POS Invoice dicts into closing totals and per-mode expected
 * amounts, faithfully porting the logic in
 * ury/ury/doctype/sub_pos_closing/sub_pos_closing.js (refresh_payments /
 * set_form_data): sums grand_total/net_total/total_qty, and for each
 * payment subtracts the invoice's change_amount when the payment account
 * matches account_for_change_amount before accumulating by mode_of_payment.
 */
function aggregateInvoices(invoices: POSClosingInvoice[]): {
  totals: AggregatedTotals;
  expectedByMode: Record<string, number>;
} {
  const totals: AggregatedTotals = { grandTotal: 0, netTotal: 0, totalQty: 0 };
  const expectedByMode: Record<string, number> = {};

  invoices.forEach((invoice) => {
    totals.grandTotal += Number(invoice.grand_total) || 0;
    totals.netTotal += Number(invoice.net_total) || 0;
    totals.totalQty += Number(invoice.total_qty) || 0;

    (invoice.payments || []).forEach((payment) => {
      let amount = Number(payment.amount) || 0;
      if (payment.account === invoice.account_for_change_amount) {
        amount -= Number(invoice.change_amount) || 0;
      }
      expectedByMode[payment.mode_of_payment] =
        (expectedByMode[payment.mode_of_payment] || 0) + amount;
    });
  });

  return { totals, expectedByMode };
}

function buildRows(
  openingBalances: OpeningBalanceDetail[],
  expectedByMode: Record<string, number>
): ClosingPaymentSummary[] {
  const rows = new Map<string, ClosingPaymentSummary>();

  openingBalances.forEach((detail) => {
    rows.set(detail.mode_of_payment, {
      mode_of_payment: detail.mode_of_payment,
      opening_amount: Number(detail.opening_amount) || 0,
      expected_amount: 0,
      closing_amount: 0,
      difference: 0,
    });
  });

  Object.entries(expectedByMode).forEach(([mode, expected]) => {
    const existing = rows.get(mode);
    if (existing) {
      existing.expected_amount = expected;
    } else {
      rows.set(mode, {
        mode_of_payment: mode,
        opening_amount: 0,
        expected_amount: expected,
        closing_amount: 0,
        difference: 0,
      });
    }
  });

  return Array.from(rows.values());
}

const POSClosingDialog = ({ open, onOpenChange, onClosingSubmitted }: POSClosingDialogProps) => {
  const { posProfile } = usePOSStore();
  const { user } = useRootStore();

  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [openingEntry, setOpeningEntry] = useState<OpenPosOpeningEntry | null>(null);
  const [isSubCashier, setIsSubCashier] = useState(false);
  const [periodEndDate, setPeriodEndDate] = useState<Date>(new Date());
  const [invoiceCount, setInvoiceCount] = useState(0);
  const [totals, setTotals] = useState<AggregatedTotals>({ grandTotal: 0, netTotal: 0, totalQty: 0 });
  const [rows, setRows] = useState<ClosingPaymentSummary[]>([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  // Set once the close submission (Sub POS Closing / POS Closing Entry) has
  // succeeded. Per plan decision D8, the Closing checklist gate hangs off
  // this success -- not off validatePOSClose() -- so it renders in place of
  // the closing form until the cashier clears it.
  const [showClosingChecklist, setShowClosingChecklist] = useState(false);
  // Modes the cashier has explicitly entered a closing amount for (Fix 2:
  // a blank input must not silently count as "reviewed and zero").
  const [touchedModes, setTouchedModes] = useState<Set<string>>(new Set());
  // Tracks a create-but-not-yet-submitted Sub POS Closing / POS Closing
  // Entry doc name so a retry after a failed submit re-submits the same
  // doc instead of creating a duplicate draft (Fix 3). Cleared only on
  // final success or explicit cancel/dismiss of the dialog.
  // Set once the closing is submitted: shows "Shift closed" with an optional
  // printed shift report before moving on.
  const [closedDoc, setClosedDoc] = useState<{ name: string; kind: 'sub' | 'main' } | null>(null);
  const [pendingCloseDoc, setPendingCloseDoc] = useState<{
    name: string;
    kind: 'sub' | 'main';
  } | null>(null);
  // Lightweight "Are you sure?" step before the irreversible submit call
  // actually fires (Fix 6).
  const [showConfirm, setShowConfirm] = useState(false);
  // The close was submitted but ERPNext could not merge the shift's bills:
  // the shift is still open. Shown instead of the form until it is fixed.
  const [failedClose, setFailedClose] = useState<{ name: string; problem: CloseProblem } | null>(null);
  // The background merge is still running after two minutes.
  const [queuedClose, setQueuedClose] = useState<string | null>(null);
  // Waiting for the background merge after submit or retry.
  const [isFinishing, setIsFinishing] = useState(false);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = open;
    return () => {
      alive.current = false;
    };
  }, [open]);

  /** Shows the outcome of a submitted POS Closing Entry. */
  const settleClose = (state: CloseState) => {
    setPendingCloseDoc(null);
    setFailedClose(null);
    setQueuedClose(null);
    if (state.status === 'Submitted') {
      setClosedDoc({ name: state.name, kind: 'main' });
    } else if (state.status === 'Failed') {
      setFailedClose({ name: state.name, problem: explainCloseError(state.error_message) });
    } else if (state.status === 'Queued') {
      setQueuedClose(state.name);
    } else {
      setSubmitError(t('pos_closing.submit_failed'));
    }
  };

  /** Waits for the background merge of a submitted close, then shows the outcome. */
  const followClose = async (name: string) => {
    setIsFinishing(true);
    try {
      settleClose(await waitForClose(name, () => !alive.current));
    } finally {
      setIsFinishing(false);
    }
  };

  const loadClosingDetails = useCallback(async () => {
    if (!posProfile || !user) return;

    setIsLoading(true);
    setLoadError(null);
    setSubmitError(null);

    try {
      const openEntries = await getOpenPosOpeningEntries(posProfile.name);
      // A manager may close the open session for the cashier who opened it
      // (e.g. the cashier has left); everyone else closes only their own.
      const ownEntry =
        openEntries.find((entry) => entry.user === user.name) ??
        (posProfile.capabilities?.isManager ? openEntries[0] : undefined) ??
        null;

      if (!ownEntry) {
        setOpeningEntry(null);
        setLoadError(t('pos_closing.no_open_entry'));
        return;
      }
      setOpeningEntry(ownEntry);

      // A close of this shift that failed (or is still running) in the
      // background: show it instead of letting the cashier start another.
      setFailedClose(null);
      setQueuedClose(null);
      try {
        const unfinished = await getUnfinishedClose(ownEntry.name);
        if (unfinished) settleClose(unfinished);
      } catch (statusError) {
        console.error('Failed to check for an unfinished close:', statusError);
      }

      // Multi-cashier mode + current user is not the POS Profile's main
      // cashier => this session closes via Sub POS Closing.
      //
      // Fix 4: do NOT trust the cached posProfile.owner from the store for
      // this decision. `ury.ury_pos.api.getPosProfile` (already whitelisted,
      // already used elsewhere -- see lib/pos-profile-api.ts) is the
      // authoritative source: it derives `owner` from the POS Profile's
      // `applicable_for_users` child table row with `custom_main_cashier`
      // set, which is the same signal the Opening flow's
      // `_get_main_cashier_status` helper uses. Calling it fresh here (it
      // takes no args and resolves the profile from the user's own branch,
      // same as the store's cached copy) avoids relying on a POS Profile
      // snapshot that may have been cached in sessionStorage since session
      // start and could be stale if main-cashier assignment changed since.
      let subCashier = false;
      if (posProfile.multiple_cashier === 1) {
        try {
          const profileStatus = await call.get<{
            message: { owner: string; multiple_cashier: number };
          }>('ury.ury_pos.api.getPosProfile');
          subCashier = profileStatus.message.multiple_cashier === 1
            && profileStatus.message.owner !== user.name;
        } catch (statusError) {
          console.error('Failed to resolve main-cashier status, falling back to cached profile:', statusError);
          subCashier = posProfile.owner !== user.name;
        }
      }
      setIsSubCashier(subCashier);

      const now = new Date();
      setPeriodEndDate(now);
      const end = formatDateTime(now);

      const [invoices, openingDoc] = await Promise.all([
        subCashier
          ? getSubCashierPosInvoices(ownEntry.period_start_date, end, posProfile.name, ownEntry.user)
          : getMainCashierPosInvoices(ownEntry.period_start_date, end, posProfile.name, ownEntry.user),
        db.getDoc<OpeningEntryDoc>('POS Opening Entry', ownEntry.name),
      ]);

      setInvoiceCount(invoices.length);
      const { totals: aggregatedTotals, expectedByMode } = aggregateInvoices(invoices);
      setTotals(aggregatedTotals);
      setRows(buildRows(openingDoc?.balance_details ?? [], expectedByMode));
      setTouchedModes(new Set());
    } catch (error) {
      console.error('Failed to load POS closing details:', error);
      setLoadError(extractServerErrorMessage(error, t('pos_closing.load_failed')));
    } finally {
      setIsLoading(false);
    }
  }, [posProfile, user]);

  useEffect(() => {
    if (!open) return;
    setSubmitError(null);
    loadClosingDetails();
  }, [open, loadClosingDetails]);

  const handleRowChange = (modeOfPayment: string, closingAmount: number) => {
    setRows((prev) =>
      prev.map((row) =>
        row.mode_of_payment === modeOfPayment ? { ...row, closing_amount: closingAmount } : row
      )
    );
    setTouchedModes((prev) => {
      if (prev.has(modeOfPayment)) return prev;
      const next = new Set(prev);
      next.add(modeOfPayment);
      return next;
    });
  };

  const handleOpenChange = (next: boolean) => {
    // While the bills merge in the background the cashier may walk away: the
    // close screen picks the outcome up again next time it opens.
    if (isSubmitting && !isFinishing) return;
    if (!next) {
      // Explicit cancel/dismiss (Fix 3): a create-but-not-submitted draft
      // is intentionally left as-is server-side, but we stop tracking it
      // here since the user is walking away from this attempt.
      setPendingCloseDoc(null);
      setShowConfirm(false);
    }
    onOpenChange(next);
  };

  // Fix 2: submission-blocking validation. Every row must be explicitly
  // touched (not just numerically non-zero, since a blank input silently
  // becomes 0), and the total closing amount across all rows must be
  // non-zero so an all-zero close can't slip through unnoticed.
  const validation = useMemo(() => {
    if (rows.length === 0) {
      return { isValid: false, blockingMessage: null as string | null, warningMessage: null as string | null };
    }

    const untouchedCount = rows.filter((row) => !touchedModes.has(row.mode_of_payment)).length;
    const totalClosing = rows.reduce((sum, row) => sum + row.closing_amount, 0);

    const zeroRowsWithActivity = rows.filter(
      (row) =>
        touchedModes.has(row.mode_of_payment) &&
        row.closing_amount === 0 &&
        (row.opening_amount !== 0 || row.expected_amount !== 0)
    );

    // An all-zero count is only suspicious when money was expected: a shift
    // with no float and no takings (e.g. a short handover shift) closes at zero.
    const totalExpected = rows.reduce((sum, row) => sum + row.opening_amount + row.expected_amount, 0);

    let blockingMessage: string | null = null;
    if (untouchedCount > 0) {
      blockingMessage = t('pos_closing.validation_missing_rows');
    } else if (totalClosing === 0 && totalExpected !== 0) {
      blockingMessage = t('pos_closing.validation_all_zero');
    }

    const warningMessage =
      !blockingMessage && zeroRowsWithActivity.length > 0
        ? t('pos_closing.validation_zero_row_warning')
        : null;

    return { isValid: !blockingMessage, blockingMessage, warningMessage };
  }, [rows, touchedModes]);

  const handleRequestSubmit = () => {
    if (!validation.isValid) return;
    setShowConfirm(true);
  };

  const handleConfirmSubmit = async () => {
    if (!openingEntry || !posProfile || !user) return;

    setShowConfirm(false);
    setIsSubmitting(true);
    setSubmitError(null);

    const paymentReconciliation = rows.map((row) => ({
      mode_of_payment: row.mode_of_payment,
      opening_amount: row.opening_amount,
      expected_amount: row.expected_amount,
      closing_amount: row.closing_amount,
      // Positive = overage, negative = shortage. Must match the display
      // convention in ClosingPaymentTable (Fix 1).
      difference: row.closing_amount - row.expected_amount,
    }));

    // Fix 3: if a previous attempt already created the draft doc but the
    // submit call then failed, reuse that doc instead of creating another
    // draft on retry.
    const kind: 'sub' | 'main' = pendingCloseDoc?.kind ?? (isSubCashier ? 'sub' : 'main');

    let docName = pendingCloseDoc?.name;
    try {
      if (!docName) {
        if (kind === 'sub') {
          const doc = await createSubPosClosing({
            pos_profile: posProfile.name,
            pos_opening_entry: openingEntry.name,
            user: openingEntry.user,
            period_start_date: openingEntry.period_start_date,
            period_end_date: formatDateTime(periodEndDate),
            payment_reconciliation: paymentReconciliation,
            grand_total: totals.grandTotal,
            net_total: totals.netTotal,
            total_quantity: totals.totalQty,
          });
          docName = doc.name;
        } else {
          const doc = await createPosClosingEntry({
            pos_profile: posProfile.name,
            pos_opening_entry: openingEntry.name,
            user: openingEntry.user,
            company: posProfile.company,
            period_start_date: openingEntry.period_start_date,
            period_end_date: formatDateTime(periodEndDate),
            posting_date: formatDate(periodEndDate),
            posting_time: formatTime(periodEndDate),
            payment_reconciliation: paymentReconciliation,
            grand_total: totals.grandTotal,
            net_total: totals.netTotal,
            total_quantity: totals.totalQty,
          });
          docName = doc.name;
        }
        // Persist immediately -- if the submit call below throws, a retry
        // must skip straight to submitting this doc rather than creating
        // a second draft.
        setPendingCloseDoc({ name: docName, kind });
      }

      if (kind === 'sub') {
        await submitSubPosClosing(docName);
        // Final success -- stop tracking the draft, and offer the shift report.
        setPendingCloseDoc(null);
        setClosedDoc({ name: docName, kind });
      } else {
        await submitPosClosingEntry(docName);
        // Submitted, but the bills may still be merging in the background,
        // and that can fail: wait for the real outcome.
        await followClose(docName);
      }
    } catch (error) {
      console.error('Failed to submit POS closing:', error);
      // ERPNext keeps a submitted, failed entry even when the error comes
      // back on the submit call itself (fewer than ten bills).
      const failedName = kind === 'main' ? docName : undefined;
      let state: CloseState | null = null;
      if (failedName) {
        try {
          state = await getCloseState(failedName);
        } catch {
          state = null;
        }
      }
      if (state && state.docstatus === 1) {
        settleClose(state);
      } else {
        setSubmitError(extractServerErrorMessage(error, t('pos_closing.submit_failed')));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  /** Runs the failed close again on the same entry (no new closing entry). */
  const handleRetryClose = async () => {
    if (!failedClose) return;
    setIsSubmitting(true);
    setSubmitError(null);
    try {
      const state = await retryClose(failedClose.name);
      if (state.status === 'Queued') {
        setFailedClose(null);
        await followClose(state.name);
      } else {
        settleClose(state);
      }
    } catch (error) {
      console.error('Failed to retry POS close:', error);
      setSubmitError(extractServerErrorMessage(error, t('pos_closing.submit_failed')));
    } finally {
      setIsSubmitting(false);
    }
  };

  /** The background merge was still running: look again. */
  const handleCheckAgain = async () => {
    if (!queuedClose) return;
    setSubmitError(null);
    try {
      await followClose(queuedClose);
    } catch (error) {
      setSubmitError(extractServerErrorMessage(error, t('pos_closing.submit_failed')));
    }
  };

  /** Optional: the shift report is the closing document's print view. */
  const printShiftReport = () => {
    if (!closedDoc) return;
    const doctype = closedDoc.kind === 'sub' ? 'Sub POS Closing' : 'POS Closing Entry';
    window.open(
      `/printview?doctype=${encodeURIComponent(doctype)}&name=${encodeURIComponent(closedDoc.name)}&trigger_print=1`,
      '_blank'
    );
  };

  const finishAfterClose = async () => {
    try {
      // Gate on the Closing checklist before notifying the parent and
      // dismissing the dialog.
      if (posProfile?.name) {
        try {
          const { logStatus } = await getChecklist(posProfile.name, 'Closing');
          if (logStatus !== 'Complete') {
            setShowClosingChecklist(true);
          } else {
            await finishClosing();
          }
        } catch (error) {
          console.error('Failed to check closing checklist status:', error);
          setShowClosingChecklist(true);
        }
      } else {
        await finishClosing();
      }
    } finally {
      setClosedDoc(null);
    }
  };

  /** Closed: tell the parent; a cashier who closed their own shift is signed out
   *  so the next cashier signs in and opens theirs. A manager closing someone
   *  else's shift stays signed in. */
  const finishClosing = async () => {
    const ownShift = !!openingEntry && !!user && openingEntry.user === user.name;
    await onClosingSubmitted?.();
    onOpenChange(false);
    if (ownShift) await signOutAfterShift();
  };

  const handleClosingChecklistComplete = async () => {
    setShowClosingChecklist(false);
    await finishClosing();
  };

  // Fix 5: the underlying POS Closing doc is already submitted by the time
  // the checklist gate renders -- completing the checklist itself is just
  // post-close housekeeping, so give the cashier a way out instead of
  // trapping them if they can't finish it right now.
  const handleSkipClosingChecklist = async () => {
    setShowClosingChecklist(false);
    await finishClosing();
  };

  const hasRows = useMemo(() => rows.length > 0, [rows]);

  if (showClosingChecklist && posProfile?.name) {
    return (
      <>
        <ChecklistGateDialog
          posProfile={posProfile.name}
          checklistType="Closing"
          onComplete={handleClosingChecklistComplete}
        />
        {/*
          Fix 5: the POS Closing doc is already submitted at this point --
          ChecklistGateDialog is otherwise a non-dismissible full-screen
          overlay (z-50) with no way out except finishing every mandatory
          item. Render an escape hatch above it so the cashier isn't
          stranded if they can't complete the checklist right now.
        */}
        <div className="fixed inset-x-0 bottom-6 z-[60] flex justify-center px-4">
          <div className="flex flex-wrap items-center justify-center gap-3 rounded-lg border border-gray-200 bg-white px-4 py-3 shadow-xl">
            <p className="text-sm text-gray-700">{t('pos_closing.checklist_skip_hint')}</p>
            <Button variant="outline" size="sm" onClick={handleSkipClosingChecklist}>
              {t('pos_closing.checklist_skip')}
            </Button>
          </div>
        </div>
      </>
    );
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent
        variant="xlarge"
        size="4xl"
        onClose={() => handleOpenChange(false)}
        className="max-h-[90vh] overflow-y-auto"
      >
        <DialogHeader>
          <DialogTitle>{t('pos_closing.title')}</DialogTitle>
          <DialogDescription>
            {openingEntry && openingEntry.user !== user?.name
              ? t('pos_closing.closing_for', { user: openingEntry.user_full_name || openingEntry.user })
              : t('pos_closing.description')}
          </DialogDescription>
        </DialogHeader>

        <div className="px-6 pb-4">
          {closedDoc ? (
            <div className="py-8 text-center">
              <p className="text-lg font-semibold text-gray-900">{t('pos_closing.closed_title')}</p>
              <p className="mt-1 text-sm text-gray-600">{t('pos_closing.closed_message')}</p>
            </div>
          ) : isFinishing ? (
            <div className="flex items-center justify-center py-12">
              <Spinner message={t('pos_closing.finishing')} />
            </div>
          ) : failedClose ? (
            <div className="rounded-lg border-2 border-red-300 bg-red-50 p-5">
              <p className="text-lg font-bold text-red-700">{t('pos_closing.failed_title')}</p>
              <p className="mt-1 text-sm text-red-700">{t('pos_closing.failed_intro')}</p>
              <div className="mt-4 space-y-3">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
                    {t('pos_closing.what_happened')}
                  </p>
                  <p className="mt-0.5 text-base font-semibold text-gray-900">{failedClose.problem.title}</p>
                </div>
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">
                    {t('pos_closing.how_to_fix')}
                  </p>
                  <p className="mt-0.5 text-sm text-gray-800">{failedClose.problem.fix}</p>
                </div>
                {failedClose.problem.detail && (
                  <details className="rounded border border-red-200 bg-white p-2 text-xs text-gray-600">
                    <summary className="cursor-pointer font-medium">
                      {t('pos_closing.technical')} ({failedClose.name})
                    </summary>
                    <p className="mt-1 whitespace-pre-wrap break-words">{failedClose.problem.detail}</p>
                  </details>
                )}
              </div>
            </div>
          ) : queuedClose ? (
            <div className="rounded-lg border-2 border-amber-300 bg-amber-50 p-5">
              <p className="text-lg font-bold text-amber-800">{t('pos_closing.still_queued_title')}</p>
              <p className="mt-1 text-sm text-amber-800">{t('pos_closing.still_queued_message')}</p>
              <p className="mt-2 text-xs text-gray-500">{queuedClose}</p>
            </div>
          ) : isLoading ? (
            <div className="flex items-center justify-center py-12">
              <Spinner message={t('pos_closing.loading')} />
            </div>
          ) : loadError ? (
            <p className="py-8 text-center text-sm text-red-600">{loadError}</p>
          ) : (
            <>
              <div className="mb-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div className="rounded-lg border border-gray-200 p-3">
                  <p className="text-xs text-gray-500">{t('pos_closing.grand_total')}</p>
                  <p className="text-lg font-semibold text-gray-900">
                    {formatCurrency(totals.grandTotal)}
                  </p>
                </div>
                <div className="rounded-lg border border-gray-200 p-3">
                  <p className="text-xs text-gray-500">{t('pos_closing.net_total')}</p>
                  <p className="text-lg font-semibold text-gray-900">
                    {formatCurrency(totals.netTotal)}
                  </p>
                </div>
                <div className="rounded-lg border border-gray-200 p-3">
                  <p className="text-xs text-gray-500">{t('pos_closing.total_qty')}</p>
                  <p className="text-lg font-semibold text-gray-900">{totals.totalQty}</p>
                </div>
                <div className="rounded-lg border border-gray-200 p-3">
                  <p className="text-xs text-gray-500">{t('pos_closing.total_invoices')}</p>
                  <p className="text-lg font-semibold text-gray-900">{invoiceCount}</p>
                </div>
              </div>

              {hasRows ? (
                <ClosingPaymentTable
                  rows={rows}
                  touchedModes={touchedModes}
                  onChange={handleRowChange}
                />
              ) : (
                <p className="py-8 text-center text-sm text-gray-500">
                  {t('pos_closing.no_invoices')}
                </p>
              )}

              {hasRows && validation.blockingMessage && (
                <p className="mt-3 text-sm font-medium text-amber-700">
                  {validation.blockingMessage}
                </p>
              )}
              {hasRows && !validation.blockingMessage && validation.warningMessage && (
                <p className="mt-3 text-sm font-medium text-amber-700">
                  {validation.warningMessage}
                </p>
              )}
            </>
          )}
        </div>

        {submitError && (
          <p className="px-6 pb-2 text-sm font-medium text-red-600">{submitError}</p>
        )}

        {closedDoc ? (
          <DialogFooter>
            <Button variant="outline" onClick={printShiftReport}>
              {t('pos_closing.print_report')}
            </Button>
            <Button onClick={finishAfterClose}>{t('pos_closing.done')}</Button>
          </DialogFooter>
        ) : failedClose || queuedClose || isFinishing ? (
          <DialogFooter>
            <Button variant="outline" onClick={() => handleOpenChange(false)} disabled={isSubmitting && !isFinishing}>
              {t('pos_closing.keep_working')}
            </Button>
            {failedClose ? (
              <Button onClick={handleRetryClose} disabled={isSubmitting || isFinishing}>
                {isSubmitting ? t('pos_closing.retrying') : t('pos_closing.try_again')}
              </Button>
            ) : (
              <Button onClick={handleCheckAgain} disabled={isFinishing}>
                {t('pos_closing.check_again')}
              </Button>
            )}
          </DialogFooter>
        ) : (
        <DialogFooter>
          <Button variant="outline" onClick={() => handleOpenChange(false)} disabled={isSubmitting}>
            {t('common.cancel')}
          </Button>
          <Button
            onClick={handleRequestSubmit}
            disabled={isSubmitting || isLoading || !!loadError || !openingEntry || !hasRows || !validation.isValid}
          >
            {isSubmitting ? t('pos_closing.submitting') : t('pos_closing.submit')}
          </Button>
        </DialogFooter>
        )}
      </DialogContent>

      {showConfirm && (
        <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/50 px-4">
          <div className="w-full max-w-sm rounded-lg bg-white p-6 shadow-xl">
            <h3 className="text-lg font-semibold text-gray-900">
              {t('pos_closing.confirm_title')}
            </h3>
            <p className="mt-2 text-sm text-gray-600">{t('pos_closing.confirm_message')}</p>
            <div className="mt-6 flex justify-end gap-3">
              <Button
                variant="outline"
                onClick={() => setShowConfirm(false)}
                disabled={isSubmitting}
              >
                {t('pos_closing.confirm_back')}
              </Button>
              <Button onClick={handleConfirmSubmit} disabled={isSubmitting}>
                {isSubmitting ? t('pos_closing.submitting') : t('pos_closing.confirm_submit')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </Dialog>
  );
};

export default POSClosingDialog;
