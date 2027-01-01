import React, { useState, useEffect } from 'react';
import { X, Percent, Coins, Smartphone, Check } from 'lucide-react';
import { usePOSStore } from '../store/pos-store';
import { printOrder } from '../lib/print';
import { formatCurrency, call, parseFrappeError } from '@ury/core';
import { Button, Input, Dialog, DialogContent, Textarea, showToast } from '@ury/ui';
import { useManagerApproval } from './ManagerApproval';
import { DEFAULT_PAYMENT_MODE } from '../data/order-types';
import { t } from '../i18n';
import { getMpesaConfig, type MpesaConfig } from '../lib/mpesa-api';
import MpesaPanel, { EMPTY_SELECTION, selectionTotal, type MpesaSelection } from './MpesaPanel';


/** The option the cashier chose for an M-Pesa excess. */
const CHOSEN = '!border-amber-600 !bg-amber-600 !text-white';

interface PaymentDialogProps {
  onClose: () => void;
  grandTotal: number;
  roundedTotal: number;
  invoice: string;
  customer: string;
  posProfile: string;
  table: string | null;
  tableLabel?: string | null;
  cashier: string;
  owner: string;
  fetchOrders: () => Promise<void>;
  clearSelectedOrder: () => void;
  discountPercentage?: number;
  discountAmount?: number;
  /** The customer's mobile number, to suggest for an M-Pesa prompt. */
  customerPhone?: string;
  /** Correcting how an already paid bill was paid (ury/ury/payment_correction.py)
   *  instead of taking payment: `current` says what it was paid with. */
  correction?: { current: string };
}

