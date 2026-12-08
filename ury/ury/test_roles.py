"""Tests for ury.ury.roles and the endpoints that rely on it."""

from types import SimpleNamespace

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury import roles

DOMAIN = "roles-test.invalid"


def make_user(name, *role_names):
	email = f"{name}@{DOMAIN}"
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	return frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": name,
			"send_welcome_email": 0,
			"roles": [{"role": r} for r in role_names],
		}
	).insert(ignore_permissions=True).name


def profile(billing=(), transfer=(), restricted=()):
	rows = lambda names: [SimpleNamespace(role=n) for n in names]  # noqa: E731
	return frappe._dict(
		role_allowed_for_billing=rows(billing),
		transfer_role_permissions=rows(transfer),
		role_restricted_for_table_order=rows(restricted),
	)


class RolesTestCase(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		previous = frappe.in_test
		frappe.in_test = True  # run user jobs inline instead of queueing them
		self.addCleanup(setattr, frappe, "in_test", previous)
		self.addCleanup(self.cleanup)

	def cleanup(self):
		frappe.set_user("Administrator")
		for email in frappe.get_all("User", filters={"email": ["like", f"%@{DOMAIN}"]}, pluck="name"):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()


class TestLevels(RolesTestCase):
	def test_levels_nest(self):
		self.assertEqual(roles.level(["URY Captain"]), roles.WAITER)
		self.assertEqual(roles.level(["URY Captain", "URY Cashier"]), roles.CASHIER)
		self.assertEqual(roles.level(["URY Manager"]), roles.MANAGER)
		self.assertEqual(roles.level(["URY Admin"]), roles.ADMIN)
		self.assertEqual(roles.level(["System Manager"]), roles.ADMIN)
		self.assertEqual(roles.level(["Sales User"]), 0)

	def test_cashier_and_above_bill_whatever_the_profile_says(self):
		empty = profile()
		self.assertFalse(roles.can_bill(["URY Captain"], empty))
		self.assertTrue(roles.can_bill(["URY Cashier"], empty))
		self.assertTrue(roles.can_bill(["URY Manager"], empty))
		self.assertTrue(roles.can_bill(["URY Admin"], empty))

	def test_profile_tables_only_grant_extra(self):
		self.assertTrue(roles.can_bill(["URY Captain"], profile(billing=["URY Captain"])))
		self.assertTrue(roles.can_manage_tables(["URY Captain"], profile(transfer=["URY Captain"])))
		# A manager is not demoted by being left out of the profile's lists.
		self.assertTrue(roles.can_manage_tables(["URY Manager"], profile(transfer=["URY Admin"])))

	def test_table_order_restriction_still_restricts(self):
		self.assertTrue(roles.is_restricted_from_table_orders(["URY Cashier"], profile(restricted=["URY Cashier"])))

	def test_capabilities_for_each_level(self):
		waiter = roles.pos_capabilities(profile(), make_user("waiter", "URY Captain"))
		cashier = roles.pos_capabilities(profile(), make_user("cashier", "URY Cashier"))
		manager = roles.pos_capabilities(profile(), make_user("manager", "URY Manager"))

		self.assertEqual(waiter["role_label"], "Waiter")
		self.assertFalse(waiter["canSettlePayment"])
		self.assertFalse(waiter["canOpenPOS"])
		self.assertTrue(cashier["canSettlePayment"])
		self.assertTrue(cashier["canOpenPOS"])
		self.assertTrue(cashier["cancelNeedsApproval"])
		self.assertTrue(manager["canTransferCaptain"])
		self.assertFalse(manager["cancelNeedsApproval"])
		self.assertTrue(manager["isManager"])


class TestWaiterScreens(RolesTestCase):
	"""Waiters see POS, Tables and Orders: no dashboard, no payment."""

	def test_dashboard_is_for_cashiers_and_above(self):
		waiter = roles.pos_capabilities(profile(), make_user("waiter", "URY Captain"))
		cashier = roles.pos_capabilities(profile(), make_user("cashier", "URY Cashier"))
		manager = roles.pos_capabilities(profile(), make_user("manager", "URY Manager"))
		self.assertFalse(waiter["canViewDashboard"])
		self.assertTrue(cashier["canViewDashboard"])
		self.assertTrue(manager["canViewDashboard"])

	def test_dashboard_data_refuses_a_waiter(self):
		from ury.ury.api import ury_dashboard, ury_service_line

		frappe.set_user(make_user("waiter", "URY Captain"))
		for call in (
			ury_dashboard.get_dashboard_stats,
			ury_dashboard.get_needs_attention,
			ury_dashboard.get_shift_metrics,
			ury_dashboard.get_baseline,
			ury_dashboard.get_floor_load,
			ury_service_line.get_service_line,
			ury_service_line.get_running_low,
		):
			with self.subTest(call=call.__name__), self.assertRaises(frappe.PermissionError):
				call()

	def test_dashboard_data_answers_a_cashier(self):
		from ury.ury.api import ury_dashboard

		frappe.set_user(make_user("cashier", "URY Cashier"))
		self.assertIsNotNone(ury_dashboard.get_dashboard_stats())

	def test_a_waiter_cannot_take_payment(self):
		from ury.ury.doctype.ury_order.ury_order import make_invoice

		frappe.set_user(make_user("waiter", "URY Captain"))
		with self.assertRaises(frappe.PermissionError):
			make_invoice(customer="Anyone", payments="[]", cashier=None, pos_profile=None, owner=None, invoice="ANY")

	def test_a_billing_role_on_the_profile_may_take_payment(self):
		waiter = make_user("waiter", "URY Captain")
		self.assertFalse(roles.can_settle_payment(profile(), waiter))
		self.assertTrue(roles.can_settle_payment(profile(billing=["URY Captain"]), waiter))
		self.assertTrue(roles.can_settle_payment(profile(), make_user("cashier", "URY Cashier")))


class TestMergingIsNotForWaiters(RolesTestCase):
	"""Merging and unmerging tables and merging bills: cashiers and above, never waiters."""

	def test_capability(self):
		for name, role, allowed in (
			("waiter.m", "URY Captain", False),
			("cashier.m", "URY Cashier", True),
			("manager.m", "URY Manager", True),
		):
			self.assertEqual(roles.pos_capabilities(user=make_user(name, role))["canMergeTables"], allowed, role)

	def test_a_waiter_is_refused_on_the_server(self):
		from unittest.mock import MagicMock, patch

		from ury.ury.doctype.ury_order.ury_order import merge_tables_batch, unmerge_tables
		from ury.ury_pos.api import merge_bills

		frappe.set_user(make_user("waiter.n", "URY Captain"))
		self.assertRaises(frappe.PermissionError, merge_tables_batch, "No Table", ["Other"])
		self.assertRaises(frappe.PermissionError, unmerge_tables, "No Table")
		with patch("ury.ury_pos.api.frappe.get_doc", return_value=MagicMock(pos_profile=None)):
			self.assertRaises(frappe.PermissionError, merge_bills, "A", "B")

	def test_cashiers_and_profile_roles_may(self):
		frappe.set_user(make_user("cashier.n", "URY Cashier"))
		roles.require_table_management(None)
		frappe.set_user(make_user("waiter.o", "URY Captain"))
		roles.require_table_management(profile(transfer=["URY Captain"]))
		self.assertRaises(frappe.PermissionError, roles.require_table_management, profile())


class TestCashierScreens(RolesTestCase):
	"""Cashiers see Dashboard, Tables and Orders: they settle bills, not take or print them."""

	def test_capabilities(self):
		for name, role, takes in (
			("waiter.c", "URY Captain", True),
			("cashier.c", "URY Cashier", False),
			("manager.c", "URY Manager", True),
		):
			caps = roles.pos_capabilities(user=make_user(name, role))
			self.assertEqual(caps["canTakeOrders"], takes, role)
			self.assertEqual(caps["canPrintBills"], takes, role)

	def test_a_cashier_cannot_take_an_order(self):
		from ury.ury.doctype.ury_order.ury_order import sync_order

		frappe.set_user(make_user("cashier.d", "URY Cashier"))
		with self.assertRaises(frappe.PermissionError):
			sync_order(
				items=[], cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=1,
				last_invoice=None, waiter=None, pos_profile="Any",
			)

	def test_a_cashier_cannot_print_an_unpaid_bill_but_a_receipt_prints(self):
		from unittest.mock import patch

		frappe.set_user(make_user("cashier.e", "URY Cashier"))
		with patch.object(frappe.db, "get_value", return_value=0):
			self.assertRaises(frappe.PermissionError, roles.require_bill_printing, "POS Invoice", "X")
		with patch.object(frappe.db, "get_value", return_value=1):
			roles.require_bill_printing("POS Invoice", "X")

		frappe.set_user(make_user("waiter.e", "URY Captain"))
		with patch.object(frappe.db, "get_value", return_value=0):
			roles.require_bill_printing("POS Invoice", "X")


class TestChangeComesOutOfCash(FrappeTestCase):
	def setUp(self):
		for name, kind in (("URY Test Cash", "Cash"), ("URY Test Phone", "Phone")):
			if not frappe.db.exists("Mode of Payment", name):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name, "type": kind}).insert(
					ignore_permissions=True
				)

	def tearDown(self):
		frappe.db.rollback()

	def keep(self, bill, *rows):
		from ury.ury.doctype.ury_order.ury_order import keep_change_out_of_cash

		payments = [{"mode_of_payment": mode, "amount": amount} for mode, amount in rows]
		return [(d["mode_of_payment"], d["amount"]) for d in keep_change_out_of_cash(payments, bill)]

	def test_change_is_taken_off_the_cash(self):
		self.assertEqual(self.keep(850, ("URY Test Cash", 1000)), [("URY Test Cash", 850)])

	def test_split_payment_change_comes_from_cash_only(self):
		self.assertEqual(
			self.keep(1200, ("URY Test Phone", 700), ("URY Test Cash", 1000)),
			[("URY Test Phone", 700), ("URY Test Cash", 500)],
		)

	def test_exact_payment_is_unchanged(self):
		self.assertEqual(self.keep(850, ("URY Test Cash", 850)), [("URY Test Cash", 850)])

	def test_overpaid_m_pesa_without_cash_is_left_to_erpnext(self):
		self.assertEqual(self.keep(850, ("URY Test Phone", 1000)), [("URY Test Phone", 1000)])


