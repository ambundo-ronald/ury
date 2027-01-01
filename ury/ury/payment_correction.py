"""Correct how a paid bill was paid, while its shift is still open.

A cashier who records a bill as Cash when the customer paid by M-Pesa (or the
other way round) used to cancel the bill and make it again, which left a
duplicate bill, a new bill number and a stuck table. Here only the payment
lines change: the bill keeps its number, items, table and waiter.

Until the shift is closed, ERPNext has posted nothing for a POS Invoice: the
closing merges the bills into Sales Invoices and posts them then, reading
each bill's payment lines. So changing the lines before the close is clean,
and the closing counts the corrected amounts. After the close the books are
posted and a return is needed instead.

Like cancelling, it needs a reason and, below manager, a manager's PIN. It is
recorded in URY Order Approval Log and as a comment on the bill. M-Pesa the
bill used goes back to the list; M-Pesa chosen now is claimed as when paying.
"""

import json

import frappe
from frappe import _
from frappe.model.naming import set_new_name
from frappe.utils import flt, fmt_money, now_datetime

from ury.ury import approvals, bill_merge, roles
from ury.ury.payments import mpesa


def _bill_total(doc) -> float:
	return flt(doc.rounded_total) or flt(doc.grand_total)


def _closed_by(doc):
	"""The submitted closing that counted this bill, if any."""
	rows = frappe.db.sql(
		"""select pce.name from `tabPOS Invoice Reference` r
		join `tabPOS Closing Entry` pce on pce.name = r.parent
		where r.pos_invoice = %s and pce.docstatus = 1 and pce.status in ('Submitted', 'Queued')
		limit 1""",
		doc.name,
	)
	if rows:
		return rows[0][0]
	if frappe.db.table_exists("Sub POS Invoices"):
		rows = frappe.db.sql(
			"""select spc.name from `tabSub POS Invoices` r
			join `tabSub POS Closing` spc on spc.name = r.parent
			where r.pos_invoice = %s and spc.docstatus = 1
			limit 1""",
			doc.name,
		)
		if rows:
			return rows[0][0]
	return None


def check_correctable(doc):
	"""Raise unless this bill's payment may be corrected."""
	if doc.docstatus != 1:
		frappe.throw(_("Only a paid bill's payment can be corrected."))
	if doc.get("is_return"):
		frappe.throw(_("A return's payment can't be corrected here."))
	if doc.get("custom_complimentary"):
		frappe.throw(_("A complimentary bill has no payment to correct."))
	if doc.get(bill_merge.GROUP) or doc.get(bill_merge.LINK):
		frappe.throw(_("This bill was paid together with other bills; its payment can't be corrected here."))
	closing = doc.consolidated_invoice or _closed_by(doc)
	if closing or doc.status == "Consolidated":
		frappe.throw(
			_("This bill's shift is already closed ({0}), so its payment can't be changed. Make a return instead.").format(
				closing or doc.status
			)
		)


def describe(rows) -> str:
	"""'Cash 1,200 + M-Pesa 500 (TKA1)' for the payment lines that carry money."""
	parts = []
	for row in rows:
		amount = flt(row.get("amount"))
		if amount <= 0:
			continue
		text = f"{row.get('mode_of_payment')} {fmt_money(amount, precision=0)}"
		if row.get("reference_no"):
			text += f" ({row.get('reference_no')})"
		parts.append(text)
	return " + ".join(parts) or _("nothing")


@frappe.whitelist()
def get_correction(invoice):
	"""What the bill was paid with, for the correction screen, or why it can't be corrected."""
	doc = frappe.get_doc("POS Invoice", invoice)
	roles.require_payment_permission(doc.pos_profile)
	check_correctable(doc)
	return {
		"name": doc.name,
		"total": _bill_total(doc),
		"payments": [
			{"mode_of_payment": p.mode_of_payment, "amount": flt(p.amount), "reference_no": p.reference_no or ""}
			for p in doc.payments
			if flt(p.amount) > 0
		],
		"description": describe(doc.payments),
	}


