"""M-Pesa at the URY POS, on top of the frappe_mpsa_payments app (Navari).

URY does not talk to Safaricom itself. When that app is installed and has
Mpesa Settings for the company, the cashier can:

- pick payments the customer already sent to the Paybill or Till: draft
  "Mpesa C2B Payment Register" records the app creates from Safaricom's
  C2B callback; or
- send an STK push: an "Mpesa Express Request" for the POS Invoice, which
  the app sends to Safaricom and marks Completed (with the M-Pesa code) or
  Failed from Safaricom's callback. (A Payment Request is not used: for a
  draft POS Invoice the app's success handler tries to make a Payment Entry,
  fails, and never marks it paid.)

The chosen payments are only claimed when the bill is settled
(`claim_for_invoice`, called from `make_invoice` in the same transaction),
so a failed settlement claims nothing.

A received payment bigger than the bill can either be used whole, the
excess handed back as change, or shared: the bill takes only what it needs
and the rest stays on the payment for another bill, at any till of the same
business. Each use is a "URY Mpesa Allocation"; the payment is marked used
(submitted) once nothing is left, so it can never pay more than it brought.
Any Mode of Payment of type "Phone" in the POS Profile is treated as M-Pesa.
Sites without the app see no change.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, flt, now_datetime

from ury.ury import roles

APP = "frappe_mpsa_payments"
C2B = "Mpesa C2B Payment Register"
EXPRESS = "Mpesa Express Request"
SETTINGS = "Mpesa Settings"
ALLOCATION = "URY Mpesa Allocation"
# Amounts closer than this are equal (M-Pesa is whole shillings).
TOLERANCE = 0.005
# Unused payments shown before the cashier types anything.
RECENT_HOURS = 6
MAX_RESULTS = 20
# How far back a shared payment with some left is listed without a search.
SHARED_DAYS = 30


def installed() -> bool:
	return APP in frappe.get_installed_apps()


def _phone_modes(pos_profile) -> list[str]:
	"""The POS Profile's modes of payment of type Phone, in the profile's order."""
	modes = frappe.get_all(
		"POS Payment Method", filters={"parent": pos_profile}, pluck="mode_of_payment", order_by="idx"
	)
	if not modes:
		return []
	phone = set(
		frappe.get_all("Mode of Payment", filters={"name": ["in", modes], "type": "Phone"}, pluck="name")
	)
	return [m for m in modes if m in phone]


def _settings(company) -> list[frappe._dict]:
	if not frappe.db.exists("DocType", SETTINGS):
		return []
	return frappe.get_all(
		SETTINGS,
		filters={"company": company},
		fields=["name", "business_shortcode", "till_number", "payment_gateway_name", "sandbox"],
	)


def _shortcodes(company) -> list[str]:
	"""Paybill and Till numbers payments for this company arrive on."""
	codes = []
	for s in _settings(company):
		for code in (s.business_shortcode, s.till_number):
			if code and str(code) not in codes:
				codes.append(str(code))
	return codes


def _profile(pos_profile):
	return frappe.get_cached_doc("POS Profile", pos_profile)


def _require_cashier(pos_profile):
	profile = _profile(pos_profile)
	if not roles.can_bill(pos_profile=profile):
		frappe.throw(_("Only a cashier or manager can take M-Pesa payments."), frappe.PermissionError)
	return profile


def _draft_invoice(invoice, pos_profile):
	doc = frappe.get_doc("POS Invoice", invoice)
	if doc.pos_profile != pos_profile:
		frappe.throw(_("This order belongs to another POS Profile."), frappe.PermissionError)
	if doc.docstatus != 0:
		frappe.throw(_("This order is already settled."))
	return doc


@frappe.whitelist()
def get_config(pos_profile):
	"""Whether this POS can take M-Pesa, and with which modes of payment."""
	profile = _require_cashier(pos_profile)
	off = {"enabled": False, "modes": [], "stk": False, "issues": []}
	if not installed():
		return off

	issues = []
	modes = _phone_modes(pos_profile)
	if not modes:
		issues.append(_("Add an M-Pesa Mode of Payment (type Phone) to the POS Profile."))
	settings = _settings(profile.company)
	if not settings:
		issues.append(_("Create Mpesa Settings for {0}.").format(profile.company))
	return {
		"enabled": bool(modes and settings),
		"modes": modes,
		"stk": bool(_stk_settings(profile.company)),
		"issues": issues,
	}


@frappe.whitelist()
def search_received(pos_profile, search=None):
	"""Unused M-Pesa payments received on this company's Paybill/Till, each
	with what is left on it: a payment another bill took a share of shows
	only the rest.

	With no search text: those from the last few hours, and any with a share
	left, newest first. With text (3 characters or more): matching name,
	phone, M-Pesa code or account reference, any age. A number of any length
	(e.g. "850" or "1,500") also matches the amount received or left."""
	profile = _require_cashier(pos_profile)
	if not installed():
		return []
	codes = _shortcodes(profile.company)
	if not codes:
		return []

	fields = ["name", "transid", "full_name", "msisdn", "transamount", "billrefnumber", "creation"]
	filters = {"docstatus": 0, "businessshortcode": ["in", codes]}
	search = (search or "").strip()
	amount = None
	if search:
		amount = _as_amount(search)
		if len(search) < 3 and amount is None:
			return []
		like = f"%{search}%"
		or_filters = [
			[C2B, "full_name", "like", like],
			[C2B, "msisdn", "like", like],
			[C2B, "transid", "like", like],
			[C2B, "billrefnumber", "like", like],
		]
		if amount is not None:
			or_filters.append([C2B, "transamount", "=", amount])
		rows = frappe.get_all(C2B, filters=filters, or_filters=or_filters, fields=fields, order_by="creation desc", limit=MAX_RESULTS)
	else:
		recent = {**filters, "creation": [">=", add_to_date(now_datetime(), hours=-RECENT_HOURS)]}
		rows = frappe.get_all(C2B, filters=recent, fields=fields, order_by="creation desc", limit=MAX_RESULTS)

	# Payments a bill already took a share of: the rest is usually for a bill
	# being paid right now, perhaps at another till, so list them too (for a
	# search, only when the amount left is what was typed).
	if not search or amount is not None:
		seen = {r.name for r in rows}
		more = [n for n in _shared_payments() if n not in seen]
		if more:
			extra = frappe.get_all(C2B, filters={**filters, "name": ["in", more]}, fields=fields)
			if search:
				left_now = _used([r.name for r in extra])
				extra = [r for r in extra if abs(flt(r.transamount) - left_now.get(r.name, 0) - amount) < TOLERANCE]
			rows += extra

	used = _used([r.name for r in rows])
	result = []
	for r in rows:
		left = flt(flt(r.transamount) - used.get(r.name, 0), 2)
		if left <= TOLERANCE:
			continue
		result.append(
			{
				"name": r.name,
				"code": r.transid,
				"payer": r.full_name or "",
				"phone": _mask_phone(r.msisdn),
				"amount": left,
				"total": flt(r.transamount),
				"reference": r.billrefnumber or "",
				"received": str(r.creation),
			}
		)
	result.sort(key=lambda r: r["received"], reverse=True)
	return result[:MAX_RESULTS]


def _used(names) -> dict:
	"""How much of each payment bills have already used."""
	if not names or not frappe.db.table_exists(ALLOCATION):
		return {}
	from frappe.query_builder.functions import Sum

	a = frappe.qb.DocType(ALLOCATION)
	rows = (
		frappe.qb.from_(a)
		.select(a.mpesa_payment, Sum(a.amount).as_("used"))
		.where(a.mpesa_payment.isin(list(names)))
		.groupby(a.mpesa_payment)
		.run(as_dict=True)
	)
	return {r.mpesa_payment: flt(r.used) for r in rows}


def _shared_payments() -> list[str]:
	"""Payments bills took a share of lately that still have some left."""
	if not frappe.db.table_exists(ALLOCATION):
		return []
	names = frappe.get_all(
		ALLOCATION,
		filters={"creation": [">=", add_to_date(now_datetime(), days=-SHARED_DAYS)]},
		pluck="mpesa_payment",
		distinct=True,
	)
	if not names:
		return []
	return frappe.get_all(C2B, filters={"name": ["in", names], "docstatus": 0}, pluck="name")


def _as_amount(text):
	"""The amount typed into the search, or None: "1,500", "KES 850" and "850.00" all count."""
	cleaned = text.upper().replace("KES", "").replace("KSH", "").replace(",", "").strip()
	try:
		value = float(cleaned)
	except ValueError:
		return None
	return value if value > 0 else None


def _mask_phone(msisdn) -> str:
	"""Safaricom may send a full number or a hash; show only the end of a number."""
	value = str(msisdn or "")
	return f"…{value[-3:]}" if value.isdigit() and len(value) > 6 else ""


def _stk_settings(company):
	"""Mpesa Settings that can send STK pushes: the app creates a Payment Gateway for each."""
	if not frappe.db.exists("DocType", "Payment Gateway"):
		return None
	for row in _settings(company):
		if frappe.db.exists("Payment Gateway", {"gateway_controller": row.name}):
			return row
	return None


def normalise_phone(phone) -> str:
	"""07XXXXXXXX, 7XXXXXXXX, +2547XXXXXXXX or 2547XXXXXXXX -> 2547XXXXXXXX."""
	digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
	if digits.startswith("254"):
		digits = digits[3:]
	digits = digits.lstrip("0")
	if len(digits) != 9 or digits[0] not in "17":
		frappe.throw(_("Enter a Safaricom number like 0712 345 678."))
	return "254" + digits


@frappe.whitelist()
def request_stk(pos_profile, invoice, phone, amount):
	"""Send an M-Pesa prompt to the customer's phone for this order."""
	profile = _require_cashier(pos_profile)
	if not installed():
		frappe.throw(_("M-Pesa is not set up on this site."))
	doc = _draft_invoice(invoice, pos_profile)
	amount = flt(amount)
	if amount < 1:
		frappe.throw(_("Enter the amount to request."))
	if amount > flt(doc.rounded_total or doc.grand_total) + 0.5:
		frappe.throw(_("The amount is more than the bill."))
	phone = normalise_phone(phone)
	settings = _stk_settings(profile.company)
	if not settings:
		frappe.throw(_("M-Pesa prompts are not set up for {0}.").format(profile.company))

	request = frappe.get_doc(
		{
			"doctype": EXPRESS,
			"settings": settings.name,
			"phone_number": phone,
			# M-Pesa takes whole shillings.
			"amount": int(round(amount)),
			"timestamp": now_datetime(),
			"reference_doctype": "POS Invoice",
			"reference_name": doc.name,
		}
	)
	request.flags.ignore_permissions = True
	request.insert(ignore_permissions=True)
	# Submitting makes the app call Safaricom, which sends the prompt.
	request.submit()

	sent = frappe.db.get_value(EXPRESS, request.name, ["checkout_request_id", "response_description"], as_dict=True)
	if not sent.checkout_request_id:
		frappe.throw(
			_("M-Pesa did not accept the request. {0}").format(sent.response_description or _("Check the Mpesa Settings and the Error Log."))
		)
	return {"request": request.name, "phone": f"…{phone[-3:]}", "amount": int(round(amount))}