class TestWhoMayGiveRoles(RolesTestCase):
	def test_assignable_roles(self):
		self.assertEqual(roles.assignable_roles(make_user("waiter", "URY Captain")), [])
		self.assertEqual(roles.assignable_roles(make_user("cashier", "URY Cashier")), [])
		self.assertNotIn("URY Admin", roles.assignable_roles(make_user("manager", "URY Manager")))
		self.assertIn("URY Admin", roles.assignable_roles(make_user("admin", "URY Admin")))
		for user in ("Administrator",):
			self.assertNotIn("System Manager", roles.assignable_roles(user))

	def test_waiter_cannot_create_a_system_manager_through_setup(self):
		from ury.ury.api.minimal.business_setup import create_setup_user

		frappe.set_user(make_user("waiter", "URY Captain"))
		with self.assertRaises(frappe.PermissionError):
			create_setup_user(f"evil@{DOMAIN}", "Evil", "Evil-123456!x", "System Manager")
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("User", f"evil@{DOMAIN}"))

	def test_manager_cannot_give_admin_roles_through_setup(self):
		from ury.ury.api.minimal.business_setup import create_setup_user

		frappe.set_user(make_user("manager", "URY Manager"))
		for role in ("System Manager", "URY Admin"):
			with self.assertRaises(frappe.PermissionError, msg=role):
				create_setup_user(f"x-{role[:3].lower()}@{DOMAIN}", "X", None, role)
		self.assertEqual(create_setup_user(f"newcash@{DOMAIN}", "C", None, "URY Cashier")["status"], "created")

	def test_only_an_admin_runs_the_restaurant_setup(self):
		from ury.ury.api.minimal.business_setup import submit_configure_data, update_business_setup

		frappe.set_user(make_user("manager", "URY Manager"))
		with self.assertRaises(frappe.PermissionError):
			submit_configure_data({})
		frappe.set_user(make_user("cashier", "URY Cashier"))
		with self.assertRaises(frappe.PermissionError):
			update_business_setup()


