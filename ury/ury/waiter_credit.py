"""Shared tables and per-item waiter credit.

With the POS Profile setting "Waiters Can Add to Other Waiters' Tables" on,
any waiter may add items to another waiter's table (the guest asks the
nearest waiter for a soda). They may not reduce or remove items, print the
bill or take payment; the order stays the first waiter's.

Each waiter is credited with what they added: every order keeps rows of
(waiter, item, qty, amount) in "Waiter Credits". Waiter A raised 900 and
waiter B 400: the employee sales reports give A 900 and B 400 of the bill.
Orders from before this feature have no rows: the whole bill is the order's
waiter's, as before.
"""

import frappe
from frappe import _
from frappe.utils import flt

from ury.ury import roles

SETTING = "custom_waiters_add_to_other_tables"
TABLE = "custom_waiter_credits"


def shared_tables(pos_profile) -> bool:
	"""Whether the POS Profile lets waiters add to each other's tables."""
	if not pos_profile:
		return False
	if isinstance(pos_profile, str):
		value = frappe.db.get_value("POS Profile", pos_profile, SETTING)
	else:
		value = pos_profile.get(SETTING)
	# A real Check field holds 0 or 1; anything else (a mock, None) is off.
	return value in (1, "1", True)


def can_add_to_others(pos_profile, user=None) -> bool:
	"""A waiter (or above) may add items to a table that is not theirs."""
	return shared_tables(pos_profile) and roles.level(None, user) >= roles.WAITER


def refuse_reductions_by_helper(invoice, reduced):
	"""A waiter adding to another waiter's table may only add."""
	if reduced:
		owner = frappe.db.get_value("User", invoice.waiter, "full_name") or invoice.waiter
		frappe.throw(
			_("You can add items to this table, but only {0} or a manager can reduce or remove them.").format(owner),
			frappe.PermissionError,
		)


def update_credits(invoice, previous_qty, priced_items, user=None):
	"""Credit `user` with the quantity they added; take reductions off the latest credits.

	`previous_qty` is {item_code: qty} before this change (empty for a new
	order); `priced_items` are the invoice lines being saved.
	"""
	if not invoice.meta.has_field(TABLE):
		return
	user = user or frappe.session.user
	fields = ("waiter", "item_code", "item_name", "qty", "amount")
	rows = [{f: r.get(f) for f in fields} for r in invoice.get(TABLE) or []]

	# An order from before credits existed: what it already had is its waiter's.
	if not rows and previous_qty:
		for item_code, qty in previous_qty.items():
			if qty > 0:
				rows.append(_row(invoice.waiter or user, item_code, qty, _rate(priced_items, item_code)))

	requested, names = {}, {}
	for line in priced_items:
		code = line.get("item_code")
		requested[code] = requested.get(code, 0) + flt(line.get("qty"))
		names.setdefault(code, line.get("item_name"))

	for code in set(requested) | set(previous_qty):
		delta = requested.get(code, 0) - flt(previous_qty.get(code, 0))
		if delta > 1e-9:
			rows.append(_row(user, code, delta, _rate(priced_items, code), names.get(code)))
		elif delta < -1e-9:
			_take_off(rows, code, -delta)

	invoice.set(TABLE, [])
	for row in rows:
		if flt(row["qty"]) > 1e-9:
			invoice.append(TABLE, row)


def _rate(priced_items, code):
	for line in priced_items:
		if line.get("item_code") == code:
			return flt(line.get("rate"))
	return 0


def _row(waiter, item_code, qty, rate, item_name=None):
	return {
		"waiter": waiter,
		"item_code": item_code,
		"item_name": item_name or frappe.get_cached_value("Item", item_code, "item_name"),
		"qty": flt(qty, 6),
		"amount": flt(qty * rate, 2),
	}


def _take_off(rows, item_code, qty):
	"""Remove `qty` of an item from the most recent credits first."""
	for i in range(len(rows) - 1, -1, -1):
		if qty <= 1e-9:
			break
		row = rows[i]
		if row["item_code"] != item_code:
			continue
		take = min(flt(row["qty"]), qty)
		rate = flt(row["amount"]) / flt(row["qty"]) if flt(row["qty"]) else 0
		row["qty"] = flt(row["qty"]) - take
		row["amount"] = flt(row["qty"] * rate, 2)
		qty -= take


def move_credits(source, target, moved):
	"""Split bill: move the credits for `moved` ({item_code: qty}) from `source`
	to `target`, most recent first, so each waiter keeps credit for exactly
	the items on each bill."""
	if not source.meta.has_field(TABLE) or not source.get(TABLE):
		return
	fields = ("waiter", "item_code", "item_name", "qty", "amount")
	rows = [{f: r.get(f) for f in fields} for r in source.get(TABLE)]
	taken = []
	for item_code, qty in moved.items():
		for i in range(len(rows) - 1, -1, -1):
			if qty <= 1e-9:
				break
			row = rows[i]
			if row["item_code"] != item_code or flt(row["qty"]) <= 1e-9:
				continue
			take = min(flt(row["qty"]), qty)
			rate = flt(row["amount"]) / flt(row["qty"])
			taken.append({**row, "qty": flt(take, 6), "amount": flt(take * rate, 2)})
			row["qty"] = flt(row["qty"]) - take
			row["amount"] = flt(row["qty"] * rate, 2)
			qty -= take

	source.set(TABLE, [])
	for row in rows:
		if flt(row["qty"]) > 1e-9:
			source.append(TABLE, row)
	for row in taken:
		target.append(TABLE, row)
