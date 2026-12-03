# Roles, tills and shifts

## Roles

URY has four roles. Each level can do everything the level below it can, except that a cashier
settles bills but does not take or print them (see below).

| Role | Shown as | Can do |
|---|---|---|
| URY Captain | Waiter | Take orders on their own tables, print the bill. The POS shows them POS, Tables and Orders only: no Dashboard, no Payment |
| URY Cashier | Cashier | Take payment, open and close the till, transfer tables, see every table, the Dashboard. The POS shows them Dashboard, Tables and Orders only: no menu, no Print, no Edit |
| URY Manager | Manager | + cancel orders and remove items already sent to the kitchen without approval, close another cashier's shift, reports, staff and PINs |
| URY Supervisor | Supervisor | **A manager inside the POS only.** Everything a manager does at the POS: approve with their PIN, cancel orders and remove sent items without approval, take payment, close shifts, merge and move tables, the Dashboard. Signs in at a station with a PIN, like a waiter. No Desk, no `/ury` (reports, staff, setup) |
| URY Admin | Admin | + restaurant setup, and everything in the Desk |

- **Tables are managed by cashiers and above, never waiters.** This covers merging and unmerging tables, merging bills, moving an order to another table and handing a table to another waiter. The POS hides these from waiters and the server refuses them. A role listed in the POS Profile's "Transfer Role Permissions" table may do them too.
- **Cashiers settle, waiters order and print.**
  - A cashier never sees the menu: `/pos` sends them to Orders.
  - Tapping an occupied table's Preview opens its order in Orders.
  - Orders has no Print and no Edit for them. The waiter prints the bill, and payment needs it printed first.
  - The server refuses a cashier's new or changed order, and their printing of an unpaid bill.
  - A paid invoice's receipt still prints (POS Profile > Print Receipt on Order Complete).
  - Managers and admins can still do everything.
  - Someone with both the Waiter and Cashier roles counts as a cashier.
- **Search:**
  - Orders search matches the order number, invoice, table, customer, phone and waiter.
  - The M-Pesa list in Payment matches name, M-Pesa code, phone, account reference or amount. An amount like "850" or "1,500" can be any length.
- **Change:** cash handed back as change is not takings. Cash 1,000 on an 850 bill is recorded as Cash 850, so the till, the closing's expected cash and the ledger count only the cash kept. If an M-Pesa payment alone is bigger than the bill, the change comes from the drawer and ERPNext takes it off the expected cash at closing.
- Taking payment and the Dashboard's figures are checked on the server too,
  not only hidden on screen: a waiter's request is refused.
- Waiters and cashiers have **no Desk access**. After logging in they go
  straight to the POS: cashiers to `/pos`, waiters to `/pos/order`.
- Managers and admins keep the Desk, for example to reconcile M-Pesa and bank
  statements.
- The POS Profile's role tables ("Allowed for Billing", "Transfer Role
  Permissions") can give a capability to an extra role, but never take one
  away from a level that already has it. "Restricted for Table Order" still
  restricts.
- Managers add staff in `/ury` > Users. They can give the Waiter, Cashier and
  Manager roles; only an admin can make someone an admin.

## Setting up a supervisor

1. **Add them:** in `/ury` > Users, add the person with the role **Supervisor**. Then add them to the Branch and the POS Profile, like other staff.
2. **Sign-in PIN** (to open the POS at a station): in Desk > *URY Waiter PIN*, add their user and a PIN.
3. **Approval PIN** (to approve a cashier's cancellation or a waiter's removal): in Desk > *URY Manager PIN*, add their user and a different PIN. A manager may set a supervisor's approval PIN, since supervisors have no Desk to do it themselves.

At a station they type their sign-in PIN and land in the full POS (Dashboard, POS, Tables, Orders). Their document permissions are the waiter's and cashier's together, never the manager's back office: accounts, purchasing, stock, users and roles.

## Shared tables and waiter credit

By default only a table's own waiter (and cashiers, managers and admins) can change its order.

With **POS Profile > "Waiters Can Add to Other Waiters' Tables"** ticked, any waiter can add to another waiter's table, for example when the guest asks the nearest waiter for a soda.
- **They can only add.** Reducing or removing items stays with the table's waiter or a manager.
- **They can't print the bill.**
- **The order stays the first waiter's.**
- The kitchen and bar get a ticket with only the added items, as usual.

**Each waiter is credited with what they added.** The order keeps "Waiter Credits" rows (waiter, item, qty, amount). The Employee Sales and Employee Item Wise Sales reports give each waiter their items' share of the bill: waiter A raised 900 and waiter B 400, so A gets 900 and B 400. Orders from before this have no rows, and stay wholly the order's waiter's.

