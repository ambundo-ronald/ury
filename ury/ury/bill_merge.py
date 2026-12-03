"""Merged bills: several unpaid bills paid as one (one customer pays for
several orders: 409, 348, 405 and 420 together).

The bills of a merge share `custom_merge_group`. Each keeps its own items,
and also carries a copy of every other bill's items in
`custom_merged_pos_invoice_details` (with the bill each came from) and their
total in `custom_merged_total`, so any one of them shows and prints the
whole bill. `custom_merged_pos_invoice` points to another bill of the group,
as it did for the two-bill merges made before groups (a pair linked to each
other with no group is still read as a group of two).

Paying one pays them all together (ury_order.make_invoice).
"""

import frappe
from frappe.utils import flt

GROUP = "custom_merge_group"
LINK = "custom_merged_pos_invoice"
DETAILS = "custom_merged_pos_invoice_details"
TOTAL = "custom_merged_total"


def members(invoice):
	"""The unpaid bills merged with `invoice` (a name or doc), itself first,
	then the others oldest first. Just itself when it isn't merged."""
	name = invoice if isinstance(invoice, str) else invoice.name
	group, link = frappe.db.get_value("POS Invoice", name, [GROUP, LINK]) or (None, None)
	if group:
		others = frappe.get_all(
			"POS Invoice",
			filters={GROUP: group, "docstatus": 0, "name": ["!=", name]},
			pluck="name",
			order_by="creation asc",
		)
	elif link and frappe.db.get_value("POS Invoice", link, "docstatus") == 0:
		others = [link]
	else:
		others = []
	return [name] + others


def bill_total(name):
	total, grand = frappe.db.get_value("POS Invoice", name, ["rounded_total", "grand_total"]) or (0, 0)
	return flt(total) or flt(grand)


def refresh(names, only=None):
	"""Give each bill in `names` (one merge) a fresh copy of the others'
	items and total. `only`: refresh just these bills."""
	from ury.ury.hooks.ury_pos_invoice import in_merge_sync

	group = None
	for name in names:
		group = group or frappe.db.get_value("POS Invoice", name, GROUP)
	items = {
		name: frappe.get_all(
			"POS Invoice Item",
			filters={"parent": name, "parenttype": "POS Invoice"},
			fields=["item_code", "item_name", "qty", "rate", "amount"],
			order_by="idx",
		)
		for name in names
	}
	totals = {name: bill_total(name) for name in names}

	with in_merge_sync():
		for name in only or names:
			others = [n for n in names if n != name]
			doc = frappe.get_doc("POS Invoice", name)
			doc.set(DETAILS, [])
			for other in others:
				for item in items[other]:
					doc.append(DETAILS, {**item, "source_invoice": other})
			doc.set(TOTAL, sum(totals[o] for o in others))
			doc.set(LINK, others[0] if others else None)
			if group and doc.meta.has_field(GROUP):
				doc.set(GROUP, group if others else None)
			doc.flags.ignore_permissions = True
			doc.flags.ignore_version = True
			doc.save()
			# Older sites fetched this from the one linked bill on save; a merge
			# of several bills needs all of them.
			frappe.db.set_value(
				"POS Invoice", name, TOTAL, sum(totals[o] for o in others), update_modified=False
			)


def unlink(name):
	"""Take a bill out of its merge (it was cancelled): the others stay merged
	with each other, or go back to plain bills if only one is left."""
	rest = [n for n in members(name) if n != name]
	frappe.db.set_value("POS Invoice", name, {LINK: None, TOTAL: 0, GROUP: None}, update_modified=False)
	frappe.db.delete("URY Merged POS Invoice Detail", {"parent": name, "parenttype": "POS Invoice"})
	if len(rest) == 1:
		frappe.db.set_value("POS Invoice", rest[0], {LINK: None, TOTAL: 0, GROUP: None}, update_modified=False)
		frappe.db.delete("URY Merged POS Invoice Detail", {"parent": rest[0], "parenttype": "POS Invoice"})
	elif rest:
		refresh(rest)