@frappe.whitelist()
def stk_status(pos_profile, request):
	"""Paid, waiting or failed, for the cashier's screen to poll."""
	_require_cashier(pos_profile)
	row = frappe.db.get_value(
		EXPRESS,
		request,
		["status", "amount", "transaction_id", "result_desc", "reference_doctype", "docstatus"],
		as_dict=True,
	)
	if not row or row.reference_doctype != "POS Invoice":
		frappe.throw(_("M-Pesa request not found."))
	if row.status == "Completed":
		return {"status": "paid", "amount": flt(row.amount), "receipt": row.transaction_id or ""}
	if row.status == "Failed" or row.docstatus == 2:
		return {"status": "failed", "message": row.result_desc or _("The customer did not complete the payment.")}
	return {"status": "waiting"}


def claim_for_invoice(invoice, payments) -> list[dict]:
	"""Claim the M-Pesa payments chosen for these payment rows.

	Called from make_invoice before the invoice is saved, in the same
	transaction: if settling fails, nothing is claimed. M-Pesa rows get their
	claimed amount and a reference_no (the M-Pesa codes); other rows are left
	unchanged. Returns the M-Pesa rows.

	By default every chosen payment is used whole (what is over the bill is
	handed back as change). A row with ``mpesa_keep_balance`` takes only its
	amount from the received payments, in the order chosen, and leaves the
	rest on the last one for another bill."""
	claimed_rows = []
	for row in payments:
		c2b_names = [n for n in (row.get("mpesa_c2b") or []) if n]
		request_names = [n for n in (row.get("mpesa_requests") or []) if n]
		if not c2b_names and not request_names:
			continue
		if not installed():
			frappe.throw(_("M-Pesa is not set up on this site."))
		mode = row["mode_of_payment"]
		if mode not in _phone_modes(invoice.pos_profile):
			frappe.throw(_("{0} is not an M-Pesa mode of payment in this POS Profile.").format(mode))

		entered = flt(row.get("amount"))
		keep_balance = bool(row.get("mpesa_keep_balance"))

		# Prompts are for this bill and always used whole.
		prompt_codes = []
		prompt_total = 0.0
		for name in request_names:
			amount, code = _check_completed_request(name, invoice)
			prompt_total += amount
			prompt_codes.append(code)

		codes = []
		total = prompt_total
		still_needed = entered - prompt_total
		for name in c2b_names:
			if keep_balance:
				if still_needed <= TOLERANCE:
					frappe.throw(_("M-Pesa payment {0} is not needed for this bill. Remove it.").format(name))
				amount, code = _claim_c2b(name, invoice, mode, up_to=still_needed)
				still_needed -= amount
			else:
				amount, code = _claim_c2b(name, invoice, mode)
			total += amount
			codes.append(code)
		codes += prompt_codes

		if abs(entered - total) > 0.5:
			frappe.throw(
				_("The M-Pesa amount ({0}) does not match the payments chosen ({1}).").format(entered, total)
			)
		total = flt(total, 2)
		# make_invoice appends these rows as they are now: the claimed amount and the M-Pesa codes.
		row["amount"] = total
		row["reference_no"] = ", ".join(codes)[:140]
		claimed_rows.append({"mode_of_payment": mode, "amount": total, "reference_no": row["reference_no"]})
	return claimed_rows


