"""The restaurant's day starting at 3 AM: dates, the dashboard's hours, and the till past midnight."""

from datetime import datetime
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury import business_day


class TestStartHour(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def settings(self, extended, hours):
		branch = frappe.db.get_value("Branch", {}, "name")
		if not branch:
			self.skipTest("no Branch on this site")
		if frappe.db.exists("URY Report Settings", branch):
			doc = frappe.get_doc("URY Report Settings", branch)
		else:
			doc = frappe.get_doc({"doctype": "URY Report Settings", "branch": branch})
		doc.extended_hours, doc.hours = extended, hours
		doc.daily_report_enabled = 0
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		return branch

	def test_from_the_settings(self):
		self.assertEqual(business_day.start_hour(self.settings(1, 3)), 3)
		self.assertEqual(business_day.start_hour(self.settings(0, 0)), 0)
		# 20 would make the day 8 PM to 8 PM: treated as a mistake, midnight it is.
		self.assertEqual(business_day.start_hour(self.settings(1, 20)), 0)
		self.assertEqual(business_day.start_hour(None), 0)


@patch.object(business_day, "start_hour", return_value=3)
class TestThreeAM(FrappeTestCase):
	def test_dates_and_hours(self, _hour):
		self.assertEqual(str(business_day.date_of(datetime(2026, 12, 5, 1, 30), "B")), "2026-12-04")
		self.assertEqual(str(business_day.date_of(datetime(2026, 12, 5, 3, 0), "B")), "2026-12-05")
		start, end = business_day.bounds("B", "2026-12-04")
		self.assertEqual((start, end), (datetime(2026, 12, 4, 3), datetime(2026, 12, 5, 3)))
		with patch.object(business_day, "now_datetime", return_value=datetime(2026, 12, 5, 2, 0)):
			self.assertEqual(business_day.bounds("B")[0], datetime(2026, 12, 4, 3))

	def test_evening_till_works_until_three(self, _hour):
		opened = datetime(2026, 12, 4, 18, 0)
		with patch.object(business_day, "branch_of_profile", return_value="B"):
			with patch.object(business_day, "now_datetime", return_value=datetime(2026, 12, 5, 2, 59)):
				self.assertTrue(business_day.session_is_current(opened, "P"))
			with patch.object(business_day, "now_datetime", return_value=datetime(2026, 12, 5, 3, 1)):
				self.assertFalse(business_day.session_is_current(opened, "P"))

	def test_pin_sign_in_finds_the_evening_till_after_midnight(self, _hour):
		from ury.ury.station import eligibility

		with patch.object(business_day, "branch_of_profile", return_value="B"), patch.object(
			business_day, "now_datetime", return_value=datetime(2026, 12, 5, 1, 0)
		), patch.object(frappe.db, "get_value", return_value="POS-OPE-TEST") as get_value:
			self.assertEqual(eligibility.open_pos_session("P"), "POS-OPE-TEST")
		filters = get_value.call_args[0][1]
		# Sessions opened since 3 AM on the 4th count, so the 6 PM one does.
		self.assertEqual(filters["period_start_date"], [">=", datetime(2026, 12, 4, 3)])

	def test_pos_invoice_uses_the_business_day(self, _hour):
		from ury.ury.overrides.pos_invoice import URYPOSInvoice

		doc = frappe.get_doc({"doctype": "POS Invoice", "pos_profile": "P"})
		self.assertIsInstance(doc, URYPOSInvoice)
		session = [frappe._dict(name="POS-OPE-TEST", period_start_date=datetime(2026, 12, 4, 18, 0))]
		with patch("frappe.get_all", return_value=session), patch.object(
			business_day, "branch_of_profile", return_value="B"
		):
			with patch.object(business_day, "now_datetime", return_value=datetime(2026, 12, 5, 1, 0)):
				doc.validate_pos_opening_entry()  # 1 AM: still the evening's day
			with patch.object(business_day, "now_datetime", return_value=datetime(2026, 12, 5, 9, 0)):
				with self.assertRaises(frappe.ValidationError):
					doc.validate_pos_opening_entry()
