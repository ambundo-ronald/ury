"""Take recipe ingredients out of stock when a cashier closes the shift.

Menu dishes are usually non-stock items with a BOM (the recipe). ERPNext
deducts only stock items when the shift's invoices are consolidated, so
without this the ingredients are bought in but never used up.

When the POS Profile has "Deduct Recipe Ingredients at Closing" on, submitting
a POS Closing Entry posts one Material Issue Stock Entry for every ingredient
the shift's paid dishes used, from the profile's Ingredients Warehouse, charged
to the company's cost of goods sold. Returns in the shift count against it.

A stock problem (an ingredient short, no valuation rate) never stops the
closing: the Stock Entry is left as a draft on the closing entry for a manager
to fix and submit. Cancelling the closing cancels or deletes it.
"""

import math

import frappe
from frappe import _
from frappe.utils import cint, flt

LINK_FIELD = "custom_pos_closing_entry"
MAX_DEPTH = 5


def on_submit(doc, method=None):
	profile = frappe.db.get_value(
		"POS Profile",
		doc.pos_profile,
		["custom_deduct_recipe_ingredients", "custom_ingredients_warehouse", "warehouse", "cost_center"],
		as_dict=True,
	)
	if not profile or not cint(profile.custom_deduct_recipe_ingredients):
		return
	if frappe.db.exists("Stock Entry", {LINK_FIELD: doc.name, "docstatus": ["<", 2]}):
		return

	warehouse = profile.custom_ingredients_warehouse or profile.warehouse
	ingredients = ingredients_used(sold_dishes(doc))
	if not warehouse or not ingredients:
		return

	entry = build_stock_entry(doc, warehouse, profile.cost_center, ingredients)
	entry.insert(ignore_permissions=True)

	messages = len(frappe.local.message_log)
	frappe.db.savepoint("ury_recipe_stock")
	try:
		entry.submit()
	except Exception as e:
		frappe.db.rollback(save_point="ury_recipe_stock")
		del frappe.local.message_log[messages:]
		reason = frappe.utils.strip_html(str(e)) or e.__class__.__name__
		doc.add_comment(
			"Comment",
			_("Recipe ingredients were not deducted: {0}. Fix it and submit Stock Entry {1}.").format(
				reason, entry.name
			),
		)
		frappe.msgprint(
			_("The shift is closed, but its recipe ingredients are in draft Stock Entry {0}: {1}").format(
				entry.name, reason
			),
			title=_("Ingredients not deducted"),
			indicator="orange",
		)


def on_cancel(doc, method=None):
	for name, docstatus in frappe.get_all(
		"Stock Entry", {LINK_FIELD: doc.name, "docstatus": ["<", 2]}, ["name", "docstatus"], as_list=True
	):
		entry = frappe.get_doc("Stock Entry", name)
		entry.flags.ignore_permissions = True
		if docstatus == 1:
			entry.cancel()
		else:
			entry.delete(ignore_permissions=True)


def sold_dishes(doc):
	"""{item_code: stock qty} sold in the closing, returns subtracted."""
	sources = []
	pos_invoices = [r.pos_invoice for r in doc.get("pos_invoices") or doc.get("pos_transactions") or [] if r.get("pos_invoice")]
	if pos_invoices:
		sources.append(("POS Invoice Item", pos_invoices))
	sales_invoices = [r.sales_invoice for r in doc.get("sales_invoices") or [] if r.get("sales_invoice")]
	if sales_invoices:
		sources.append(("Sales Invoice Item", sales_invoices))

	sold = {}
	for child, parents in sources:
		for row in frappe.get_all(
			child,
			filters={"parent": ["in", parents], "docstatus": 1},
			fields=["item_code", "stock_qty", "qty", "conversion_factor"],
		):
			qty = flt(row.stock_qty) or flt(row.qty) * (flt(row.conversion_factor) or 1)
			sold[row.item_code] = sold.get(row.item_code, 0) + qty
	return {item: qty for item, qty in sold.items() if qty > 0}


def ingredients_used(sold):
	"""{stock item: qty} the sold dishes' recipes use.

	Only dishes that are not stock items are exploded: ERPNext already takes
	stock items sold over the counter (a soda) out at closing. A recipe line
	that is itself a non-stock item with a recipe (a house sauce made fresh)
	is exploded too; a stock item is taken as it is.
	"""
	used, boms = {}, {}
	for item, qty in sold.items():
		if is_stock_item(item):
			continue
		_explode(item, qty, used, boms, 0)
	return {item: qty for item, qty in used.items() if qty > 0}


def _explode(item, qty, used, boms, depth):
	if item not in boms:
		boms[item] = default_bom(item)
	bom = boms[item]
	if not bom or depth > MAX_DEPTH:
		return
	for line in bom["items"]:
		need = qty * line["per_unit"]
		if is_stock_item(line["item_code"]):
			used[line["item_code"]] = used.get(line["item_code"], 0) + need
		else:
			_explode(line["item_code"], need, used, boms, depth + 1)


def is_stock_item(item):
	return cint(frappe.get_cached_value("Item", item, "is_stock_item"))


def default_bom(item):
	name = frappe.get_cached_value("Item", item, "default_bom") or frappe.db.get_value(
		"BOM", {"item": item, "is_default": 1, "is_active": 1, "docstatus": 1}, "name"
	)
	if not name:
		return None
	quantity = flt(frappe.db.get_value("BOM", name, "quantity")) or 1
	return {
		"name": name,
		"items": [
			{"item_code": r.item_code, "per_unit": flt(r.stock_qty) / quantity}
			for r in frappe.get_all(
				"BOM Item", {"parent": name, "parenttype": "BOM"}, ["item_code", "stock_qty"], order_by="idx"
			)
		],
	}


def build_stock_entry(doc, warehouse, cost_center, ingredients):
	company = doc.company or frappe.db.get_value("Warehouse", warehouse, "company")
	expense_account = frappe.get_cached_value("Company", company, "default_expense_account")
	entry = frappe.new_doc("Stock Entry")
	entry.update(
		{
			"stock_entry_type": "Material Issue",
			"purpose": "Material Issue",
			"company": company,
			"from_warehouse": warehouse,
			LINK_FIELD: doc.name,
			"remarks": _("Recipe ingredients used by the dishes sold in {0}").format(doc.name),
		}
	)
	if doc.get("posting_date"):
		entry.set_posting_time = 1
		entry.posting_date = doc.posting_date
		if doc.get("posting_time"):
			entry.posting_time = doc.posting_time

	for item in sorted(ingredients):
		uom = frappe.get_cached_value("Item", item, "stock_uom")
		qty = ingredients[item]
		qty = math.ceil(qty - 1e-9) if cint(frappe.get_cached_value("UOM", uom, "must_be_whole_number")) else flt(qty, 6)
		row = {
			"item_code": item,
			"qty": qty,
			"uom": uom,
			"stock_uom": uom,
			"conversion_factor": 1,
			"s_warehouse": warehouse,
		}
		if expense_account:
			row["expense_account"] = expense_account
		if cost_center:
			row["cost_center"] = cost_center
		entry.append("items", row)
	return entry
