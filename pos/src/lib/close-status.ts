/**
 * What happened to a POS close, and what to tell the cashier.
 *
 * ERPNext merges the shift's bills into Sales Invoices after the POS Closing
 * Entry is submitted, in a background job when there are ten or more. A
 * failure there used to go unseen: the shift stayed open and the cashier was
 * signed out as if it had closed. Backend: ury/ury/closing_status.py.
 */

import { call } from '@ury/core';
import { t } from '../i18n';

export interface CloseState {
  name: string;
  status: 'Draft' | 'Queued' | 'Submitted' | 'Failed' | 'Cancelled';
  docstatus: number;
  pos_opening_entry: string;
  error_message: string;
}

export interface CloseProblem {
  /** What stopped the close, in plain words. */
  title: string;
  /** What to do about it. */
  fix: string;
  /** ERPNext's own message, as plain text, for the manager. */
  detail: string;
}

export async function getCloseState(name: string): Promise<CloseState> {
  const res = await call.get<{ message: CloseState }>('ury.ury.closing_status.get_closing_status', { name });
  return res.message;
}

/** A queued or failed close of this still-open session, if there is one. */
export async function getUnfinishedClose(posOpeningEntry: string): Promise<CloseState | null> {
  const res = await call.get<{ message: CloseState | null }>('ury.ury.closing_status.unfinished_close', {
    pos_opening_entry: posOpeningEntry,
  });
  return res.message ?? null;
}

export async function retryClose(name: string): Promise<CloseState> {
  const res = await call.post<{ message: CloseState }>('ury.ury.closing_status.retry_close', { name });
  return res.message;
}

const POLL_MS = 2000;
const POLL_LIMIT_MS = 120000;

/**
 * Waits while the close is queued. Resolves with the last state seen: Submitted,
 * Failed, or still Queued when the background job takes longer than two minutes.
 */
export async function waitForClose(name: string, isCancelled: () => boolean = () => false): Promise<CloseState> {
  const started = Date.now();
  let state = await getCloseState(name);
  while (state.status === 'Queued' && Date.now() - started < POLL_LIMIT_MS && !isCancelled()) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    state = await getCloseState(name);
  }
  return state;
}

/** ERPNext messages carry HTML (links, lists): keep the words only. */
export function plainText(message: string): string {
  let text = message;
  // A list of messages may come JSON-encoded.
  if (text.trim().startsWith('[')) {
    try {
      const list = JSON.parse(text);
      if (Array.isArray(list)) text = list.join(' ');
    } catch {
      // not JSON: use as is
    }
  }
  return text
    .replace(/<\/?(li|br|ul|ol|p|div)[^>]*>/gi, ' ')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\s+/g, ' ')
    .trim();
}

type Rule = { match: RegExp; explain: (m: RegExpMatchArray) => Omit<CloseProblem, 'detail'> };

const RULES: Rule[] = [
  {
    match: /Valuation Rate for the Item (.+?), is required/i,
    explain: (m) => ({
      title: t('close_problem.valuation_title', { item: m[1].trim() }),
      fix: t('close_problem.valuation_fix', { item: m[1].trim() }),
    }),
  },
  {
    match: /([\d.,]+) units? of (?:Item )?(.+?) (?:needed|are needed) in (?:Warehouse )?(.+?) (?:on|to complete)/i,
    explain: (m) => ({
      title: t('close_problem.stock_title', { qty: m[1], item: m[2].trim(), warehouse: m[3].trim() }),
      fix: t('close_problem.stock_fix', { item: m[2].trim(), warehouse: m[3].trim() }),
    }),
  },
  {
    match: /Cannot link cancelled document: (.+?): (\S+)/i,
    explain: (m) => ({
      title: t('close_problem.cancelled_link_title', { doc: m[2].replace(/[.,]$/, ''), field: m[1].trim() }),
      fix: t('close_problem.cancelled_link_fix', { doc: m[2].replace(/[.,]$/, ''), field: m[1].trim() }),
    }),
  },
  {
    match: /Scheduler (is )?inactive/i,
    explain: () => ({ title: t('close_problem.scheduler_title'), fix: t('close_problem.scheduler_fix') }),
  },
  {
    match: /POS Invoice (\S+) (has been|is) (not submitted|Draft|Cancelled)/i,
    explain: (m) => ({
      title: t('close_problem.bill_state_title', { bill: m[1], state: m[3] }),
      fix: t('close_problem.bill_state_fix', { bill: m[1] }),
    }),
  },
  {
    match: /(Accounting Period|closed accounting period|Books have been closed|frozen)/i,
    explain: () => ({ title: t('close_problem.period_title'), fix: t('close_problem.period_fix') }),
  },
  {
    match: /(Please set|Please enter|is mandatory|Missing).{0,80}(Account|Cost Center)/i,
    explain: () => ({ title: t('close_problem.account_title'), fix: t('close_problem.account_fix') }),
  },
];

/** Turns ERPNext's error into what stopped the close and how to fix it. */
export function explainCloseError(message: string): CloseProblem {
  const detail = plainText(message || '');
  for (const rule of RULES) {
    const m = detail.match(rule.match);
    if (m) return { ...rule.explain(m), detail };
  }
  return { title: t('close_problem.unknown_title'), fix: t('close_problem.unknown_fix'), detail };
}
