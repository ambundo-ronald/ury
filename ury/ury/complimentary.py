"""Complimentary bills: food and drink the business gives away.

The POS Profile names the expense account ("Complimentary Expense Account").
The cashier marks an unpaid bill complimentary with a reason (no manager
PIN; who did it and why is logged in URY Order Approval Log). Then:

- what the bill used leaves stock at cost, charged to that account: a
  Material Issue Stock Entry with the stock items themselves (a soda) and
  the recipe ingredients of dishes (ury.ury.hooks.ury_recipe_stock);
- the bill is closed without a sale (no income, no payment), its kitchen
  tickets are left alone (the food was served), and its table is freed.

A stock problem (an ingredient short) never keeps the guests' table taken:
the Stock Entry stays a draft for a manager to fix and submit, and the bill
says so.
"""

import math

import frappe
from frappe import _
from frappe.utils import cint, flt

from ury.ury import approvals, roles
from ury.ury.hooks import ury_recipe_stock as recipe

ACCOUNT = "custom_complimentary_account"
FLAG = "custom_complimentary"
ENTRY = "custom_complimentary_stock_entry"


def enabled(pos_profile):
	return bool(pos_profile and frappe.db.get_value("POS Profile", pos_profile, ACCOUNT))


def items_used(invoice):
	"""{stock item: qty} a bill takes out of stock, and its dishes with no recipe or stock."""
	used, boms, uncosted = {}, {}, []
	for row in invoice.items:
		qty = flt(row.stock_qty) or flt(row.qty) * (flt(row.conversion_factor) or 1)
		if qty <= 0:
			continue
		if recipe.is_stock_item(row.item_code):
			used[row.item_code] = used.get(row.item_code, 0) + qty
			continue
		before = dict(used)
		recipe._explode(row.item_code, qty, used, boms, 0)
		if used == before:
			uncosted.append(row.item_name or row.item_code)
	return {item: qty for item, qty in used.items() if qty > 0}, uncosted


@frappe.whitelist(methods=["POST"])
def make_complimentary(invoice, reason):
	"""Close an unpaid bill as complimentary: its cost goes to the profile's expense account."""
	doc = frappe.get_doc("POS Invoice", invoice)
	if not roles.can_settle_payment(frappe.get_cached_doc("POS Profile", doc.pos_profile) if doc.pos_profile else None):
		frappe.throw(_("Only a cashier or manager can mark a bill complimentary."), frappe.PermissionError)
	if frappe.session.user != "Administrator":
		from ury.ury_pos.api import getBranch

		if doc.branch and doc.branch != getBranch():
			frappe.throw(_("This bill is from another branch."), frappe.PermissionError)
	if doc.docstatus != 0:
		frappe.throw(_("Only an unpaid bill can be made complimentary."))
	if doc.get("custom_merged_pos_invoice") or doc.get("custom_merge_group"):
		frappe.throw(_("This bill is merged with others. Make each bill complimentary on its own."))
	account = frappe.db.get_value("POS Profile", doc.pos_profile, ACCOUNT)
	if not account:
		frappe.throw(_("Set the Complimentary Expense Account on POS Profile {0} first.").format(doc.pos_profile))

	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Give a reason for the complimentary bill."))
	# No manager PIN: the cashier decides, and it's on record.
	frappe.get_doc(
		{
			"doctype": "URY Order Approval Log",
			"action": approvals.COMPLIMENTARY,
			"invoice": invoice,
			"requested_by": frappe.session.user,
			"approved_by": frappe.session.user,
			"reason": reason,
			"detail": _("Bill total {0}").format(doc.rounded_total or doc.grand_total),
			"time": frappe.utils.now_datetime(),
		}
	).insert(ignore_permissions=True)

	entry, uncosted, problem = _issue_stock(doc, account)
	_close_bill(doc, reason, entry)
	return {
		"stock_entry": entry.name if entry else None,
		"cost": flt(entry.get("total_outgoing_value")) if entry and entry.docstatus == 1 else None,
		"draft": bool(entry and entry.docstatus == 0),
		"problem": problem,
		"uncosted": uncosted,
	}


