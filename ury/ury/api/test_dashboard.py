"""The /ury admin dashboard (ury.ury.api.dashboard): real figures, managers only."""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from ury.ury.api import dashboard
from ury.ury.api.ury_dashboard import get_dashboard_stats
from ury.ury.test_roles import make_user


class TestAdminDashboard(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_summary_matches_the_pos_dashboard(self):
		branch = frappe.db.get_value("Branch", {}, "name")
		frappe.cache().delete_value(f"ury_dashboard_stats:{branch}")
		summary = dashboard.get_dashboard_summary(branch)
		stats = get_dashboard_stats(branch)
		self.assertEqual(flt(summary["today_sales"]), flt(stats["todays_sales"]))
		self.assertEqual(summary["today_orders"], stats["orders_today"])
		self.assertEqual(summary["occupied_tables"], stats["active_tables"])
		self.assertEqual(summary["total_tables"], stats["total_tables"])

	def test_only_the_admin_pages_records_and_only_for_managers(self):
		self.assertRaises(frappe.PermissionError, dashboard.get_module_records, "Salary Slip")
		users = dashboard.get_module_records("User")
		self.assertTrue(users)
		self.assertNotIn("api_key", users[0])

		frappe.set_user(make_user("waiter.dash", "URY Captain"))
		for call in (
			lambda: dashboard.get_dashboard_summary(),
			lambda: dashboard.get_recent_transactions(),
			lambda: dashboard.get_module_records("URY Table"),
		):
			self.assertRaises(frappe.PermissionError, call)