class TestStaffEndpoint(RolesTestCase):
	def test_manager_creates_a_cashier_with_the_role_kept(self):
		from ury.ury.api.staff import save_staff_user

		frappe.set_user(make_user("manager", "URY Manager"))
		result = save_staff_user(f"newcashier@{DOMAIN}", "New", "URY Cashier")
		frappe.set_user("Administrator")
		self.assertIn("URY Cashier", frappe.get_roles(result["name"]))

	def test_changing_a_role_replaces_only_the_ury_role(self):
		from ury.ury.api.staff import save_staff_user

		user = make_user("mixed", "URY Captain", "Sales User")
		frappe.set_user(make_user("manager", "URY Manager"))
		save_staff_user(None, "Mixed", "URY Cashier", name=user)
		frappe.set_user("Administrator")
		user_roles = frappe.get_roles(user)
		self.assertIn("URY Cashier", user_roles)
		self.assertNotIn("URY Captain", user_roles)
		self.assertIn("Sales User", user_roles)

	def test_manager_cannot_give_system_manager_or_touch_an_admin(self):
		from ury.ury.api.staff import save_staff_user

		admin = make_user("admin", "URY Admin")
		frappe.set_user(make_user("manager", "URY Manager"))
		with self.assertRaises(frappe.PermissionError):
			save_staff_user(f"boss@{DOMAIN}", "Boss", "System Manager")
		with self.assertRaises(frappe.PermissionError):
			save_staff_user(None, "Demoted", "URY Captain", name=admin)

	def test_cashier_cannot_manage_staff(self):
		from ury.ury.api.staff import save_staff_user

		frappe.set_user(make_user("cashier", "URY Cashier"))
		with self.assertRaises(frappe.PermissionError):
			save_staff_user(f"friend@{DOMAIN}", "Friend", "URY Captain")