const PaymentDialog: React.FC<PaymentDialogProps> = ({
  onClose,
  grandTotal,
  roundedTotal,
  invoice,
  customer,
  posProfile,
  table,
  tableLabel,
  cashier,
  owner,
  fetchOrders,
  clearSelectedOrder,
  discountPercentage,
  discountAmount,
  customerPhone,
  correction
}) => {
  const { withApproval } = useManagerApproval();
  const [correctionReason, setCorrectionReason] = useState('');
  const { paymentModes, fetchPaymentModes, posProfile: storePosProfile } = usePOSStore();
  const [isProcessing, setIsProcessing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [discountType] = useState<'percentage'>('percentage'); // Only percentage now
  
  // Calculate effective percentage if only amount is provided (for invoice-level discounts)
  const effectivePercentage = discountPercentage 
    ? discountPercentage 
    : (discountAmount && grandTotal + discountAmount > 0 
        ? (discountAmount / (grandTotal + discountAmount)) * 100 
        : 0);
        
  const [discountValue, setDiscountValue] = useState<string>(effectivePercentage > 0 ? String(effectivePercentage) : '');
  const [appliedDiscount, setAppliedDiscount] = useState<number>(discountAmount || 0); // Only tracking transaction discount!
  const [paymentInputs, setPaymentInputs] = useState<{ [mode: string]: string }>({});
  // M-Pesa (modes of payment of type Phone, through the frappe_mpsa_payments app).
  const [mpesa, setMpesa] = useState<MpesaConfig | null>(null);
  const [mpesaOpen, setMpesaOpen] = useState<string | null>(null);
  const [mpesaSelections, setMpesaSelections] = useState<{ [mode: string]: MpesaSelection }>({});

  useEffect(() => {
    fetchPaymentModes();
  }, [fetchPaymentModes]);

  useEffect(() => {
    if (posProfile) getMpesaConfig(posProfile).then(setMpesa);
  }, [posProfile]);

  const isMpesaMode = (id: string) => Boolean(mpesa?.enabled && mpesa.modes.includes(id));
  const mpesaChosen = (id: string) => selectionTotal(mpesaSelections[id] || EMPTY_SELECTION) > 0;

  // baseTotal represents the amount before any invoice-level discount (like pricing rule or manual discount)
  const baseTotal = grandTotal + (discountAmount || 0);

  const handleApplyDiscount = () => {
    const value = parseFloat(discountValue);
    if (isNaN(value) || value <= 0) {
      setError(t('errors.invalid_discount'));
      return;
    }
    if (value > 100) {
      setError(t('errors.discount_exceeds_max'));
      return;
    }
    const calculatedDiscount = (baseTotal * value) / 100;
    setAppliedDiscount(calculatedDiscount);
    setError(null);
  };

  // Order summary logic
  const subtotal = baseTotal;
  const adjustment = roundedTotal - grandTotal;
  const roundedAdjustment = Math.round(adjustment * 100) / 100;
  const showAdjustment = Math.abs(roundedAdjustment) > 0.001;
  const totalDiscount = appliedDiscount;
  const discountedTotal = Math.max(0, subtotal - totalDiscount);
  // If discount is applied, round up; else, round normally
  const finalTotal = appliedDiscount > 0 ? Math.ceil(discountedTotal) : Math.round(discountedTotal);

  // Calculate split payment total
  const payments = paymentModes
    .map((mode: any) => {
      const id = typeof mode === 'string' ? mode : mode.id;
      const amount = parseFloat(paymentInputs[id] || '');
      if (!(amount > 0)) return null;
      const chosen = mpesaSelections[id];
      if (chosen && selectionTotal(chosen) > 0) {
        // The server checks and claims these M-Pesa payments when the bill is settled.
        return {
          mode_of_payment: id,
          amount,
          mpesa_c2b: chosen.received.map((p) => p.name),
          mpesa_requests: chosen.prompts.map((p) => p.name),
          // Take only this amount and leave the rest on the payment for another bill.
          mpesa_keep_balance: chosen.keepBalance === true,
        };
      }
      return { mode_of_payment: id, amount };
    })
    .filter(Boolean);
  const paymentsTotal = payments.reduce((sum, p: any) => sum + p.amount, 0);
  const shortfall = finalTotal - paymentsTotal;
  const isShort = shortfall > 0.005;

  const finalAdjustment = finalTotal - discountedTotal;
  const roundedFinalAdjustment = Math.round(finalAdjustment * 100) / 100;
  const showFinalAdjustment = Math.abs(roundedFinalAdjustment) > 0.001;

  useEffect(()=>{
    const defaultPaymentModePresent=paymentModes.find((mode)=>mode===DEFAULT_PAYMENT_MODE)
    //only one payment mode should be present, then autofill the final amount, if not do not fill
    const otherPaymentModesNotEntered=Object.keys(paymentInputs).length<=1;
    if(finalTotal && paymentModes && DEFAULT_PAYMENT_MODE && defaultPaymentModePresent && otherPaymentModesNotEntered){
      //check if default payment mode is present in paymentModes
      setPaymentInputs((prev)=>({ 
        ...prev,
        [DEFAULT_PAYMENT_MODE]:String(finalTotal) 
      }))
    }
  },[finalTotal,paymentModes])

  // Helper to calculate remaining balance
  const getRemainingBalance = (currentId: string) => {
    const totalEntered = Object.entries(paymentInputs)
      .filter(([id]) => id !== currentId)
      .reduce((sum, [_, val]) => sum + (parseFloat(val) || 0), 0);
    return Math.max(0, finalTotal - totalEntered);
  };

  // Still to pay by M-Pesa on this mode: the total less every other method except
  // the auto-filled cash (which gives way to M-Pesa).
  const mpesaRemaining = (id: string) => {
    const others = Object.entries(paymentInputs)
      .filter(([mode]) => mode !== id && mode !== DEFAULT_PAYMENT_MODE)
      .reduce((sum, [, val]) => sum + (parseFloat(val) || 0), 0);
    return Math.max(0, finalTotal - others - selectionTotal(mpesaSelections[id] || EMPTY_SELECTION));
  };

  /** What this M-Pesa mode has to cover: the total less every other method but the auto-filled cash. */
  const mpesaDue = (id: string) => {
    const others = Object.entries(paymentInputs)
      .filter(([mode]) => mode !== id && mode !== DEFAULT_PAYMENT_MODE)
      .reduce((sum, [, val]) => sum + (parseFloat(val) || 0), 0);
    return Math.max(0, finalTotal - others);
  };

  /** Received M-Pesa payments chosen for more than the bill: the excess, else 0. */
  const mpesaExcess = (id: string) => {
    const selection = mpesaSelections[id];
    if (!selection || selection.received.length === 0) return 0;
    const excess = selectionTotal(selection) - mpesaDue(id);
    return excess > 0.5 ? excess : 0;
  };

  // The cashier must say what happens to an M-Pesa excess before paying.
  const mpesaChoicePending = paymentModes.some((mode: any) => {
    const id = typeof mode === 'string' ? mode : mode.id;
    return mpesaExcess(id) > 0 && mpesaSelections[id]?.keepBalance === undefined;
  });

  const handleMpesaChange = (id: string, selection: MpesaSelection) => {
    setMpesaSelections((prev) => ({ ...prev, [id]: selection }));
    const chosenTotal = selectionTotal(selection);
    const due = mpesaDue(id);
    // Keeping the balance: this bill takes only what it needs.
    const total = selection.keepBalance && chosenTotal - due > 0.005 ? due : chosenTotal;
    setPaymentInputs((prev) => {
      const next: { [mode: string]: string } = { ...prev, [id]: total > 0 ? String(total) : '' };
      // Cash covers whatever M-Pesa does not.
      if (DEFAULT_PAYMENT_MODE && DEFAULT_PAYMENT_MODE !== id && paymentModes.includes(DEFAULT_PAYMENT_MODE)) {
        const nonCash = Object.entries(next)
          .filter(([mode]) => mode !== DEFAULT_PAYMENT_MODE)
          .reduce((sum, [, val]) => sum + (parseFloat(val) || 0), 0);
        const rest = Math.max(0, finalTotal - nonCash);
        next[DEFAULT_PAYMENT_MODE] = rest > 0 ? String(rest) : '';
      }
      return next;
    });
  };

  // Handler for input focus to auto-fill remaining balance
  const handlePaymentInputFocus = (id: string) => {
    setPaymentInputs(inputs => {
      // Only auto-fill if the field is empty or zero
      if (!inputs[id] || parseFloat(inputs[id]) === 0) {
        const remaining = getRemainingBalance(id);
        return { ...inputs, [id]: remaining > 0 ? String(remaining) : '' };
      }
      return inputs;
    });
  };

  /** Saves the corrected payment lines of a paid bill (reason, and a manager's PIN below manager). */
  const handleCorrection = async () => {
    setIsProcessing(true);
    setError(null);
    try {
      const done = await withApproval(
        (approval) =>
          call.post<{ message: { before: string; after: string } }>('ury.ury.payment_correction.correct_payment', {
            invoice,
            payments,
            reason: correctionReason,
            approval_pin: approval?.pin,
          }),
        { title: t('correct_payment.approval_title') }
      );
      if (done === undefined) return;
      showToast.success(t('correct_payment.done', { after: done.message.after }));
      onClose();
      clearSelectedOrder();
      await fetchOrders();
    } catch (err) {
      console.error('Payment correction failed:', err);
      setError(parseFrappeError(err, t('correct_payment.failed')));
    } finally {
      setIsProcessing(false);
    }
  };

  const handlePayment = async () => {
    if (correction) return handleCorrection();
    setIsProcessing(true);
    setError(null);
    try {
      await call.post('ury.ury.doctype.ury_order.ury_order.make_invoice', {
        additionalDiscount: appliedDiscount > 0 ? appliedDiscount : null,
        cashier,
        customer,
        invoice,
        owner,
        payments,
        pos_profile: posProfile,
        table,
      });
      // Change handed back is not takings: the server records only the cash kept.
      showToast.success(t('payment.success', { amount: formatCurrency(Math.min(paymentsTotal, finalTotal)) }));
      // POS Profile > Print Receipt on Order Complete: the receipt prints at
      // once. Payment is done either way; a print problem only warns.
      const profile = usePOSStore.getState().posProfile;
      if (profile?.print_receipt_on_order_complete && invoice) {
        printOrder({ orderId: invoice, posProfile: profile }).catch((printError) => {
          console.error('Receipt print failed:', printError);
          showToast.error(t('payment.receipt_failed'));
        });
      }
      onClose();
      clearSelectedOrder();
      await fetchOrders();
    } catch (err) {
      console.error('Payment failed:', err);
      // parseFrappeError extracts human-readable message from _server_messages (e.g. stock validation error)
      setError(parseFrappeError(err, t('errors.payment_failed')));
    } finally {
      setIsProcessing(false);
    }
  };

  return (
    <Dialog open={true} onOpenChange={onClose}>
      <DialogContent variant="xlarge" className="bg-white w-full max-w-4xl max-h-dialog-max-h flex flex-col md:flex-row p-0" showCloseButton={false}>
        {/* Left Column - Discount and Payment Mode */}
        <div className="md:w-1/2 p-6 border-b md:border-b-0 md:border-r border-gray-200 overflow-y-auto">
          <div className="flex justify-between items-center mb-6">
            <h2 className="text-2xl font-bold text-gray-900">
              {correction ? t('correct_payment.title', { invoice }) : t('payment.title')}
            </h2>
            <Button
              onClick={onClose}
              variant="ghost"
              size="icon"
              className="p-2"
            >
              <X className="w-5 h-5" />
            </Button>
          </div>

          {correction && (
            <div className="mb-6 space-y-3">
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
                <p className="font-medium">{t('correct_payment.recorded_now', { current: correction.current })}</p>
                <p className="mt-1 text-xs">{t('correct_payment.hint')}</p>
              </div>
              <Textarea
                value={correctionReason}
                onChange={(e) => setCorrectionReason(e.target.value)}
                placeholder={t('correct_payment.reason_placeholder')}
                rows={2}
                disabled={isProcessing}
              />
            </div>
          )}

          {/* Discount Section (conditional): not when correcting a paid bill */}
          {!correction && storePosProfile?.enable_discount === 1 && (
            <div className="space-y-4 mb-6">
              <h3 className="text-lg font-semibold flex items-center gap-2">
                <Percent className="w-5 h-5" />
                {t('payment.apply_discount')}
              </h3>
              <div className="flex gap-2">
                <Input
                  type="number"
                  value={discountValue}
                  onChange={(e) => setDiscountValue(e.target.value)}
                  placeholder={t('payment.discount_placeholder')}
                  size="sm"
                  className="flex-1"
                />
                <Button
                  onClick={handleApplyDiscount}
                  variant="default"
                  size="sm"
                >
                  {t('common.apply')}
                </Button>
              </div>
            </div>
          )}

          {/* Payment Methods Section - Split Payment */}
          <div className="space-y-4 mb-6">
            <h3 className="text-lg font-semibold">{t('payment.payment_methods')}</h3>
            <div className="grid grid-cols-1 gap-3">
              {paymentModes.map((mode: any) => {
                const id = typeof mode === 'string' ? mode : mode.id;
                const mpesaMode = isMpesaMode(id);
                return (
                  <div key={id} className="space-y-2">
                    <div className="flex items-center gap-3">
                      <span className="w-24 font-medium">{typeof mode === 'string' ? mode : mode.name}</span>
                      <Input
                        type="number"
                        min="0"
                        step="0.01"
                        value={paymentInputs[id] || ''}
                        onChange={e => setPaymentInputs(inputs => ({ ...inputs, [id]: e.target.value }))}
                        onFocus={() => handlePaymentInputFocus(id)}
                        placeholder={t('payment.amount_placeholder')}
                        className="flex-1"
                        size="sm"
                        // Picked M-Pesa payments set this amount.
                        disabled={isProcessing || mpesaChosen(id)}
                      />
                      {mpesaMode && (
                        <Button
                          type="button"
                          size="sm"
                          variant={mpesaOpen === id ? 'default' : 'outline'}
                          onClick={() => setMpesaOpen(mpesaOpen === id ? null : id)}
                          disabled={isProcessing}
                        >
                          <Smartphone className="w-4 h-4 me-1" />
                          {t('mpesa.button')}
                        </Button>
                      )}
                    </div>
                    {mpesaMode && mpesaExcess(id) > 0 && (
                      <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 space-y-2">
                        <p className="text-sm font-medium text-amber-900">
                          {t('mpesa.excess_question', {
                            paid: formatCurrency(selectionTotal(mpesaSelections[id])),
                            extra: formatCurrency(mpesaExcess(id)),
                          })}
                        </p>
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className={mpesaSelections[id]?.keepBalance === true ? CHOSEN : undefined}
                            onClick={() => handleMpesaChange(id, { ...mpesaSelections[id], keepBalance: true })}
                            disabled={isProcessing}
                          >
                            {mpesaSelections[id]?.keepBalance === true && <Check className="w-4 h-4 me-1" />}
                            {t('mpesa.keep_balance', { extra: formatCurrency(mpesaExcess(id)) })}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className={mpesaSelections[id]?.keepBalance === false ? CHOSEN : undefined}
                            onClick={() => handleMpesaChange(id, { ...mpesaSelections[id], keepBalance: false })}
                            disabled={isProcessing}
                          >
                            {mpesaSelections[id]?.keepBalance === false && <Check className="w-4 h-4 me-1" />}
                            {t('mpesa.give_change', { extra: formatCurrency(mpesaExcess(id)) })}
                          </Button>
                        </div>
                        {mpesaSelections[id]?.keepBalance === true && (
                          <p className="text-xs text-amber-800">{t('mpesa.keep_balance_hint', { extra: formatCurrency(mpesaExcess(id)) })}</p>
                        )}
                        {mpesaSelections[id]?.keepBalance === false && (
                          <p className="text-xs text-amber-800">{t('mpesa.give_change_hint', { extra: formatCurrency(mpesaExcess(id)) })}</p>
                        )}
                      </div>
                    )}
                    {mpesaMode && mpesaOpen === id && (
                      <MpesaPanel
                        posProfile={posProfile}
                        invoice={invoice}
                        remaining={mpesaRemaining(id)}
                        defaultPhone={customerPhone}
                        // A prompt is for an unpaid bill.
                        canPrompt={Boolean(mpesa?.stk) && !correction}
                        selection={mpesaSelections[id] || EMPTY_SELECTION}
                        onChange={(selection) => handleMpesaChange(id, selection)}
                        disabled={isProcessing}
                      />
                    )}
                  </div>
                );
              })}
            </div>
            <div className="flex justify-between mt-2 text-sm">
              <span className="font-medium">{t('payment.total_entered')}</span>
              <span className={`${isShort ? 'text-amber-700' : 'text-green-600'} font-semibold flex items-center gap-1`}>
                {formatCurrency(paymentsTotal)} / {formatCurrency(finalTotal)}
                {paymentsTotal > finalTotal && (
                  <span className="text-yellow-700 font-semibold">
                    <Coins className="inline w-4 h-4 ml-1 text-yellow-500" />
                    <span className="text-yellow-500 font-bold ml-1">{formatCurrency(paymentsTotal - finalTotal)}</span>
                  </span>
                )}
              </span>
            </div>
            {isShort && (
              <p role="status" className="text-amber-700 text-sm font-medium">
                {t('payment.short_by', { amount: formatCurrency(shortfall) })}
              </p>
            )}
            {paymentsTotal > finalTotal && (
              <p className="text-yellow-700 text-sm font-medium">
                {t('payment.change_due', { amount: formatCurrency(paymentsTotal - finalTotal) })}
              </p>
            )}
          </div>
        </div>

        {/* Right Column - Order Summary and Pay Button */}
        <div className="md:w-1/2 p-6 overflow-y-auto">
          {/* Error Message */}
          {error && (
            <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg">
              <p className="text-red-700 text-sm">{error}</p>
            </div>
          )}

          {/* Order Summary */}
          <div className="space-y-3 mb-6">
            <h3 className="text-lg font-semibold">{t('payment.order_summary')}</h3>
            {tableLabel && (
              <div className="flex justify-between text-sm">
                <span className="text-gray-600">{t('tables.table_name')}</span>
                <span className="font-medium">{tableLabel}</span>
              </div>
            )}
            <div className="space-y-2 text-sm">
              {/* Subtotal (Grand Total) */}
              <div className="flex justify-between">
                <span className="text-gray-600">{t('payment.subtotal')}</span>
                <span>{formatCurrency(subtotal)}</span>
              </div>
              {/* Discount */}
              {appliedDiscount > 0 && (
                <div className="flex justify-between text-green-600">
                  <span>{t('payment.discount')}</span>
                  <span>-{formatCurrency(appliedDiscount)}</span>
                </div>
              )}
              {/* Adjustment (if any) */}
              {showFinalAdjustment && (
                <div className="flex justify-between text-blue-600">
                  <span>{t('payment.adjustment')}</span>
                  <span>{roundedFinalAdjustment > 0 ? '+' : ''}{formatCurrency(roundedFinalAdjustment)}</span>
                </div>
              )}
              {/* Final Total (Rounded) */}
              <div className="border-t pt-2">
                <div className="flex justify-between font-semibold text-lg">
                  <span>{t('payment.total')}</span>
                  <span>{formatCurrency(finalTotal)}</span>
                </div>
              </div>
            </div>
          </div>

          {/* Payment Button */}
          <Button
            onClick={handlePayment}
            disabled={isProcessing || payments.length === 0 || isShort || mpesaChoicePending || (!!correction && !correctionReason.trim())}
            variant={isProcessing || payments.length === 0 || isShort ? "secondary" : "default"}
            className="w-full"
          >
            {isProcessing
              ? t('payment.processing')
              : correction
                ? t('correct_payment.save')
                : t('payment.pay_button', { amount: formatCurrency(paymentsTotal > 0 ? paymentsTotal : finalTotal) })}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default PaymentDialog; 