def _claim_c2b(name, invoice, mode, up_to=None):
	"""Use what is left of a received payment, or only ``up_to`` of it.

	Returns the amount used and the M-Pesa code. The payment is marked used
	(submitted) once nothing is left on it."""
	# Lock the row: two tills settling with the same payment at once must not
	# both succeed, nor share out more than it brought.
	current = frappe.db.sql(
		f"select docstatus, businessshortcode, transamount from `tab{C2B}` where name=%s for update", name, as_dict=True
	)
	if not current:
		frappe.throw(_("M-Pesa payment {0} was not found.").format(name))
	if current[0].docstatus != 0:
		frappe.throw(_("M-Pesa payment {0} has already been used.").format(name))
	if str(current[0].businessshortcode or "") not in _shortcodes(invoice.company):
		frappe.throw(_("M-Pesa payment {0} was not paid to this business.").format(name))

	received = flt(current[0].transamount)
	left = flt(received - _used([name]).get(name, 0), 2)
	if left <= TOLERANCE:
		frappe.throw(_("M-Pesa payment {0} has already been used.").format(name))
	take = left if up_to is None else flt(min(left, flt(up_to)), 2)

	c2b = frappe.get_doc(C2B, name)
	if frappe.db.table_exists(ALLOCATION):
		use = frappe.get_doc(
			{
				"doctype": ALLOCATION,
				"mpesa_payment": name,
				"mpesa_code": c2b.transid,
				"received_amount": received,
				"pos_invoice": invoice.name,
				"pos_profile": invoice.pos_profile,
				"amount": take,
			}
		)
		# A log of what was taken: the bill is the draft being settled right now.
		use.flags.ignore_links = True
		use.insert(ignore_permissions=True)
	elif take < left:
		frappe.throw(_("Sharing an M-Pesa payment needs the site to be updated (bench migrate)."))

	if left - take > TOLERANCE:
		# Some left for another bill: stays unused.
		return take, c2b.transid or name

	c2b.customer = invoice.customer
	c2b.mode_of_payment = mode
	c2b.company = c2b.company or invoice.company
	# No Payment Entry: the POS Invoice records this payment.
	c2b.submit_payment = 0
	c2b.flags.ignore_permissions = True
	c2b.save(ignore_permissions=True)
	c2b.submit()
	if frappe.get_meta(C2B).has_field("pos_invoice"):
		c2b.db_set("pos_invoice", invoice.name, update_modified=False)
	return take, c2b.transid or name




