import { useEffect, useMemo, useState } from 'react';
import { Link2 } from 'lucide-react';
import { call, formatCurrency } from '@ury/core';
import { Spinner, cn } from '@ury/ui';
import type { POSInvoice } from '../lib/invoice-api';
import { t } from '../i18n';

interface MergedBill {
  name: string;
  table: string | null;
  waiter_name: string | null;
  total: number;
  items: { name: string; item_name: string; qty: number; rate: number; amount: number }[];
}

interface MergedBillPanelProps {
  order: Pick<POSInvoice, 'name' | 'custom_merged_pos_invoice' | 'custom_merged_total' | 'rounded_total'>;
  onOpenSecondary?: (invoiceName: string) => void;
}

/**
 * Several bills paid as one (ury.ury.bill_merge): the bills on top, and all
 * their items as one list. Tap a bill to see only its items; tap it again
 * for all of them.
 */
const MergedBillPanel = ({ order }: MergedBillPanelProps) => {
  const [bills, setBills] = useState<MergedBill[]>([]);
  const [loading, setLoading] = useState(false);
  const [only, setOnly] = useState<string | null>(null);

  useEffect(() => {
    setOnly(null);
    if (!order.custom_merged_pos_invoice) {
      setBills([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    call
      .get<{ message: MergedBill[] }>('ury.ury_pos.api.get_merge_group', { invoice: order.name })
      .then((res) => !cancelled && setBills(res.message ?? []))
      .catch(() => !cancelled && setBills([]))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // Reload when the bill or the merge's total changes (items added, bills joined).
  }, [order.name, order.custom_merged_pos_invoice, order.rounded_total, order.custom_merged_total]);

  const shown = useMemo(() => (only ? bills.filter((b) => b.name === only) : bills), [bills, only]);
  const combinedTotal = bills.reduce((sum, b) => sum + (b.total ?? 0), 0);

  if (!order.custom_merged_pos_invoice) return null;

  return (
    <div className="mb-6 rounded-lg border-2 border-primary-200 bg-primary-50/60 p-4">
      <div className="mb-3 flex items-center gap-2">
        <Link2 className="h-4 w-4 text-gray-500" />
        <h3 className="text-sm font-semibold text-gray-900">
          {t('bill_merge.merged_bills', { count: bills.length || 2 })}
        </h3>
      </div>

      <div className="mb-3 flex flex-wrap gap-2">
        {bills.map((bill) => (
          <button
            key={bill.name}
            type="button"
            onClick={() => setOnly((current) => (current === bill.name ? null : bill.name))}
            aria-pressed={only === bill.name}
            className={cn(
              'rounded-md border px-3 py-1.5 text-left text-xs transition-colors',
              only === bill.name ? 'border-primary bg-primary text-white' : 'border-gray-200 bg-white hover:border-primary-300'
            )}
          >
            <span className="block font-semibold">{bill.name}</span>
            <span className={cn('block', only === bill.name ? 'text-white/80' : 'text-gray-500')}>
              {[bill.table, formatCurrency(bill.total)].filter(Boolean).join(' · ')}
            </span>
          </button>
        ))}
      </div>

      {loading && bills.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-gray-500">
          <Spinner className="h-4 w-4" hideMessage message={t('common.loading')} />
          {t('common.loading')}
        </div>
      ) : (
        <div className="space-y-1">
          <p className="mb-2 text-xs font-medium text-gray-600">
            {only ? t('bill_merge.items_of', { invoice: only }) : t('bill_merge.all_items')}
          </p>
          {shown.flatMap((bill) =>
            bill.items.map((item) => (
              <div
                key={`${bill.name}-${item.name}`}
                className="flex items-center justify-between rounded-md border border-gray-200 bg-white px-3 py-2 text-sm"
              >
                <span className="min-w-0 truncate text-gray-900">
                  {item.item_name}
                  {!only && <span className="ms-2 text-xs text-gray-400">{bill.name}</span>}
                </span>
                <span className="ms-2 shrink-0 text-gray-600 tabular-nums">
                  {item.qty} × {formatCurrency(item.rate)} = {formatCurrency(item.amount)}
                </span>
              </div>
            ))
          )}
        </div>
      )}

      <div className="mt-3 flex items-center justify-between border-t border-primary-200 pt-3 text-sm">
        <span className="font-medium text-gray-700">
          {only ? t('bill_merge.bill_total', { invoice: only }) : t('bill_merge.combined_total')}
        </span>
        <span className="font-bold text-primary tabular-nums">
          {formatCurrency(only ? shown[0]?.total ?? 0 : combinedTotal)}
        </span>
      </div>
    </div>
  );
};

export default MergedBillPanel;
