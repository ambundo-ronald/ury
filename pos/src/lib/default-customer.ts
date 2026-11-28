import type { PosProfileCombined } from '@ury/core';

// Same rule as the server (ury_order.default_customer_for): the POS Profile's
// customer for the order type, else its default customer.
const FIELDS: Record<string, keyof PosProfileCombined> = {
  'Dine In': 'custom_dine_in_customer',
  'Take Away': 'custom_take_away_customer',
  Delivery: 'custom_delivery_customer',
};

export function defaultCustomerFor(profile: PosProfileCombined | null | undefined, orderType: string): string | null {
  if (!profile) return null;
  const field = FIELDS[orderType];
  return ((field && (profile[field] as string | null | undefined)) || profile.customer || null) as string | null;
}
