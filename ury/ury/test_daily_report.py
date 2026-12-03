"""The emailed day report: figures, the PDF, and sending once per day."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, getdate, now_datetime

from ury.ury import daily_report


class TestRecipients(FrappeTestCase):
	def test_one_per_line_or_commas(self):
		self.assertEqual(
			daily_report.recipients("a@example.com\nb@example.com, c@example.com;  "),
			["a@example.com", "b@example.com", "c@example.com"],
		)
		self.assertEqual(daily_report.recipients("not-an-email"), [])


class TestDayReport(FrappeTestCase):
	"""On the test site's real data; everything it changes is rolled back."""

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.get_meta("URY Report Settings").has_field(daily_report.ENABLED):
			self.skipTest("daily report fields not installed (run migrate)")
		row = frappe.db.sql(
			"""SELECT branch, posting_date, COUNT(*) n FROM `tabPOS Invoice`
			WHERE docstatus = 1 AND IFNULL(is_return, 0) = 0 AND branch IS NOT NULL
			GROUP BY branch, posting_date ORDER BY posting_date DESC LIMIT 1""",
			as_dict=True,
		)
		if not row:
			self.skipTest("no paid POS Invoice on this site")
		self.branch, self.day = row[0].branch, row[0].posting_date
		if frappe.db.exists("URY Report Settings", self.branch):
			self.settings = frappe.get_doc("URY Report Settings", self.branch)
		else:
			self.settings = frappe.get_doc({"doctype": "URY Report Settings", "branch": self.branch})
		self.settings.daily_report_enabled = 1
		self.settings.daily_report_recipients = "owner@example.com\nmanager@example.com"
		self.settings.daily_report_last_sent = None
		self.settings.flags.ignore_mandatory = True
		self.settings.save(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()

	def test_figures_add_up(self):
		data = daily_report.build(self.branch, self.day)
		paid = frappe.get_all(
			"POS Invoice",
			filters={"docstatus": 1, "branch": self.branch, "posting_date": self.day},
			fields=["name", "grand_total", "is_return"],
		)
		self.assertAlmostEqual(data.totals.total, sum(flt(p.grand_total) for p in paid), 2)
		self.assertEqual(data.totals.orders, len([p for p in paid if not p.is_return]))

		received = frappe.db.sql(
			"""SELECT SUM(amount) FROM `tabSales Invoice Payment`
			WHERE parenttype = 'POS Invoice' AND parent IN %(names)s""",
			{"names": tuple(p.name for p in paid)},
		)[0][0]
		self.assertAlmostEqual(sum(flt(p.amount) for p in data.payments), flt(received), 2)

		# Every unpaid bill made before the day ended, under its waiter.
		unpaid = frappe.db.count(
			"POS Invoice",
			{"docstatus": 0, "branch": self.branch, "creation": ["<", add_days(f"{self.day} 00:00:00", 1)]},
		)
		self.assertEqual(sum(len(g.orders) for g in data.open_orders), unpaid)

		for session in data.sessions:
			self.assertAlmostEqual(session.total, sum(flt(p.amount) for p in session.payments), 2)

	def test_pdf_has_every_section(self):
		data = daily_report.build(self.branch, self.day)
		html = daily_report.render(data)
		for heading in (
			"Day total", "Money received, by mode of payment", "Sales per waiter", "Cashier sessions",
			"Orders not yet paid, per waiter", "Purchases",
		):
			self.assertIn(heading, html)
		self.assertNotIn("Sales per waiter", daily_report.render(data, summary=True))
		self.assertTrue(daily_report.get_pdf(html).startswith(b"%PDF"))

	def test_hourly_job_sends_yesterday_once(self):
		yesterday = add_days(getdate(now_datetime()), -1)
		self.settings.db_set(daily_report.LAST_SENT, add_days(yesterday, -1))
		with patch("frappe.sendmail") as sendmail, patch.object(daily_report, "get_pdf", return_value=b"%PDF-1.4"), patch(
			"frappe.db.commit"
		):
			daily_report.send_due_reports()
			daily_report.send_due_reports()
		mine = [c for c in sendmail.call_args_list if c.kwargs["reference_name"] == self.settings.name]
		self.assertEqual(len(mine), 1)
		self.assertEqual(mine[0].kwargs["recipients"], ["owner@example.com", "manager@example.com"])
		self.assertEqual(mine[0].kwargs["attachments"][0]["fcontent"], b"%PDF-1.4")
		self.assertIn(str(yesterday), mine[0].kwargs["attachments"][0]["fname"])
		self.assertEqual(getdate(frappe.db.get_value("URY Report Settings", self.settings.name, daily_report.LAST_SENT)), yesterday)

	def test_turning_it_on_starts_tonight_and_checks_emails(self):
		self.settings.daily_report_last_sent = None
		self.settings.save(ignore_permissions=True)
		self.assertEqual(getdate(self.settings.daily_report_last_sent), add_days(getdate(now_datetime()), -1))
		self.settings.daily_report_recipients = "owner@example.com, nope"
		self.assertRaises(frappe.ValidationError, self.settings.save, ignore_permissions=True)
