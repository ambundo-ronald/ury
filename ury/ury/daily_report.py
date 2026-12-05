"""The end-of-day report: emailed once the day is over, with a PDF of the day.

Set up per branch in URY Report Settings (Daily Email Report tab): turn it
on and list who gets it. An hourly job sends each branch's report once the
day is over (at 12 AM, or at the next run if the server missed it).

The day is the restaurant's day (ury.ury.business_day): 3 AM to 3 AM when
the day starts at 3, otherwise midnight to midnight. The report shows:
sales per waiter, the day's totals, money received per mode of payment,
purchases (supplier invoices and goods received), orders still unpaid per
waiter, and what each cashier session collected per mode of payment.
"""

import os
import re

import frappe
from frappe import _
from frappe.utils import add_days, flt, fmt_money, format_datetime, get_datetime, getdate, now_datetime
from frappe.utils.pdf import get_pdf

ENABLED = "daily_report_enabled"
RECIPIENTS = "daily_report_recipients"
LAST_SENT = "daily_report_last_sent"


# Sending


def send_due_reports():
	"""Hourly: send the day that just ended for each branch that hasn't had it."""
	if not frappe.get_meta("URY Report Settings").has_field(ENABLED):
		return
	for settings in frappe.get_all(
		"URY Report Settings", filters={ENABLED: 1}, fields=["name", "branch", LAST_SENT]
	):
		yesterday = _last_finished_day(settings.branch)
		if settings.get(LAST_SENT) and getdate(settings.get(LAST_SENT)) >= yesterday:
			continue
		try:
			send(settings.name, yesterday)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Daily report for {settings.name} not sent", message=frappe.get_traceback())


def _last_finished_day(branch):
	"""The business day that ended most recently (yesterday's, once today's has started)."""
	from ury.ury import business_day

	return add_days(business_day.date_of(now_datetime(), branch), -1)


def recipients(text):
	"""Email addresses from the settings field: one per line, or separated by commas."""
	emails = [e.strip() for e in re.split(r"[\s,;]+", text or "") if e.strip()]
	return [e for e in emails if frappe.utils.validate_email_address(e)]


def send(settings_name, day, to=None):
	"""Email `day`'s report for the branch of `settings_name`. Returns the recipients."""
	settings = frappe.get_doc("URY Report Settings", settings_name)
	to = to or recipients(settings.get(RECIPIENTS))
	if not to:
		frappe.throw(_("Add at least one email address to send the daily report to."))

	data = build(settings.branch, day)
	pdf = get_pdf(render(data), {"page-size": "A4"})
	frappe.sendmail(
		recipients=to,
		subject=_("{0}: day report for {1}").format(data.branch, data.day_label),
		message=render(data, summary=True),
		attachments=[{"fname": f"Day report {data.branch} {data.day}.pdf", "fcontent": pdf}],
		reference_doctype="URY Report Settings",
		reference_name=settings.name,
	)
	if getdate(day) >= getdate(settings.get(LAST_SENT) or "1900-01-01"):
		settings.db_set(LAST_SENT, getdate(day), update_modified=False)
	return to


def _require_report_access():
	from ury.ury import roles

	roles.require_manager(_("Only a manager can send or download the day report."))


@frappe.whitelist(methods=["POST"])
def send_now(settings, day=None, to=None):
	"""Send a day's report now (yesterday by default), from URY Report Settings."""
	_require_report_access()
	day = getdate(day) if day else _last_finished_day(frappe.db.get_value("URY Report Settings", settings, "branch"))
	return send(settings, day, recipients(to) if to else None)


@frappe.whitelist()
def download(settings, day=None):
	"""The report PDF for a day (yesterday by default)."""
	_require_report_access()
	day = getdate(day) if day else _last_finished_day(frappe.db.get_value("URY Report Settings", settings, "branch"))
	data = build(frappe.db.get_value("URY Report Settings", settings, "branch"), day)
	frappe.local.response.filename = f"Day report {data.branch} {data.day}.pdf"
	frappe.local.response.filecontent = get_pdf(render(data), {"page-size": "A4"})
	frappe.local.response.type = "pdf"