**Finding a table:** the Tables page has a search box that filters by table name.

## Several bills paid as one

When one customer pays for several orders, open one of them in Orders, go to **⋯ > Merge bill**, and tick the other bills. More bills can be added to a merged bill later.
- **Display:** the merged bill shows each bill as a chip on top, and below them all the items as one list. Tap a chip to see only that bill's items; tap it again for all of them.
- **Payment:** paying any one of them takes the combined total and settles them all together, each at its own amount. Change comes off the cash.
- **Cancelling one** takes it out of the merge; the others stay merged.

## Several bills on one table

When a restaurant is full, strangers may share a table but pay apart. Each group gets its own bill.
- **Choosing a bill:** tapping a table that already has an unpaid bill asks *"which bill?"*. Pick the group's bill, or **New bill on this table** for another group. Bills taken by another waiter are greyed out, unless shared tables are allowed.
- **Kept apart:** each bill has its own items, kitchen and bar tickets, bill print and payment.
- **Labels:** the table card shows **"2 bills"**. Orders shows **"T5 · Bill 1"** and **"T5 · Bill 2"**.
- **Freeing the table:** printing one group's bill keeps the table occupied while another group's bill is still open.

## Order tabs

The tabs above the cart hold several unfinished orders on one screen. Each tab stays on that screen until it is saved.

**POS Profile > "Hide Order Tabs"** keeps one order at a time on each screen. Opening an order from Orders then replaces the cart, after asking if it holds unsaved items.

## Manager approval

A cashier can **cancel an order**, and anyone below manager can **reduce or
remove items already sent to the kitchen**, only with a manager's approval.

1. The POS shows a PIN pad.
2. A manager types their **approval PIN** on the same screen. Nobody logs out.
3. The action goes through.

A **reason is always required**, for managers and supervisors too. Every approval is recorded in *URY Order Approval Log*: what was done, to
which order, who asked, who approved, the reason and the time.

- **Setting an approval PIN:** each manager sets their own under Desk > *URY
  Manager PIN*. An admin can set one for any manager.
- **Separate from sign-in:** the approval PIN is never the same as any waiter's
  station sign-in PIN, and it never opens a session.
- **Wrong PINs:** five wrong PINs in a row lock that cashier out of approvals
  for five minutes.

## The till: opening and closing

There is **one open till (POS session) per POS Profile** at a time.

**Opening:** a cashier opens the till and enters the opening float for each
payment mode. Waiters and managers never need to open one: they work inside
the till that is open.

**During the shift:**
- Every order belongs to the cashier whose till is open now.
- An order taken in one shift and paid in the next belongs to the cashier who
  took the payment.

**Closing:** the cashier taps **Close Shift**, counts each payment mode and
enters the amounts. Closing books the shift's sales into the accounts.
- Afterwards the POS offers **Print shift report**. It is optional: managers
  can find every closing later in the system (Desk > *POS Closing Entry*).
- A shift with no takings and no float can be closed at zero.

**Shift handover (several cashiers in a day):**
1. Cashier A closes their shift.
2. Cashier B logs in and opens a new till.

If B tries to open while A's till is still open, the POS says whose shift is
open. If A has left, a **manager** can close A's shift from the POS: Close
Shift then shows "You are closing the shift opened by A", and the closing is
recorded under A.

**Midnight:** ERPNext refuses orders and payments against a till opened on an
earlier day. After midnight the cashier (or a manager) must close the till and
open a new one; the POS says so in plain words.

## For developers

| Part | Where |
|---|---|
| Role levels and capabilities | `ury/ury/roles.py` (`level`, `can_bill`, `can_manage_tables`, `pos_capabilities`) |
| Capabilities in the POS | `getPosProfile` and `get_captain_context` return `capabilities`; `derivePOSCapabilities` in `@ury/core` uses them |
| Staff management | `ury/ury/api/staff.py` |
| Manager approval | `ury/ury/approvals.py`; POS: `pos/src/components/ManagerApproval.tsx` |
| Till and handover | `ury/ury/pos_session.py`; `check_opening_entry` in `ury/ury_pos/api.py` |
| Desk access migration | `ury/patches/v3_0/staff_without_desk_access.py` |

Tests: `ury.ury.test_roles`, `ury.ury.test_approvals`,
`ury.ury.test_shift_handover`. The approval and handover tests need a working
restaurant with today's till open; they write real orders and closings, so run
them on a test site only.