class TestDeskAccess(RolesTestCase):
	def test_waiter_and_cashier_have_no_desk_but_managers_do(self):
		self.assertEqual(frappe.db.get_value("Role", "URY Captain", "desk_access"), 0)
		self.assertEqual(frappe.db.get_value("Role", "URY Cashier", "desk_access"), 0)
		self.assertEqual(frappe.db.get_value("Role", "URY Manager", "desk_access"), 1)
		self.assertEqual(frappe.db.get_value("Role", "URY Admin", "desk_access"), 1)

		self.assertEqual(frappe.db.get_value("User", make_user("cashier", "URY Cashier"), "user_type"), "Website User")
		self.assertEqual(frappe.db.get_value("User", make_user("manager", "URY Manager"), "user_type"), "System User")
		# Another Desk role keeps Desk access.
		self.assertEqual(
			frappe.db.get_value("User", make_user("accountant", "URY Cashier", "Accounts User"), "user_type"),
			"System User",
		)


class TestSupervisor(RolesTestCase):
	"""URY Supervisor: a manager inside the POS only, signing in with a PIN."""

	def test_manager_powers_at_the_pos(self):
		supervisor = make_user("supervisor", "URY Supervisor")
		self.assertTrue(roles.is_manager(user=supervisor))
		caps = roles.pos_capabilities(user=supervisor)
		self.assertEqual(caps["role_label"], "Supervisor")
		for key in ("isManager", "canSettlePayment", "canViewDashboard", "canClosePOS", "canTransferCaptain"):
			self.assertTrue(caps[key], key)
		self.assertFalse(caps["cancelNeedsApproval"])
		self.assertFalse(caps["removeNeedsApproval"])

	def test_nothing_of_the_back_office(self):
		from ury.ury.api.staff import save_staff_user
		from ury.ury.report_api.utils import require_manager as require_report_access

		supervisor = make_user("supervisor", "URY Supervisor")
		self.assertFalse(roles.is_back_office_manager(user=supervisor))
		self.assertEqual(roles.assignable_roles(user=supervisor), [])
		frappe.set_user(supervisor)
		self.assertRaises(frappe.PermissionError, require_report_access)
		self.assertRaises(frappe.PermissionError, roles.require_manager)
		self.assertRaises(frappe.PermissionError, save_staff_user, f"friend@{DOMAIN}", "Friend", "URY Captain")

	def test_no_desk(self):
		self.assertEqual(frappe.db.get_value("Role", "URY Supervisor", "desk_access"), 0)
		self.assertEqual(
			frappe.db.get_value("User", make_user("supervisor", "URY Supervisor"), "user_type"), "Website User"
		)

	def test_managers_give_the_role(self):
		self.assertIn("URY Supervisor", roles.assignable_roles(user=make_user("manager", "URY Manager")))

	def test_signs_in_with_a_pin_unlike_a_manager(self):
		from ury.ury.station import eligibility

		problem = eligibility.problem_for(make_user("supervisor", "URY Supervisor"))
		self.assertNotIn("cannot sign in", problem or "")
		self.assertNotIn("role", (problem or "").lower())
		self.assertIn("cannot sign in with a PIN", eligibility.problem_for(make_user("manager", "URY Manager")))

	def test_document_permissions_are_the_pos_ones_only(self):
		supervisor = make_user("supervisor", "URY Supervisor")
		for doctype, ptype in (
			("POS Invoice", "create"),
			("POS Invoice", "submit"),
			("POS Invoice", "print"),
			("POS Opening Entry", "create"),
			("POS Closing Entry", "submit"),
			("URY KOT", "create"),
		):
			self.assertTrue(frappe.has_permission(doctype, ptype, user=supervisor), f"{doctype} {ptype}")
		for doctype, ptype in (
			("Purchase Invoice", "read"),
			("Journal Entry", "read"),
			("User", "create"),
			("Role", "write"),
			("URY Waiter PIN", "read"),
			("URY Restaurant", "create"),
		):
			self.assertFalse(frappe.has_permission(doctype, ptype, user=supervisor), f"{doctype} {ptype}")

	def test_a_manager_sets_the_supervisors_approval_pin(self):
		supervisor = make_user("supervisor", "URY Supervisor")
		frappe.set_user(make_user("manager", "URY Manager"))
		doc = frappe.get_doc({"doctype": "URY Manager PIN", "user": supervisor, "new_pin": "735194", "enabled": 1})
		doc.insert(ignore_permissions=True)
		self.assertTrue(doc.pin_hash)
		frappe.db.rollback()