@frappe.whitelist(methods=["POST"])
def correct_payment(invoice, payments, reason=None, approval_pin=None):
	"""Replace the paid bill's payment lines with `payments` (same shape as
	make_invoice's). The total must cover the bill; cash over it is change."""
	# One change at a time on a bill: lock it before reading.
	frappe.db.sql("select name from `tabPOS Invoice` where name = %s for update", invoice)
	doc = frappe.get_doc("POS Invoice", invoice)
	roles.require_payment_permission(doc.pos_profile)
	check_correctable(doc)

	if isinstance(payments, str):
		payments = json.loads(payments)
	allowed = set(frappe.get_all("POS Payment Method", filters={"parent": doc.pos_profile}, pluck="mode_of_payment"))
	for row in payments:
		if row.get("mode_of_payment") not in allowed:
			frappe.throw(_("{0} is not a payment method of this POS Profile.").format(row.get("mode_of_payment")))
		if flt(row.get("amount")) < 0:
			frappe.throw(_("A payment amount can't be negative."))
	payments = [row for row in payments if flt(row.get("amount")) > 0]
	if not payments:
		frappe.throw(_("Enter how the bill was paid."))

	total = _bill_total(doc)
	if sum(flt(row["amount"]) for row in payments) + 0.005 < total:
		frappe.throw(_("The payments must add up to the bill, {0}.").format(fmt_money(total, precision=0)))

	before = describe(doc.payments)
	approver = approvals.approve(
		approvals.CORRECT_PAYMENT, doc.name, reason=reason, approval_pin=approval_pin, detail=_("Was: {0}").format(before)
	)

	# M-Pesa this bill used goes back to the list first, so it can be chosen again.
	released = mpesa.release_for_invoice(doc)
	mpesa.claim_for_invoice(doc, payments)

	from ury.ury.doctype.ury_order.ury_order import keep_change_out_of_cash

	payments = keep_change_out_of_cash(payments, total)
	if sum(flt(row["amount"]) for row in payments) + 0.005 < total:
		frappe.throw(_("The payments must add up to the bill, {0}.").format(fmt_money(total, precision=0)))
	_write_payments(doc, payments, total)

	after = describe(doc.payments)
	reason_text = (reason or "").strip().rstrip(".")
	note = _("Payment corrected: {0} → {1}. Reason: {2}.").format(before, after, reason_text)
	if approver != frappe.session.user:
		note += " " + _("Approved by {0}.").format(approver)
	doc.add_comment("Info", note)
	return {"before": before, "after": after, "released": released}


def _write_payments(doc, payments, total):
	"""Set the bill's payment lines to `payments` without re-saving the
	submitted bill: nothing is posted for it until the shift closes."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account

	wanted = {}
	for row in payments:
		mode = row["mode_of_payment"]
		entry = wanted.setdefault(mode, {"amount": 0.0, "refs": []})
		entry["amount"] += flt(row["amount"])
		if row.get("reference_no"):
			entry["refs"].append(row["reference_no"])

	rate = flt(doc.conversion_rate) or 1
	present = {row.mode_of_payment for row in doc.payments}
	for mode in wanted:
		if mode not in present:
			doc.append(
				"payments",
				{
					"mode_of_payment": mode,
					"account": get_bank_cash_account(mode, doc.company).get("account"),
					"type": frappe.get_cached_value("Mode of Payment", mode, "type"),
				},
			)

	paid = 0.0
	for row in doc.payments:
		entry = wanted.get(row.mode_of_payment)
		row.amount = flt(entry["amount"], 2) if entry else 0
		row.base_amount = flt(row.amount * rate, 2)
		row.reference_no = ", ".join(entry["refs"])[:140] if entry and entry["refs"] else None
		paid += row.amount
		row.docstatus = 1
		if row.name and frappe.db.exists(row.doctype, row.name):
			row.db_update()
		else:
			set_new_name(row)
			row.db_insert()

	doc.paid_amount = flt(paid, 2)
	doc.base_paid_amount = flt(paid * rate, 2)
	doc.change_amount = flt(max(0, paid - total), 2)
	doc.base_change_amount = flt(doc.change_amount * rate, 2)
	doc.modified = now_datetime()
	doc.modified_by = frappe.session.user
	doc.db_update()
