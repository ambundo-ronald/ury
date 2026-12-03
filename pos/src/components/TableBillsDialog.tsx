import { Plus, Receipt } from 'lucide-react';
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, cn } from '@ury/ui';
import { formatCurrency } from '@ury/core';
import { t } from '../i18n';
import type { TableBill } from '../lib/order-api';

interface TableBillsDialogProps {
  table: string | null;
  bills: TableBill[];
  onOpenChange: (open: boolean) => void;
  /** A bill's name, or null for a new bill on this table. */
  onChoose: (bill: string | null) => void;
}

/**
 * Guests sharing a table but paying apart: each group has its own bill.
 * Pick the group's bill, or start a new one for another group.
 */
const TableBillsDialog = ({ table, bills, onOpenChange, onChoose }: TableBillsDialogProps) => (
  <Dialog open={Boolean(table)} onOpenChange={onOpenChange}>
    <DialogContent onClose={() => onOpenChange(false)} className="max-w-md">
      <DialogHeader>
        <DialogTitle>{t('tables.bills_title', { table: table ?? '' })}</DialogTitle>
        <DialogDescription>{t('tables.bills_description')}</DialogDescription>
      </DialogHeader>
      <div className="space-y-2">
        {bills.map((bill) => (
          <button
            key={bill.name}
            type="button"
            disabled={!bill.can_open}
            onClick={() => onChoose(bill.name)}
            className={cn(
              'flex w-full items-center justify-between gap-3 rounded-lg border border-gray-200 px-4 py-3 text-left transition',
              bill.can_open ? 'hover:border-blue-400 hover:bg-blue-50' : 'cursor-not-allowed opacity-50'
            )}
          >
            <span className="flex items-center gap-3">
              <Receipt className="h-5 w-5 shrink-0 text-blue-600" />
              <span>
                <span className="block font-semibold text-gray-900">{t('tables.bill_n', { n: bill.bill_no })}</span>
                <span className="block text-xs text-gray-600">
                  {[bill.waiter_name, t(bill.items === 1 ? 'tables.bill_item' : 'tables.bill_items', { count: bill.items }), bill.invoice_printed ? t('tables.bill_printed') : null]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
            </span>
            <span className="font-semibold text-blue-600">{formatCurrency(bill.total)}</span>
          </button>
        ))}
        {bills.every((bill) => bill.can_add_bill !== false) ? (
          <Button className="w-full" onClick={() => onChoose(null)}>
            <Plus className="h-4 w-4 me-2" />
            {t('tables.new_bill')}
          </Button>
        ) : (
          // Someone else's table: only the waiter who took it (or a manager) adds a bill.
          <p className="rounded-lg bg-gray-50 px-4 py-3 text-sm text-gray-600">
            {t('tables.taken_by', { waiter: bills[0]?.waiter_name || bills[0]?.waiter || '' })}
          </p>
        )}
      </div>
    </DialogContent>
  </Dialog>
);

export default TableBillsDialog;
