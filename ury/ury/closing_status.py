"""What happened to a POS close.

ERPNext submits a POS Closing Entry at once, then merges the shift's bills
into Sales Invoices in a background job when there are ten or more. If that
job fails, the entry is left "Failed" with an ``error_message`` and the shift
stays open, but nobody at the till is told. The POS asks here after a close,
and when the close screen opens, so it can show the cashier what went wrong.
"""

import frappe
from frappe import _

from ury.ury import roles

UNFINISHED = ("Queued", "Failed")


def _closing(name):
	doc = frappe.get_doc("POS Closing Entry", name)
	if doc.user != frappe.session.user and not roles.is_manager():
		doc.check_permission("read")
	return doc


def _state(doc):
	return {
		"name": doc.name,
		"status": doc.status,
		"docstatus": doc.docstatus,
		"pos_opening_entry": doc.pos_opening_entry,
		"error_message": (doc.error_message or "") if doc.status == "Failed" else "",
	}


@frappe.whitelist()
def get_closing_status(name):
	"""Status of one POS Closing Entry: Queued, Submitted or Failed."""
	return _state(_closing(name))


@frappe.whitelist()
def unfinished_close(pos_opening_entry):
	"""The latest close of this session still queued or failed, if the session
	is still open. Lets the close screen show a failure the cashier never saw."""
	if frappe.db.get_value("POS Opening Entry", pos_opening_entry, "status") != "Open":
		return None
	rows = frappe.get_all(
		"POS Closing Entry",
		filters={"pos_opening_entry": pos_opening_entry, "docstatus": 1},
		fields=["name", "status"],
		order_by="creation desc",
		limit=1,
	)
	if not rows or rows[0].status not in UNFINISHED:
		return None
	return _state(_closing(rows[0].name))


@frappe.whitelist(methods=["POST"])
def retry_close(name):
	"""Run a failed close again on the same entry instead of making a new one."""
	doc = _closing(name)
	if doc.status != "Failed":
		frappe.throw(_("Only a failed close can be tried again."))
	if doc.user != frappe.session.user and not roles.is_manager():
		frappe.throw(_("Only the cashier or a manager can retry this close."), frappe.PermissionError)
	try:
		doc.retry()
	except Exception:
		# Fewer than ten bills run here and now rather than in the background:
		# the failure is recorded on the entry, so report it like a queued one.
		frappe.db.rollback()
		doc.reload()
		if doc.status != "Failed":
			doc.db_set("status", "Failed")
		if not doc.error_message:
			doc.db_set("error_message", _error_text())
		frappe.db.commit()
	doc.reload()
	return _state(doc)


def _error_text():
	from erpnext.accounts.doctype.pos_invoice_merge_log.pos_invoice_merge_log import get_error_message

	message = frappe.message_log.pop() if frappe.message_log else frappe.get_traceback()
	text = get_error_message(message)
	return text if isinstance(text, str) else frappe.as_json(text)