# Figures


def build(branch, day):
	from ury.ury import business_day

	day = getdate(day)
	start, end = business_day.bounds(branch, day)
	company = frappe.db.get_value("POS Profile", {"branch": branch, "disabled": 0}, "company") or frappe.db.get_value(
		"POS Profile", {"branch": branch}, "company"
	)
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None

	invoices = frappe.db.sql(
		"""
		SELECT name, waiter, owner, grand_total, net_total, total_taxes_and_charges, discount_amount,
			change_amount, no_of_pax, is_return
		FROM `tabPOS Invoice`
		WHERE docstatus = 1 AND branch = %(branch)s
			AND TIMESTAMP(posting_date, posting_time) >= %(start)s
			AND TIMESTAMP(posting_date, posting_time) < %(end)s
		""",
		{"branch": branch, "start": start, "end": end},
		as_dict=True,
	)
	sales = [i for i in invoices if not i.is_return]
	returns = [i for i in invoices if i.is_return]
	totals = frappe._dict(
		orders=len(sales),
		gross=sum(flt(i.grand_total) for i in sales),
		returns=sum(flt(i.grand_total) for i in returns),
		net=sum(flt(i.net_total) for i in invoices),
		taxes=sum(flt(i.total_taxes_and_charges) for i in invoices),
		discounts=sum(flt(i.discount_amount) for i in invoices),
		covers=sum(flt(i.no_of_pax) for i in sales),
	)
	totals.total = totals.gross + totals.returns
	totals.average = totals.gross / totals.orders if totals.orders else 0

	from ury.ury.api.ury_dashboard import waiter_sales

	sessions = _sessions(branch, start, end)

	return frappe._dict(
		branch=branch,
		company=company,
		currency=currency,
		day=str(day),
		day_label=f"{day:%A}, {day.day} {day:%B %Y}",
		hours_label=(
			f"{start:%H:%M} to {end:%H:%M} next day" if start.hour else "midnight to midnight"
		),
		generated=format_datetime(now_datetime(), "d MMM yyyy, HH:mm"),
		totals=totals,
		waiters=waiter_sales(branch, start, end),
		payments=_payments([i.name for i in invoices]),
		change_given=sum(flt(i.change_amount) for i in invoices),
		purchase_invoices=_purchases("Purchase Invoice", company, branch, day),
		purchase_receipts=_purchases("Purchase Receipt", company, branch, day),
		open_orders=_open_orders(branch, end),
		complimentary=complimentary_for_day(branch, start, end),
		sessions=[s for s in sessions if s.bills],
		empty_sessions=len([s for s in sessions if not s.bills]),
	)


def _payments(invoices):
	if not invoices:
		return []
	return frappe.db.sql(
		"""
		SELECT p.mode_of_payment AS mode, SUM(p.amount) AS amount, COUNT(DISTINCT p.parent) AS bills
		FROM `tabSales Invoice Payment` p
		WHERE p.parenttype = 'POS Invoice' AND p.parent IN %(names)s AND p.amount != 0
		GROUP BY p.mode_of_payment
		ORDER BY SUM(p.amount) DESC
		""",
		{"names": tuple(invoices)},
		as_dict=True,
	)


def _purchases(doctype, company, branch, day):
	if not company:
		return []
	branch_clause = ""
	if frappe.get_meta(doctype).has_field("branch"):
		# Bills for this branch, or not tied to any branch.
		branch_clause = "AND IFNULL(branch, '') IN ('', %(branch)s)"
	return frappe.db.sql(
		f"""
		SELECT name, supplier, supplier_name, grand_total,
			{"outstanding_amount" if doctype == "Purchase Invoice" else "0 AS outstanding_amount"}, is_return
		FROM `tab{doctype}`
		WHERE docstatus = 1 AND company = %(company)s AND posting_date = %(day)s {branch_clause}
		ORDER BY grand_total DESC
		""",
		{"company": company, "branch": branch, "day": day},
		as_dict=True,
	)


