import type { PosProfileCombined } from '@ury/core';

// What the server says this user may do (ury.ury.roles.pos_capabilities).
// Before the profile has loaded, show nothing that a waiter must not see.

/** Cashiers and above. Older servers without the flag: anyone who can take payment. */
export function canViewDashboard(profile: PosProfileCombined | null | undefined): boolean {
  const caps = profile?.capabilities;
  if (!caps) return false;
  return caps.canViewDashboard ?? caps.canSettlePayment;
}

/** Cashiers and managers take payment; waiters never do. */
export function canSettlePayment(profile: PosProfileCombined | null | undefined): boolean {
  return Boolean(profile?.capabilities?.canSettlePayment);
}

/** Merging and unmerging tables, merging bills: cashiers and above (or a role the
 *  POS Profile allows to transfer tables), never waiters. */
export function canMergeTables(profile: PosProfileCombined | null | undefined): boolean {
  const caps = profile?.capabilities;
  if (!caps) return false;
  return caps.canMergeTables ?? caps.canTransferCaptain;
}

/** Splitting and merging bills: cashiers and managers, not supervisors or waiters.
 *  Older servers without the flag: whoever may merge tables. */
export function canSplitMergeBills(profile: PosProfileCombined | null | undefined): boolean {
  const caps = profile?.capabilities;
  if (!caps) return false;
  return caps.canSplitMergeBills ?? canMergeTables(profile);
}

/** The menu and taking or changing orders: waiters and managers, not cashiers.
 *  Unknown until the profile loads; older servers without the flag: yes. */
export function canTakeOrders(profile: PosProfileCombined | null | undefined): boolean {
  const caps = profile?.capabilities;
  if (!caps) return false;
  return caps.canTakeOrders ?? true;
}

/** Printing an unpaid bill: waiters and managers; the cashier takes payment once it is printed. */
export function canPrintBills(profile: PosProfileCombined | null | undefined): boolean {
  const caps = profile?.capabilities;
  if (!caps) return false;
  return caps.canPrintBills ?? true;
}
