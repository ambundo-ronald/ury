import React, { useEffect, useMemo, useRef } from 'react';
import { Clock, User, UserCheck, Receipt, Printer, Pencil, X, GitBranch, GitMerge, Gift } from 'lucide-react';
import { Badge, Button, Card, CardContent } from '@ury/ui';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@ury/ui';
import { showToast } from '@ury/ui';
import OrderStatusSidebar from '../components/OrderStatusSidebar';
import { useRootStore } from '../store/root-store';
import { formatCurrency, parseFrappeError } from '@ury/core';
import { Spinner } from '@ury/ui';
import { Textarea } from '@ury/ui';
import { usePOSStore } from '../store/pos-store';
import { useNavigate } from 'react-router-dom';
import PaymentDialog from '../components/PaymentDialog';
import BillSplitDialog from '../components/BillSplitDialog';
import BillMergeDialog from '../components/BillMergeDialog';
import OrderActionsMenu from '../components/OrderActionsMenu';
import SplitGroupPanel from '../components/SplitGroupPanel';
import MergedBillPanel from '../components/MergedBillPanel';
import { printOrder } from '../lib/print';
import { canPrintBills, canSettlePayment, canSplitMergeBills, canTakeOrders } from '../lib/permissions';
import { call } from '@ury/core';
import { useManagerApproval } from '../components/ManagerApproval';
import { splitBill } from '../lib/order-api';
import {
  getOrdersTabForInvoice,
  getSplitGroup,
  getCombinedOrderTotals,
  isMergedBill,
  resolvePrintFormat,
  mapSplitGroupInvoiceToPOSInvoice,
  type POSInvoice,
  type SplitGroupInvoice,
} from '../lib/invoice-api';
import { formatMergedTableLabel } from '../lib/table-utils';
import { t } from '../i18n';
import { ViewToggle } from '../components/ViewToggle';
import { useViewMode } from '../lib/view-mode';

function getOrderTableLabel(
  order: Pick<POSInvoice, 'restaurant_table' | 'custom_merged_tables'> & { table_bill_no?: number }
) {
  if (!order.restaurant_table) return null;
  const label = formatMergedTableLabel(order.restaurant_table, order.custom_merged_tables);
  // Guests sharing a table but paying apart: "T5 · Bill 2".
  return order.table_bill_no ? `${label} · ${t('tables.bill_n', { n: order.table_bill_no })}` : label;
}

function isPaidOrder(order: { status: string; docstatus?: number }) {
  return order.docstatus === 1 || ['Paid', 'Recently Paid', 'Consolidated'].includes(order.status);
}

/** The badge: an unpaid bill says whether it is printed (only a printed bill can be paid). */
function statusLabel(order: { status: string; invoice_printed?: number | string; docstatus?: number }) {
  if (order.status === 'Draft' || order.status === 'Unbilled') {
    return String(order.invoice_printed) === '1' ? t('order_status_types.printed') : t('order_status_types.not_printed');
  }
  return t(`order_status_types.${order.status.toLowerCase().replace(/ /g, '_')}`);
}

function isOrderEditable(status: string) {
  return status === 'Draft' || status === 'Unbilled' || status === 'Recently Paid';
}

function isSplitBill(order: Pick<POSInvoice, 'split_total' | 'custom_split_group' | 'custom_split_from'>) {
  return (
    (order.split_total ?? 0) >= 2 ||
    !!order.custom_split_group ||
    !!order.custom_split_from
  );
}

