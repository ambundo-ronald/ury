"""Reprints say COPY on top.

Each POS Invoice counts its prints in `custom_print_count`. The first print of
a bill, and the first receipt after payment, are the original; any print after
that is a copy. The count starts again when the bill's items change (a new
bill goes out) and when it's paid (the receipt is a new document for the
guest).
"""

import re

import frappe
from frappe.utils import cint, flt

FIELD = "custom_print_count"

BANNER = (
	'<div class="ury-copy-mark" style="text-align:center;font-weight:700;font-size:20px;'
	'letter-spacing:6px;border:2px solid #000;padding:2px 0;margin:0 0 8px;">COPY</div>'
)


def _enabled():
	return frappe.get_meta("POS Invoice").has_field(FIELD)


def is_copy(invoice):
	"""Printing `invoice` now would be a reprint."""
	if not invoice or not _enabled():
		return False
	return cint(frappe.db.get_value("POS Invoice", invoice, FIELD)) > 0


def count_print(invoice):
	"""One more print of `invoice` (and of the bills merged with it, which print as one)."""
	if not _enabled():
		return
	from ury.ury import bill_merge

	names = bill_merge.members(invoice)
	frappe.db.sql(
		f"update `tabPOS Invoice` set `{FIELD}` = coalesce(`{FIELD}`, 0) + 1 where name in %(names)s",
		{"names": tuple(names)},
	)


def reset_if_changed(doc):
	"""validate: items changed since the last print, so the next print is a new bill."""
	if doc.is_new() or doc.docstatus != 0 or not cint(doc.get(FIELD)):
		return
	before = frappe.db.get_value("POS Invoice", doc.name, ["total_qty", "grand_total"], as_dict=True)
	if before and (flt(before.total_qty) != flt(doc.total_qty) or flt(before.grand_total) != flt(doc.grand_total)):
		doc.set(FIELD, 0)


def reset_on_payment(doc):
	"""on_submit: the first receipt after payment is the original."""
	if _enabled() and cint(doc.get(FIELD)):
		doc.db_set(FIELD, 0, update_modified=False)


def mark(html):
	"""Put COPY at the top of a rendered print."""
	match = re.search(r'<div[^>]*class="(?:[^"]*\s)?print-format(?:\s[^"]*)?"[^>]*>', html) or re.search(
		r"<body[^>]*>", html, re.I
	)
	if match:
		return html[: match.end()] + BANNER + html[match.end() :]
	return BANNER + html


@frappe.whitelist()
def get_print_copy(invoice):
	"""For the POS printing through QZ: does this print need COPY on top?"""
	frappe.has_permission("POS Invoice", "read", doc=invoice, throw=True)
	return 1 if is_copy(invoice) else 0