class TestSplitMergeBillsCashiersAndManagers(RolesTestCase):
	"""Splitting and merging bills: cashiers and managers (and admins), not supervisors or waiters."""

	def test_capability(self):
		for name, role, allowed in (
			("waiter.sm", "URY Captain", False),
			("supervisor.sm", "URY Supervisor", False),
			("cashier.sm", "URY Cashier", True),
			("manager.sm", "URY Manager", True),
			("admin.sm", "URY Admin", True),
		):
			self.assertEqual(
				roles.pos_capabilities(user=make_user(name, role))["canSplitMergeBills"], allowed, role
			)

	def test_a_supervisor_is_refused_on_the_server(self):
		from unittest.mock import MagicMock, patch

		from ury.ury.doctype.ury_order.ury_order import split_bill
		from ury.ury_pos.api import merge_bills

		for name, role in (("supervisor.sn", "URY Supervisor"), ("waiter.sn", "URY Captain")):
			frappe.set_user(make_user(name, role))
			with patch("ury.ury_pos.api.frappe.get_doc", return_value=MagicMock(pos_profile=None)):
				self.assertRaises(frappe.PermissionError, merge_bills, "A", "B")
			with patch("ury.ury.doctype.ury_order.ury_order.frappe.get_doc", return_value=MagicMock(pos_profile=None)):
				self.assertRaises(frappe.PermissionError, split_bill, "A", [{"name": "x", "qty": 1}])
		frappe.set_user(make_user("cashier.sn", "URY Cashier"))
		roles.require_bill_split_merge()


class TestSupervisorsSplitMergeSetting(RolesTestCase):
	"""POS Profile "Supervisors Can Split and Merge Bills": off by default."""

	def test_the_setting_lets_supervisors_in(self):
		supervisor = make_user("supervisor.set", "URY Supervisor")
		off = frappe._dict({roles.SUPERVISORS_SPLIT_MERGE: 0})
		on = frappe._dict({roles.SUPERVISORS_SPLIT_MERGE: 1})
		self.assertFalse(roles.can_split_merge_bills(supervisor, off))
		self.assertTrue(roles.can_split_merge_bills(supervisor, on))
		self.assertTrue(roles.pos_capabilities(on, user=supervisor)["canSplitMergeBills"])
		self.assertFalse(roles.pos_capabilities(off, user=supervisor)["canSplitMergeBills"])
		# Waiters never, whatever the setting.
		self.assertFalse(roles.can_split_merge_bills(make_user("waiter.set", "URY Captain"), on))
		frappe.set_user(supervisor)
		roles.require_bill_split_merge(on)
		self.assertRaises(frappe.PermissionError, roles.require_bill_split_merge, off)
