export interface User {
  name: string;
  roles: string[];
  full_name?: string;
}

interface RolePermission {
  name: string;
  owner: string;
  creation: string;
  modified: string;
  modified_by: string;
  docstatus: number;
  idx: number;
  role: string;
  parent: string;
  parentfield: string;
  parenttype: string;
  doctype: string;
}

export interface PosProfileCombined {
  name: string;
  owner: string;
  creation: string;
  modified: string;
  modified_by: string;
  docstatus: number;
  idx: number;
  company: string;
  customer: string | null;
  country: string;
  disabled: number;
  warehouse: string;
  campaign: string | null;
  company_address: string | null;
  restaurant: string;
  branch: string;
  currency: string;
  role_allowed_for_billing: RolePermission[];
  role_restricted_for_table_order?: RolePermission[];
  transfer_role_permissions?: RolePermission[];
  paid_limit?: number;
  waiter: string;
  cashier: string;
  print_format: string | null;
  qz_print: number;
  qz_host: string | null;
  printer: string | null;
  print_type: string;
  tableAttention: number;
  disable_rounded_total: number;
  enable_discount: number;
  multiple_cashier: number;
  edit_order_type?: number;
  /** Computed by the server (ury.ury.roles.pos_capabilities). */
  capabilities?: ServerPOSCapabilities;
  /** Default customer per order type for orders without one; else `customer`. */
  custom_dine_in_customer?: string | null;
  custom_take_away_customer?: string | null;
  custom_delivery_customer?: string | null;
  /** POS Profile: print the receipt as soon as payment is taken. */
  print_receipt_on_order_complete?: number;
  view_all_status?: number;
  custom_daily_pos_close?: number;
  remove_items?: number;
  show_image?: number;
  custom_enable_kot_reprint?: number;
}

/** What the server says this user may do in the POS (ury.ury.roles.pos_capabilities). */
export interface ServerPOSCapabilities {
  level: number;
  role_label: string | null;
  canTakeTableOrders: boolean;
  canAccessOtherCaptainsTables: boolean;
  canTransferCaptain: boolean;
  canSettlePayment: boolean;
  /** Cashiers and above; waiters see POS, Tables and Orders only. */
  canViewDashboard?: boolean;
  canApplyDiscount: boolean;
  canOpenPOS: boolean;
  canClosePOS: boolean;
  canCancelOrder: boolean;
  cancelNeedsApproval: boolean;
  canRemoveSentItems: boolean;
  removeNeedsApproval: boolean;
  isManager: boolean;
  /** /ury and the Desk: managers and admins, not supervisors (a manager inside the POS only). */
  hasBackOffice?: boolean;
  /** POS Profile setting: a waiter may add items (only add) to another waiter's table. */
  canAddToOtherTables?: boolean;
  /** Merging and unmerging tables, merging bills: cashiers and above, never waiters. */
  canMergeTables?: boolean;
  /** Waiters and managers; cashiers see Dashboard, Tables and Orders only. */
  canTakeOrders?: boolean;
  /** Printing an unpaid bill: waiters and managers, not cashiers. */
  canPrintBills?: boolean;
  /** Splitting and merging bills: cashiers and managers, not supervisors or waiters. */
  canSplitMergeBills?: boolean;
}