def _issue_stock(doc, account):
	used, uncosted = items_used(doc)
	if not used:
		return None, uncosted, None
	profile = frappe.db.get_value(
		"POS Profile", doc.pos_profile, ["warehouse", "custom_ingredients_warehouse", "cost_center"], as_dict=True
	)
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"stock_entry_type": "Material Issue",
			"purpose": "Material Issue",
			"company": doc.company,
			"remarks": _("Complimentary: {0} ({1})").format(doc.name, doc.restaurant_table or doc.order_type or ""),
		}
	)
	for item in sorted(used):
		# Items sold as they are come from the profile's warehouse; recipe
		# ingredients from the ingredients warehouse, as at closing.
		sold_as_is = any(r.item_code == item for r in doc.items)
		warehouse = profile.warehouse if sold_as_is else (profile.custom_ingredients_warehouse or profile.warehouse)
		uom = frappe.get_cached_value("Item", item, "stock_uom")
		qty = used[item]
		# A whole-number unit (pieces) can't go out in fractions: round up, as at closing.
		if cint(frappe.get_cached_value("UOM", uom, "must_be_whole_number")):
			qty = math.ceil(qty - 1e-9)
		entry.append(
			"items",
			{
				"item_code": item,
				"qty": flt(qty, 6),
				"uom": uom,
				"stock_uom": uom,
				"conversion_factor": 1,
				"s_warehouse": warehouse,
				"expense_account": account,
				"cost_center": profile.cost_center or doc.get("cost_center"),
			},
		)
	entry.insert(ignore_permissions=True)

	messages = len(frappe.local.message_log)
	frappe.db.savepoint("ury_complimentary")
	try:
		entry.flags.ignore_permissions = True
		entry.submit()
		return entry, uncosted, None
	except Exception as e:
		frappe.db.rollback(save_point="ury_complimentary")
		del frappe.local.message_log[messages:]
		problem = frappe.utils.strip_html(str(e)) or e.__class__.__name__
		entry.reload()
		entry.add_comment(
			"Comment", _("Complimentary bill {0}: not submitted ({1}). Fix it and submit.").format(doc.name, problem)
		)
		return entry, uncosted, problem


def _close_bill(doc, reason, entry):
	"""Closed without a sale, like a cancelled bill, but its kitchen tickets stand (it was served)."""
	from ury.ury.doctype.ury_order.ury_order import release_merge_cluster_tables

	frappe.db.sql("UPDATE `tabPOS Invoice Item` SET docstatus = 2 WHERE parent = %s", (doc.name,))
	frappe.db.set_value(
		"POS Invoice",
		doc.name,
		{
			"docstatus": 2,
			"status": "Cancelled",
			"cancel_reason": _("Complimentary: {0}").format(reason),
			FLAG: 1,
			ENTRY: entry.name if entry else None,
		},
		update_modified=True,
	)
	if doc.restaurant_table:
		release_merge_cluster_tables(doc.restaurant_table)


def for_day(branch, start, end):
	"""Bills given away between `start` and `end`, for the day report."""
	if not frappe.get_meta("POS Invoice").has_field(FLAG):
		return []
	rows = frappe.get_all(
		"POS Invoice",
		filters={FLAG: 1, "branch": branch, "modified": ["between", [start, end]]},
		fields=["name", "restaurant_table", "waiter", "rounded_total", "grand_total", "cancel_reason", ENTRY],
		order_by="modified asc",
	)
	for row in rows:
		row.total = flt(row.rounded_total) or flt(row.grand_total)
		row.cost = (
			flt(frappe.db.get_value("Stock Entry", row.get(ENTRY), "total_outgoing_value"))
			if row.get(ENTRY) and frappe.db.get_value("Stock Entry", row.get(ENTRY), "docstatus") == 1
			else None
		)
	return rows