def _open_orders(branch, end):
	"""Every bill not yet paid at the end of the day (some may be from earlier days), per waiter."""
	rows = frappe.get_all(
		"POS Invoice",
		filters={"docstatus": 0, "branch": branch, "creation": ["<", end]},
		fields=[
			"name", "waiter", "restaurant_table", "order_type", "rounded_total", "grand_total",
			"invoice_printed", "creation",
		],
		order_by="waiter asc, creation asc",
		limit_page_length=0,
	)
	waiters = {}
	for row in rows:
		group = waiters.setdefault(
			row.waiter or "",
			frappe._dict(waiter=row.waiter, waiter_name=_name(row.waiter), orders=[], total=0),
		)
		row.total = flt(row.rounded_total) or flt(row.grand_total)
		row.created = format_datetime(row.creation, "d MMM, HH:mm")
		group.orders.append(row)
		group.total += row.total
	return sorted(waiters.values(), key=lambda g: g.total, reverse=True)


def _sessions(branch, start, end):
	"""Each cashier session open during the day, and what it collected per mode of payment
	(the paid bills it would close, as POS closing counts them: its cashier's, on its till)."""
	profiles = frappe.get_all("POS Profile", filters={"branch": branch}, pluck="name")
	if not profiles:
		return []
	openings = frappe.db.sql(
		"""
		SELECT name, user, pos_profile, period_start_date, period_end_date, status
		FROM `tabPOS Opening Entry`
		WHERE docstatus = 1 AND pos_profile IN %(profiles)s AND period_start_date < %(end)s
			AND (period_end_date IS NULL OR period_end_date >= %(start)s)
			AND status != 'Cancelled'
		ORDER BY period_start_date
		""",
		{"profiles": tuple(profiles), "start": start, "end": end},
		as_dict=True,
	)
	sessions = []
	for opening in openings:
		closing = frappe.db.get_value(
			"POS Closing Entry", {"pos_opening_entry": opening.name, "docstatus": 1}, ["name", "period_end_date"],
			as_dict=True,
		)
		until = (closing and closing.period_end_date) or opening.period_end_date or end
		window = (max(start, get_datetime(opening.period_start_date)), min(end, get_datetime(until)))
		invoices = frappe.db.sql(
			"""
			SELECT name FROM `tabPOS Invoice`
			WHERE docstatus = 1 AND owner = %(user)s AND pos_profile = %(profile)s
				AND TIMESTAMP(posting_date, posting_time) >= %(start)s
				AND TIMESTAMP(posting_date, posting_time) < %(end)s
			""",
			{"user": opening.user, "profile": opening.pos_profile, "start": window[0], "end": window[1]},
			pluck=True,
		)
		payments = _payments(invoices)
		counted = {}
		if closing:
			for row in frappe.get_all(
				"POS Closing Entry Detail",
				filters={"parent": closing.name, "parenttype": "POS Closing Entry"},
				fields=["mode_of_payment", "closing_amount", "difference"],
			):
				counted[row.mode_of_payment] = row
		for p in payments:
			row = counted.get(p.mode)
			p.counted = flt(row.closing_amount) if row else None
			p.difference = flt(row.difference) if row else None
		sessions.append(
			frappe._dict(
				name=opening.name,
				cashier=opening.user,
				cashier_name=_name(opening.user),
				pos_profile=opening.pos_profile,
				opened=format_datetime(opening.period_start_date, "d MMM, HH:mm"),
				closed=format_datetime(until, "d MMM, HH:mm") if closing or opening.period_end_date else None,
				status=_("Closed") if closing else _("Open"),
				bills=len(invoices),
				payments=payments,
				total=sum(flt(p.amount) for p in payments),
			)
		)
	return sessions


def complimentary_for_day(branch, start, end):
	from ury.ury import complimentary

	return complimentary.for_day(branch, start, end)


def _name(user):
	if not user:
		return _("No waiter")
	return frappe.get_cached_value("User", user, "full_name") or user


# Page


def render(data, summary=False):
	with open(os.path.join(os.path.dirname(__file__), "daily_report.html"), encoding="utf-8") as f:
		template = f.read()

	def money(value):
		return fmt_money(flt(value), currency=data.currency)

	return frappe.render_template(template, {"d": data, "money": money, "summary": summary, "_": _})