export default function Orders() {
  const { 
    orders,
    orderLoading,
    error,
    selectedStatus,
    pagination,
    selectedOrder,
    selectedOrderItems,
    selectedOrderTaxes,
    selectedOrderLoading,
    selectedOrderError,
    fetchOrders,
    setSelectedStatus,
    goToNextPage,
    goToPreviousPage,
    selectOrder,
    clearSelectedOrder,
    orderSearchQuery
  } = useRootStore();

  const posStore = usePOSStore();
  const [ordersView, setOrdersView] = useViewMode('orders');
  const { withApproval } = useManagerApproval();
  const navigate = useNavigate();
  const mounted = useRef(false);
  const [cancelDialogOpen, setCancelDialogOpen] = React.useState(false);
  const [cancelReason, setCancelReason] = React.useState('');
  const [cancelLoading, setCancelLoading] = React.useState(false);
  // Complimentary: the business gives the bill away; its cost goes to an expense account.
  const [compOpen, setCompOpen] = React.useState(false);
  const [compReason, setCompReason] = React.useState('');
  const [compLoading, setCompLoading] = React.useState(false);
  const [editLoading, setEditLoading] = React.useState(false);
  const [showPaymentDialog, setShowPaymentDialog] = React.useState(false);
  // Correcting how a paid bill was paid (wrong method picked): what it was paid with and its total.
  const [correction, setCorrection] = React.useState<{ current: string; total: number } | null>(null);
  const [correctionLoading, setCorrectionLoading] = React.useState(false);

  async function openCorrection() {
    if (!selectedOrder) return;
    setCorrectionLoading(true);
    try {
      const res = await call.get<{ message: { description: string; total: number } }>(
        'ury.ury.payment_correction.get_correction',
        { invoice: selectedOrder.name }
      );
      setCorrection({ current: res.message.description, total: res.message.total });
    } catch (err) {
      showToast.error(parseFrappeError(err, t('correct_payment.failed')));
    } finally {
      setCorrectionLoading(false);
    }
  }
  const [showSplitDialog, setShowSplitDialog] = React.useState(false);
  const [showMergeDialog, setShowMergeDialog] = React.useState(false);
  const [orderActionsMenuOpen, setOrderActionsMenuOpen] = React.useState(false);
  const [isPrinting, setIsPrinting] = React.useState(false);
  const [canCancelInvoice, setCanCancelInvoice] = React.useState(false);

  React.useEffect(() => {
    if (selectedOrder?.name) {
      call.get('frappe.client.has_permission', { doctype: 'POS Invoice', docname: selectedOrder.name, perm_type: 'cancel' })
        .then((res: any) => {
          setCanCancelInvoice(res?.message?.has_permission === true);
        })
        .catch(() => {
          setCanCancelInvoice(false);
        });
    } else {
      setCanCancelInvoice(false);
    }
  }, [selectedOrder?.name]);

  const canSplitBill = useMemo(() => {
    if (!selectedOrder || selectedOrderItems.length === 0) return false;
    // Splitting bills: cashiers and managers, not supervisors or waiters.
    if (!canSplitMergeBills(posStore.posProfile)) return false;

    const hasSplittableItems =
      selectedOrderItems.length >= 2 ||
      selectedOrderItems.some((item) => item.qty > 1);
    if (!hasSplittableItems) return false;

    // Tab label (Unbilled/Draft) is a UI filter; doc status is always "Draft" for open bills.
    // Use invoice_printed to distinguish pre-print vs post-print split eligibility.
    const invoicePrinted = String(selectedOrder.invoice_printed);
    return invoicePrinted === '0' || invoicePrinted === '1';
  }, [selectedOrder, selectedOrderItems, posStore.posProfile]);

  const isSecondaryMergedBill = useMemo(() => {
    if (!selectedOrder) return false;
    return orders.some((order) => order.custom_merged_pos_invoice === selectedOrder.name);
  }, [orders, selectedOrder]);

  const canMergeBill = useMemo(() => {
    if (!selectedOrder || selectedOrderItems.length === 0) return false;
    if (!isOrderEditable(selectedOrder.status)) return false;
    // A merged bill can take more bills (several orders paid as one).
    // Merging bills is for cashiers and above, never waiters.
    return canSplitMergeBills(posStore.posProfile);
  }, [selectedOrder, selectedOrderItems, isSecondaryMergedBill, posStore.posProfile]);

  const selectedOrderTotals = useMemo(() => {
    if (!selectedOrder) {
      return { grandTotal: 0, roundedTotal: 0 };
    }
    return getCombinedOrderTotals(selectedOrder);
  }, [selectedOrder]);

  useEffect(() => {
    setOrderActionsMenuOpen(false);
  }, [selectedOrder?.name]);

  useEffect(() => {
    fetchOrders();
  }, [fetchOrders]);

  useEffect(() => {
    if (!mounted.current) {
      mounted.current = true;
      return; // Skip the first run
    }
    fetchOrders();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderSearchQuery]);


  // Function to format the date and time
  const formatDateTime = (date: string, time: string) => {
    const formattedDate = new Date(date + ' ' + time).toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      hour12: true
    });
    return formattedDate;
  };

  const handleOrderClick = (order: any) => {
    selectOrder(order);
  };

  // Helper function to get badge variant based on order status
  const getBadgeVariant = (status: string) => {
    switch (status) {
      case 'Draft':
      case 'Unbilled':
        return 'secondary';
      case 'Recently Paid':
      case 'Paid':
      case 'Consolidated':
        return 'default';
      case 'Return':
        return 'destructive';
      default:
        return 'default';
    }
  };

  const canMakeComplimentary =
    !!selectedOrder &&
    !!posStore.posProfile?.custom_complimentary_account &&
    canSettlePayment(posStore.posProfile) &&
    isOrderEditable(selectedOrder.status) &&
    !isPaidOrder(selectedOrder) &&
    !isMergedBill(selectedOrder);

  async function handleComplimentary() {
    if (!selectedOrder) return;
    if (!compReason.trim()) {
      showToast.error(t('complimentary.reason_required'));
      return;
    }
    setCompLoading(true);
    try {
      // No manager PIN: the cashier gives a reason, which is logged.
      const done = await call.post('ury.ury.complimentary.make_complimentary', {
        invoice: selectedOrder.name,
        reason: compReason,
      });
      const result = (done as { message?: { draft?: boolean; problem?: string; cost?: number | null } })?.message;
      if (result?.draft) {
        showToast.error(t('complimentary.stock_draft', { reason: result.problem || '' }));
      } else {
        showToast.success(
          result?.cost != null
            ? t('complimentary.done_cost', { cost: formatCurrency(result.cost) })
            : t('complimentary.done')
        );
      }
      setCompOpen(false);
      setCompReason('');
      clearSelectedOrder();
      fetchOrders();
    } catch (err) {
      showToast.error(parseFrappeError(err, t('complimentary.failed')));
    } finally {
      setCompLoading(false);
    }
  }

  async function handleCancelOrder() {
    if (!selectedOrder) return;
    if (!cancelReason.trim()) {
      showToast.error(t('errors.enter_cancel_reason'));
      return;
    }
    setCancelLoading(true);
    try {
      // A cashier needs a manager's PIN; a manager cancels directly.
      const done = await withApproval(
        (approval) =>
          call.post('ury.ury.doctype.ury_order.ury_order.cancel_order', {
            invoice_id: selectedOrder.name,
            reason: cancelReason,
            approval_pin: approval?.pin,
          }),
        { title: t('approval.cancel_title') }
      );
      if (done === undefined) return;
      showToast.success(t('success.order_cancelled'));
      setCancelDialogOpen(false);
      setCancelReason('');
      clearSelectedOrder();
      fetchOrders();
    } catch (err) {
      showToast.error(parseFrappeError(err, t('errors.failed_cancel_order')));
    } finally {
      setCancelLoading(false);
    }
  }

  async function handleEditOrder() {
    if (!selectedOrder) return;
    setEditLoading(true);
    try {
      // One order at a time (tabs hidden): opening this one replaces the cart.
      const store = usePOSStore.getState();
      if (
        store.posProfile?.custom_hide_order_tabs &&
        store.activeOrders.length > 0 &&
        store.orderId !== selectedOrder.name &&
        !window.confirm(t('orders.replace_cart'))
      ) {
        return;
      }
      const res = await fetch(`/api/method/frappe.client.get?doctype=POS+Invoice&name=${selectedOrder.name}`);
      if (!res.ok) throw new Error('Failed to fetch order details');
      const data = await res.json();
      const order = data.message;

      // Build the cart items from the draft order
      const items = (order.items || []).map((item: any) => ({
        id: item.item_code,
        name: item.item_name,
        price: item.rate,
        quantity: item.qty,
        amount: item.amount,
        image: item.image || null,
        uniqueId: item.name,
        item: item.item_code,
        item_name: item.item_name,
        item_image: null,
        course: '',
        description: item.description || '',
        special_dish: 0,
        tax_rate: 0,
      }));

      // Open the draft order as a new tab without disturbing existing tabs.
      // If the same draft is already open, it will just switch to that tab.
      posStore.openDraftOrderInNewTab({
        orderId: order.name,
        orderType: order.order_type,
        customer: { id: order.customer, name: order.customer_name, phone: order.mobile_number },
        table: order.restaurant_table || null,
        room: order.custom_restaurant_room || null,
        items,
        modified: order.modified,
      });

      // Redirect to POS page
      navigate('/pos');
    } catch (err) {
      showToast.error(parseFrappeError(err, t('errors.failed_edit_order')));
    } finally {
      setEditLoading(false);
    }
  }


  async function handlePrintOrder() {
    if (!selectedOrder || !posStore.posProfile) return;
    setIsPrinting(true);
    try {
      await printOrder({
        orderId: selectedOrder.name,
        posProfile: posStore.posProfile,
        printFormat: resolvePrintFormat(selectedOrder, posStore.posProfile.print_format),
      });
      showToast.success(t('success.printed'));
      // Locally update selectedOrder.invoice_printed to 1
      if (selectedOrder && typeof selectedOrder === 'object') {
        selectOrder({ ...selectedOrder, invoice_printed: 1 });
      }
      // Still Pending, now printed: ready for the cashier.
      fetchOrders();
    } catch (err: any) {
      showToast.error(t('errors.print_failed', { reason: err?.message || String(err) }));
    } finally {
      setIsPrinting(false);
    }
  }

  async function handleSplitBill(payload: {
    itemsToMove: Array<{ name: string; qty: number }>;
    customer?: string;
  }) {
    if (!selectedOrder) return;
    const result = await splitBill(selectedOrder.name, payload.itemsToMove, payload.customer);
    showToast.success(t('bill_split.split_success', { invoice: result.new_invoice }));

    // Both bills stay under Pending.
    await fetchOrders();

    const splitGroup = await getSplitGroup(result.new_invoice).catch(() => null);
    if (splitGroup?.invoices?.length) {
      const enriched = new Map(
        splitGroup.invoices.map((inv) => [inv.name, mapSplitGroupInvoiceToPOSInvoice(inv)])
      );
      useRootStore.setState((state) => ({
        orders: state.orders.map((o) => enriched.get(o.name) ?? o),
      }));
    }

    const newInvoice = splitGroup?.invoices.find((inv) => inv.name === result.new_invoice);
    if (newInvoice) {
      await selectOrder(mapSplitGroupInvoiceToPOSInvoice(newInvoice));
      return;
    }

    const newOrder = useRootStore.getState().orders.find((o) => o.name === result.new_invoice);
    if (newOrder) {
      await selectOrder(newOrder);
    }
  }

  async function handleMergeBill() {
    if (!selectedOrder) return;
    await fetchOrders();
    const updated = useRootStore.getState().orders.find((o) => o.name === selectedOrder.name);
    if (updated) {
      await selectOrder(updated);
    }
  }

  async function openSecondaryInvoice(invoiceName: string) {
    const inList = orders.find((o) => o.name === invoiceName);
    if (inList) {
      await selectOrder(inList);
      return;
    }
    await fetchOrders();
    const refreshed = useRootStore.getState().orders.find((o) => o.name === invoiceName);
    if (refreshed) {
      await selectOrder(refreshed);
    }
  }

  async function openRelatedInvoice(sibling: SplitGroupInvoice) {
    const tab = getOrdersTabForInvoice(sibling, {
      paidLimit: posStore.posProfile?.paid_limit,
      viewAllStatus: posStore.posProfile?.view_all_status,
    });

    if (tab !== selectedStatus) {
      await setSelectedStatus(tab);
    }

    const inList = useRootStore.getState().orders.find((o) => o.name === sibling.name);
    await selectOrder(inList ?? mapSplitGroupInvoiceToPOSInvoice(sibling));
  }

  if (error) {
    return (
      <div className="flex items-center justify-center h-screen">
        <div className="text-center">
          <p className="text-xl font-semibold text-red-600 mb-2">Failed to load orders</p>
          <p className="text-gray-600">{error}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen overflow-hidden">
      {/* Left Sidebar - Order Types */}
      <OrderStatusSidebar
        selectedStatus={selectedStatus}
        setSelectedStatus={setSelectedStatus}
      />

      {/* Middle Section - Order Cards */}
      <div className="flex-1 flex flex-col h-screen overflow-hidden pe-96">
        <div className="flex-1 overflow-y-auto bg-gray-50 p-4 pb-40">
          <div className="mb-3 flex justify-end max-w-screen-xl mx-auto">
            <ViewToggle value={ordersView} onChange={setOrdersView} />
          </div>
          {orderLoading ? (
            <div className="flex items-center justify-center h-full">
              <Spinner  message={t('common.loading')} />
            </div>
          ) : orders.length === 0 ? (
            <div className="text-center mt-10">
              <p className="text-gray-500">{t('orders.no_orders_found')}</p>
            </div>
          ) : (
            <div
              className={
                ordersView === 'list'
                  ? 'max-w-screen-xl mx-auto overflow-hidden rounded-lg border border-gray-200 bg-white'
                  : 'grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 max-w-screen-xl mx-auto'
              }
            >
              {orders.map((order) => {
                const splitBill = isSplitBill(order);
                const mergedBill = isMergedBill(order);
                const cardTotal = mergedBill
                  ? order.rounded_total + Math.round(order.custom_merged_total ?? 0)
                  : order.rounded_total;
                const tableLabel = getOrderTableLabel(order);
                const typeLabel = `${tableLabel ? `Table ${tableLabel} • ` : ''}${t(`order_types.${order.order_type.toLowerCase().replace(/ /g, '_')}`)}`;
                const staff = (
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-gray-600">
                    {order.waiter_name && (
                      <span className="inline-flex items-center gap-1" title={t('orders.waiter')}>
                        <User className="h-3.5 w-3.5" />
                        <span className="text-gray-500">{t('orders.waiter')}:</span>
                        <span className="font-medium text-gray-800">{order.waiter_name}</span>
                      </span>
                    )}
                  </div>
                );

                if (ordersView === 'list') {
                  return (
                    <div
                      key={order.name}
                      onClick={() => handleOrderClick(order)}
                      className={`grid cursor-pointer grid-cols-[minmax(0,1.1fr)_minmax(0,1.2fr)_minmax(0,1.4fr)_auto_auto] items-center gap-4 border-b border-gray-200 px-4 py-3 last:border-b-0 hover:bg-gray-50 ${
                        selectedOrder?.name === order.name ? 'bg-primary-50' : ''
                      } ${splitBill || mergedBill ? 'border-s-4 border-s-primary-500' : ''}`}
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-primary" title={order.name}>{order.name}</p>
                        <p className="truncate text-xs text-gray-500">{typeLabel}</p>
                      </div>
                      <div className="min-w-0">
                        <p className="truncate text-sm text-gray-900">{order.customer}</p>
                        <p className="flex items-center gap-1 text-xs text-gray-500">
                          <Clock className="h-3.5 w-3.5" />
                          {formatDateTime(order.posting_date, order.posting_time)}
                        </p>
                      </div>
                      <div className="min-w-0">{staff}</div>
                      <Badge variant={getBadgeVariant(order.status)}>
                        {statusLabel(order)}
                      </Badge>
                      <span className="text-end text-sm font-semibold tabular-nums text-primary">
                        {formatCurrency(cardTotal)}
                      </span>
                    </div>
                  );
                }

                return (
                <Card 
                  key={order.name} 
                  className={`p-0 bg-white hover:shadow-md transition-shadow flex flex-col overflow-hidden cursor-pointer ${
                    selectedOrder?.name === order.name ? 'ring-2 ring-blue-500 shadow-lg' : ''
                  } ${splitBill || mergedBill ? 'border-s-4 border-s-primary-500' : ''}`}
                  onClick={() => handleOrderClick(order)}
                >
                  <CardContent className="p-0 flex flex-col h-full">
                    <div className="p-3 bg-gray-50 border-b">
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <h3 className="font-semibold text-primary text-sm truncate" title={order.name}>
                        {order.name}
                      </h3>
                      <div className="flex shrink-0 items-center gap-1">
                        {mergedBill && (
                          <Badge
                            variant="outline"
                            className="shrink-0 gap-1 border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-50"
                          >
                            <GitMerge className="h-3 w-3" />
                            {t('bill_merge.merged_bill')}
                          </Badge>
                        )}
                        {splitBill && (
                        <Badge
                          variant="outline"
                          className="shrink-0 gap-1 border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-50"
                        >
                          <GitBranch className="h-3 w-3" />
                          {(order.split_total ?? 0) >= 2
                            ? t('bill_split.split_indicator', {
                                index: order.split_index ?? 0,
                                total: order.split_total ?? 0,
                              })
                            : t('bill_split.split_bill')}
                        </Badge>
                      )}
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-xs text-gray-500">
                          {getOrderTableLabel(order)
                            ? `Table ${getOrderTableLabel(order)} • `
                            : ''}{t(`order_types.${order.order_type.toLowerCase().replace(/ /g, '_')}`)}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <Badge variant={getBadgeVariant(order.status)}>
                          {statusLabel(order)}
                        </Badge>
                      </div>
                    </div>
                    {mergedBill && order.custom_merged_pos_invoice && (
                      <p className="mt-2 text-xs text-primary-700">
                        {t('bill_merge.includes_bill', { invoice: order.custom_merged_pos_invoice })}
                      </p>
                    )}
                    {splitBill && order.custom_split_from && (
                      <p className="mt-2 text-xs text-primary-700">
                        {t('bill_split.split_from', { invoice: order.custom_split_from })}
                      </p>
                    )}
                    </div>

                    {/* Content section - matches MenuCard padding and structure */}
                    <div className="flex-1 p-3 flex flex-col">
                      <div className="">
                        <p className="text-sm text-gray-900">{order.customer}</p>
                      </div>

                      <div className="flex items-center gap-2 text-xs text-gray-500">
                        <Clock className="w-3.5 h-3.5" />
                        <span>{formatDateTime(order.posting_date, order.posting_time)}</span>
                      </div>

                      <div className="mt-1">{staff}</div>

                      {/* Total - pushed to bottom like MenuCard */}
                      <div className="mt-auto pt-2">
                        <span className="text-sm font-semibold text-primary tabular-nums">
                          {formatCurrency(cardTotal)}
                        </span>
                      </div>
                    </div>
                  </CardContent>
                </Card>
                );
              })}
            </div>
          )}
          {/* Pagination Controls */}
          {!orderLoading && (
            <div className="py-4">
              <div className="flex justify-center items-center gap-x-4 max-w-screen-xl mx-auto">
                <Button
                  onClick={goToPreviousPage}
                  disabled={pagination.currentPage === 1}
                  variant="outline"
                  className='w-20'
                  size="xs"
                >
                  {t('orders.pagination.previous')}
                </Button>
                <div className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">
                    {t('orders.pagination.page', { number: pagination.currentPage.toString() })}
                  </span>
                </div>
                <Button
                  onClick={goToNextPage}
                  disabled={!pagination.hasNextPage}
                  variant="outline"
                  className='w-20'
                  size="xs"
                >
                  {t('orders.pagination.next')}
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Right Section - Order Details */}
      <div className="w-96 bg-white border-s border-gray-200 flex flex-col h-[calc(100vh-4rem)] fixed end-0 z-10">
        {!selectedOrder ? (
          <div className="text-center h-full flex flex-col items-center justify-center text-gray-500 p-6">
            <p className="text-lg font-medium mb-2">{t('order.select_to_view')}</p>
            <p className="text-sm">{t('orders.click_to_view')}</p>
          </div>
        ) : selectedOrderLoading ? (
          <div className="flex items-center justify-center h-full">
            <Spinner  message={t('common.loading')} />
          </div>
        ) : selectedOrderError ? (
          <div className="text-center h-full flex flex-col items-center justify-center text-red-500 p-6">
            <p className="text-lg font-medium mb-2">Failed to load order details</p>
            <p className="text-sm">{selectedOrderError}</p>
          </div>
        ) : (
          <>
            {/* Fixed Header */}
            <div className="sticky top-0 start-0 end-0 z-20 border-b border-gray-200 bg-white px-6 py-4">
              <div className="flex items-center justify-between gap-2">
                <h2 className="min-w-0 flex-1 truncate text-xl font-semibold text-gray-900">
                  {selectedOrder.name}
                </h2>
                <div className="flex shrink-0 items-center gap-2">
                  {isOrderEditable(selectedOrder.status) && (
                    <>
                      <OrderActionsMenu
                        isOpen={orderActionsMenuOpen}
                        onOpenChange={setOrderActionsMenuOpen}
                        showMergeBill={canMergeBill}
                        onMergeBill={() => setShowMergeDialog(true)}
                        showSplitBill={canSplitBill}
                        onSplitBill={() => setShowSplitDialog(true)}
                      />
                      {canTakeOrders(posStore.posProfile) && (
                        <button
                          type="button"
                          className="inline-flex items-center justify-center rounded-md p-2 bg-gray-100 hover:bg-gray-200 text-gray-700 focus:outline-none focus:ring-2 focus:ring-blue-500"
                          aria-label="Edit order"
                          onClick={handleEditOrder}
                          disabled={editLoading}
                        >
                          <Pencil className="w-4 h-4" />
                          {editLoading && <span className="ms-2 text-xs">{t('common.loading')}</span>}
                        </button>
                      )}
                      {canMakeComplimentary && (
                        <button
                          type="button"
                          className="inline-flex items-center justify-center rounded-md p-2 bg-gray-100 hover:bg-gray-200 text-purple-700 focus:outline-none focus:ring-2 focus:ring-purple-500"
                          aria-label={t('complimentary.button')}
                          title={t('complimentary.button')}
                          onClick={() => setCompOpen(true)}
                        >
                          <Gift className="w-4 h-4" />
                        </button>
                      )}
                      {canCancelInvoice && (
                        <button
                          type="button"
                          className="inline-flex items-center justify-center rounded-md p-2 bg-gray-100 hover:bg-gray-200 text-red-600 focus:outline-none focus:ring-2 focus:ring-red-500"
                          aria-label="Cancel order"
                          onClick={() => setCancelDialogOpen(true)}
                        >
                          <X className="w-4 h-4" />
                        </button>
                      )}
                    </>
                  )}
                  <Badge variant={getBadgeVariant(selectedOrder.status)}>
                    {statusLabel(selectedOrder)}
                  </Badge>
                </div>
              </div>
              {((selectedOrder.split_total ?? 0) >= 2 ||
                isSplitBill(selectedOrder) ||
                isMergedBill(selectedOrder)) && (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {(selectedOrder.split_total ?? 0) >= 2 || isSplitBill(selectedOrder) ? (
                    <Badge
                      variant="outline"
                      className="gap-1 border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-50"
                    >
                      <GitBranch className="h-3 w-3" />
                      {(selectedOrder.split_total ?? 0) >= 2
                        ? t('bill_split.split_indicator', {
                            index: selectedOrder.split_index ?? 0,
                            total: selectedOrder.split_total ?? 0,
                          })
                        : t('bill_split.split_bill')}
                    </Badge>
                  ) : null}
                  {isMergedBill(selectedOrder) ? (
                    <Badge
                      variant="outline"
                      className="gap-1 border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-50"
                    >
                      <GitMerge className="h-3 w-3" />
                      {t('bill_merge.merged_bill')}
                    </Badge>
                  ) : null}
                </div>
              )}
            </div>
            {/* Complimentary Dialog */}
            <Dialog open={compOpen} onOpenChange={(open) => !compLoading && setCompOpen(open)}>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>{t('complimentary.title', { invoice: selectedOrder.name })}</DialogTitle>
                  <DialogDescription>
                    {t('complimentary.description', { total: formatCurrency(selectedOrder.rounded_total) })}
                  </DialogDescription>
                </DialogHeader>
                <div className="px-6 mb-3">
                  <Textarea
                    placeholder={t('complimentary.reason_placeholder')}
                    value={compReason}
                    onChange={(e) => setCompReason(e.target.value)}
                    disabled={compLoading}
                    autoFocus
                  />
                </div>
                <DialogFooter>
                  <Button variant="outline" onClick={() => setCompOpen(false)} disabled={compLoading}>
                    {t('common.cancel')}
                  </Button>
                  <Button onClick={handleComplimentary} disabled={compLoading || !compReason.trim()}>
                    {compLoading ? t('common.loading') : t('complimentary.confirm')}
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
            {/* Cancel Order Dialog */}
            <Dialog open={cancelDialogOpen} onOpenChange={setCancelDialogOpen}>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>{t('order.cancel_order')}</DialogTitle>
                  <DialogDescription>
                    {t('errors.enter_cancel_reason')}
                  </DialogDescription>
                </DialogHeader>
                <div className="px-6 mb-3">
                <Textarea
                  placeholder={t('order.enter_cancel_reason')}
                  value={cancelReason}
                  onChange={e => setCancelReason(e.target.value)}
                  disabled={cancelLoading}
                  autoFocus
                />
                </div>
                <DialogFooter>
                  <Button variant="outline" onClick={() => setCancelDialogOpen(false)} disabled={cancelLoading}>
                    {t('common.cancel')}
                  </Button>
                  <Button variant="danger" onClick={handleCancelOrder} disabled={cancelLoading}>
                    {cancelLoading ? t('common.cancelling') : t('common.confirm_cancel')}
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
            {/* Scrollable Content Area */}
            <div className="flex-1 overflow-y-auto p-6 pb-40">
              <SplitGroupPanel
                invoiceName={selectedOrder.name}
                onOpenInvoice={openRelatedInvoice}
              />

              <MergedBillPanel
                order={selectedOrder}
                onOpenSecondary={openSecondaryInvoice}
              />

              <div className="mb-6">
                <div className="grid grid-cols-2 gap-4">
                  {/* First column: customer and time */}
                  <div className="space-y-3">
                    <div className="flex items-center gap-3 text-sm">
                      <User className="w-4 h-4 text-gray-500" />
                      <span className="text-gray-900 font-medium">{selectedOrder.customer}</span>
                    </div>
                    <div className="flex items-center gap-3 text-sm">
                      <Clock className="w-4 h-4 text-gray-500" />
                      <span className="text-gray-600">{formatDateTime(selectedOrder.posting_date, selectedOrder.posting_time)}</span>
                    </div>
                  </div>
                  {/* Second column: waiter and table */}
                  <div className="space-y-3">
                    <div className="flex items-center gap-3 text-sm">
                      <UserCheck className="w-4 h-4 text-gray-500" />
                      <span className="text-gray-600">{selectedOrder.waiter}</span>
                    </div>
                    {selectedOrder.restaurant_table && (
                      <div className="flex items-center gap-3 text-sm">
                        <Receipt className="w-4 h-4 text-gray-500" />
                        <span className="text-gray-600">{getOrderTableLabel(selectedOrder)}</span>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Order Items (a merged bill lists them in MergedBillPanel above) */}
              {!isMergedBill(selectedOrder) && (
              <div className="mb-6">
                <h3 className="text-lg font-semibold text-gray-900 mb-4">{t('order.items_title')}</h3>
                <div className="space-y-3">
                  {selectedOrderItems.map((item, index) => (
                    <div key={index} className="flex justify-between items-start py-2 border-b border-gray-100">
                      <div className="flex-1">
                        <p className="text-sm font-medium text-gray-900">{item.item_name}</p>
                        <p className="text-xs text-gray-500">Qty: {item.qty}</p>
                      </div>
                      <div className="text-right">
                        <p className="text-sm font-semibold text-gray-900">
                          {formatCurrency(item.amount)}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
              )}

              {/* Taxes */}
              {selectedOrderTaxes.length > 0 && (
                <div className="mb-6">
                  <h3 className="text-lg font-semibold text-gray-900 mb-4">{t('order.taxes_charges')}</h3>
                  <div className="space-y-2">
                    {selectedOrderTaxes.map((tax, index) => (
                      <div key={index} className="flex justify-between items-center py-1">
                        <span className="text-sm text-gray-600">{tax.description}</span>
                        <span className="text-sm font-medium text-gray-900">
                          {formatCurrency(tax.rate)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Sticky Bottom Section - Single Row: Print | Payment | Total */}
            <div className="border-t border-gray-200 p-6 bg-gray-50 sticky bottom-0 start-0 end-0 z-10">
              <div className="flex items-center gap-3 w-full">
                {/* Print: the waiter prints the bill; a cashier prints only paid receipts */}
                {(canPrintBills(posStore.posProfile) || isPaidOrder(selectedOrder)) && (
                  <Button
                    variant="outline"
                    size="icon"
                    className="flex-shrink-0"
                    onClick={handlePrintOrder}
                    aria-label="Print"
                    disabled={isPrinting}
                  >
                    {isPrinting ? <Spinner className="w-5 h-5" hideMessage  message={t('common.loading')} /> : <Printer className="w-5 h-5" />}
                  </Button>
                )}
                {/* Payment Button - cashiers and managers, for Draft, Unbilled and Recently Paid orders */}
                {isOrderEditable(selectedOrder.status) && canSettlePayment(posStore.posProfile) && (
                  <Button
                    className="flex-1"
                    onClick={() => {
                      if (String(selectedOrder.invoice_printed) === '0') {
                        showToast.error(t('errors.please_print_first'));
                        return;
                      }
                      setShowPaymentDialog(true);
                    }}
                  >
                    {t('order.payment')}
                  </Button>
                )}
                {/* Correct payment: a paid bill recorded with the wrong method, while its shift is open */}
                {isPaidOrder(selectedOrder) && selectedOrder.status !== 'Consolidated' && canSettlePayment(posStore.posProfile) && (
                  <Button variant="outline" className="flex-1" onClick={openCorrection} disabled={correctionLoading}>
                    {correctionLoading ? t('common.loading') : t('correct_payment.button')}
                  </Button>
                )}
                {/* Total */}
                <span className="ms-auto text-xl font-bold text-gray-900 whitespace-nowrap">
                  {isMergedBill(selectedOrder) ? (
                    <span className="flex flex-col items-end leading-tight">
                      <span className="text-xs font-medium text-gray-500">{t('bill_merge.combined_total')}</span>
                      <span>{formatCurrency(selectedOrderTotals.roundedTotal)}</span>
                    </span>
                  ) : (
                    formatCurrency(selectedOrder.rounded_total)
                  )}
                </span>
              </div>
            </div>
          </>
        )}
      </div>
      {showPaymentDialog && selectedOrder && (
        <PaymentDialog
          onClose={() => setShowPaymentDialog(false)}
          grandTotal={selectedOrderTotals.grandTotal}
          roundedTotal={selectedOrderTotals.roundedTotal}
          invoice={selectedOrder.name}
          customer={selectedOrder.customer}
          posProfile={posStore.posProfile?.name || ''}
          table={selectedOrder.restaurant_table || null}
          tableLabel={getOrderTableLabel(selectedOrder)}
          cashier={posStore.posProfile?.cashier || ''}
          owner={posStore.posProfile?.cashier || ''}
          fetchOrders={fetchOrders}
          clearSelectedOrder={clearSelectedOrder}
          discountPercentage={selectedOrder.additional_discount_percentage}
          discountAmount={selectedOrder.discount_amount}
          customerPhone={selectedOrder.mobile_number}
        />
      )}
      {correction && selectedOrder && (
        <PaymentDialog
          onClose={() => setCorrection(null)}
          grandTotal={correction.total}
          roundedTotal={correction.total}
          invoice={selectedOrder.name}
          customer={selectedOrder.customer}
          posProfile={posStore.posProfile?.name || ''}
          table={selectedOrder.restaurant_table || null}
          tableLabel={getOrderTableLabel(selectedOrder)}
          cashier={posStore.posProfile?.cashier || ''}
          owner={posStore.posProfile?.cashier || ''}
          fetchOrders={fetchOrders}
          clearSelectedOrder={clearSelectedOrder}
          customerPhone={selectedOrder.mobile_number}
          correction={{ current: correction.current }}
        />
      )}
      {selectedOrder && (
        <BillMergeDialog
          open={showMergeDialog}
          onOpenChange={setShowMergeDialog}
          invoiceName={selectedOrder.name}
          onConfirm={handleMergeBill}
        />
      )}
      {selectedOrder && (
        <BillSplitDialog
          open={showSplitDialog}
          onOpenChange={setShowSplitDialog}
          invoiceName={selectedOrder.name}
          items={selectedOrderItems}
          sourceCustomer={
            selectedOrder.customer
              ? { id: selectedOrder.customer, name: selectedOrder.customer, phone: selectedOrder.mobile_number }
              : null
          }
          onConfirm={handleSplitBill}
        />
      )}
    </div>
  );
};
