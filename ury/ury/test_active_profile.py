"""Supervisors and managers switching POS Profile (ury.ury.active_profile)."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury import active_profile

P = "ury.ury.active_profile"


def profiles(*rows):
	return [frappe._dict(name=n, branch=b) for n, b in rows]


class TestSwitchableProfiles(FrappeTestCase):
	def setUp(self):
		if not frappe.get_meta("POS Profile").has_field(active_profile.SETTING):
			self.skipTest("switch setting not installed (run migrate)")

	def options(self, manager=True, member_of=("A", "B"), enabled=None):
		enabled = profiles(("A", "Branch A"), ("B", "Branch B")) if enabled is None else enabled

		def get_all(doctype, *args, **kwargs):
			return list(member_of) if doctype == "POS Profile User" else enabled

		with patch(f"{P}.roles.is_manager", return_value=manager), patch(f"{P}.frappe.get_all", side_effect=get_all):
			return [p.name for p in active_profile.switchable_profiles("someone@example.com")]

	def test_supervisor_or_manager_on_two_profiles(self):
		self.assertEqual(self.options(), ["A", "B"])

	def test_waiter_or_cashier_never(self):
		self.assertEqual(self.options(manager=False), [])

	def test_on_one_profile_no_switcher(self):
		self.assertEqual(self.options(member_of=("A",)), [])

	def test_only_profiles_that_allow_it_count(self):
		# B has the setting off (or is disabled): only A is left, so no switcher.
		self.assertEqual(self.options(enabled=profiles(("A", "Branch A"))), [])

	def test_one_profile_per_branch(self):
		self.assertEqual(self.options(enabled=profiles(("A", "Branch A"), ("A2", "Branch A"))), [])


class TestSwitch(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.cache.delete_value, active_profile._key())

	def test_switch_then_the_pos_works_in_that_branch(self):
		from ury.ury_pos import api

		allowed = profiles(("A", "Branch A"), ("B", "Branch B"))
		with patch(f"{P}.switchable_profiles", return_value=allowed):
			self.assertIsNone(active_profile.active())
			active_profile.switch("B")
			self.assertEqual(active_profile.active().name, "B")
			self.assertEqual(api.getBranch(), "Branch B")
			rows = api._rows_for_active_branch(
				[frappe._dict(branch="Branch A", room="R1"), frappe._dict(branch="Branch B", room="R2")]
			)
			self.assertEqual([r.room for r in rows], ["R2"])

	def test_cannot_switch_to_a_profile_not_allowed(self):
		with patch(f"{P}.switchable_profiles", return_value=profiles(("A", "Branch A"), ("B", "Branch B"))):
			with self.assertRaises(frappe.PermissionError):
				active_profile.switch("C")
		self.assertIsNone(frappe.cache.get_value(active_profile._key()))

	def test_losing_the_right_falls_back(self):
		with patch(f"{P}.switchable_profiles", return_value=profiles(("A", "Branch A"), ("B", "Branch B"))):
			active_profile.switch("B")
		# Taken off profile B, or the setting unticked: back to the usual branch.
		with patch(f"{P}.switchable_profiles", return_value=[]):
			self.assertIsNone(active_profile.active())
		self.assertIsNone(frappe.cache.get_value(active_profile._key()))
