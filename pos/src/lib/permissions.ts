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