def _check_completed_request(name, invoice):
	request = frappe.db.get_value(
		EXPRESS,
		name,
		["status", "amount", "transaction_id", "reference_doctype", "reference_name"],
		as_dict=True,
	)
	if not request or request.reference_doctype != "POS Invoice" or request.reference_name != invoice.name:
		frappe.throw(_("M-Pesa request {0} is not for this order.").format(name))
	if request.status != "Completed":
		frappe.throw(_("M-Pesa request {0} has not been paid.").format(name))
	return flt(request.amount), request.transaction_id or name


def release_for_invoice(invoice) -> list[dict]:
	"""Give back the received M-Pesa payments this bill used, e.g. when its
	payment is corrected: each share is removed and the payment shows in the
	list again with that amount left.

	A payment URY marked used has no Payment Entry (see _claim_c2b), so
	marking it unused again undoes nothing but URY's own claim. One with a
	Payment Entry was settled in the Desk and is left for a manager."""
	if not frappe.db.table_exists(ALLOCATION):
		return []
	uses = frappe.get_all(
		ALLOCATION, filters={"pos_invoice": invoice.name}, fields=["name", "mpesa_payment", "mpesa_code", "amount"]
	)
	meta = frappe.get_meta(C2B)
	entry_column = "payment_entry" if meta.has_field("payment_entry") else "null as payment_entry"
	released = []
	for use in uses:
		# Lock the payment while its share is given back.
		current = frappe.db.sql(
			f"select docstatus, {entry_column} from `tab{C2B}` where name=%s for update", use.mpesa_payment, as_dict=True
		)
		if current and current[0].payment_entry:
			frappe.throw(
				_("M-Pesa payment {0} was settled with Payment Entry {1}; a manager must sort it out in the Desk.").format(
					use.mpesa_code or use.mpesa_payment, current[0].payment_entry
				)
			)
		frappe.delete_doc(ALLOCATION, use.name, ignore_permissions=True, force=True)
		if current and current[0].docstatus == 1:
			updates = {"docstatus": 0}
			if meta.has_field("pos_invoice"):
				updates["pos_invoice"] = None
			frappe.db.set_value(C2B, use.mpesa_payment, updates, update_modified=False)
		released.append({"code": use.mpesa_code, "amount": flt(use.amount)})

	# Paid before shares were recorded: the whole payment was this bill's.
	if meta.has_field("pos_invoice"):
		for old in frappe.get_all(
			C2B, filters={"pos_invoice": invoice.name, "docstatus": 1}, fields=["name", "transid", "transamount"]
		):
			if frappe.db.exists(ALLOCATION, {"mpesa_payment": old.name}):
				continue
			entry = frappe.db.sql(
				f"select {entry_column} from `tab{C2B}` where name=%s for update", old.name, as_dict=True
			)
			if entry and entry[0].payment_entry:
				continue
			frappe.db.set_value(C2B, old.name, {"docstatus": 0, "pos_invoice": None}, update_modified=False)
			released.append({"code": old.transid, "amount": flt(old.transamount)})
	return released
