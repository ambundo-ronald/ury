"""Several bills on one table: guests sharing a table but paying apart.

Real orders on a restaurant with a POS session open, a free table and a
menu (like the shift handover test); it removes what it made.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from ury.ury import pos_session
from ury.ury.test_shift_handover import add_staff


class TestTableBills(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		previous = frappe.in_test
		frappe.in_test = True
		self.addCleanup(setattr, frappe, "in_test", previous)

		from ury.ury.station.test_order_attribution import find_restaurant

		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with today's session open, a free table and a menu")
		self.table = self.restaurant.table
		menu = frappe.db.get_value("URY Menu", {"branch": self.restaurant.branch, "enabled": 1}, "name")
		self.items = frappe.get_all(
			"URY Menu Item", {"parent": menu, "disabled": 0, "rate": [">", 0]}, ["item", "item_name", "rate"],
			limit=2, order_by="idx",
		)
		self.waiter = add_staff("waiter", "URY Captain", self.restaurant)
		self.cashier = pos_session.open_session(self.restaurant.profile).user
		self.made = []
		frappe.db.commit()
		self.addCleanup(self.cleanup)

	def as_user(self, user, fn, *args, **kwargs):
		frappe.set_user(user)
		try:
			result = fn(*args, **kwargs)
			frappe.db.commit()
			return result
		except Exception:
			frappe.db.rollback()
			raise
		finally:
			frappe.set_user("Administrator")

	def order(self, item, invoice=None, new_bill=None, also=None, waiter=None):
		from ury.ury.doctype.ury_order.ury_order import sync_order

		waiter = waiter or self.waiter
		result = self.as_user(
			waiter, sync_order,
			items=[{"item": i.item, "item_name": i.item_name, "rate": i.rate, "qty": 1} for i in [item] + (also or [])],
			cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=2, last_invoice=invoice,
			waiter=waiter, pos_profile=self.restaurant.profile, table=self.table, invoice=invoice,
			order_type="Dine In", new_bill=new_bill,
			last_modified_time=invoice and str(frappe.db.get_value("POS Invoice", invoice, "modified")),
		)
		if result.get("name") and result["name"] not in self.made:
			self.made.append(result["name"])
		return result

	def occupied(self):
		return frappe.db.get_value("URY Table", self.table, "occupied")

	def test_two_groups_on_one_table_pay_apart(self):
		from ury.ury.api.ury_print import qz_print_update
		from ury.ury.doctype.ury_order.ury_order import (
			get_order_invoice,
			get_table_bills,
			get_table_order_context,
			make_invoice,
		)
		from ury.ury_pos.api import _add_staff_names

		first, second = self.items
		# Older unpaid bills on this table would keep it occupied.
		stale = frappe.get_all("POS Invoice", {"restaurant_table": self.table, "docstatus": 0}, pluck="name")
		if stale:
			self.skipTest(f"Table {self.table} already has unpaid bills: {stale}")
		bill1 = self.order(first)["name"]

		# Without asking for a new bill, the occupied table is refused as before.
		self.assertEqual(self.order(second).get("status"), "Failure")

		bill2 = self.order(second, new_bill=1)["name"]
		self.assertNotEqual(bill1, bill2)
		# Numbered in order (older unpaid bills on the table count too).
		no1, no2 = (frappe.db.get_value("POS Invoice", n, "custom_table_bill_no") for n in (bill1, bill2))
		self.assertEqual(no2, no1 + 1)
		self.assertEqual([i.item_code for i in frappe.get_doc("POS Invoice", bill1).items], [first.item])
		self.assertEqual([i.item_code for i in frappe.get_doc("POS Invoice", bill2).items], [second.item])

		bills = [b for b in self.as_user(self.waiter, get_table_bills, self.table) if b["name"] in (bill1, bill2)]
		self.assertEqual([(b["name"], b["bill_no"]) for b in bills], [(bill1, no1), (bill2, no2)])
		self.assertTrue(all(b["can_open"] for b in bills))

		# Each bill opens by its number, on both screens; a new one opens empty.
		self.assertEqual(self.as_user(self.waiter, get_order_invoice, self.table, bill2).name, bill2)
		context = self.as_user(self.waiter, get_table_order_context, self.table, invoice=bill2)
		self.assertEqual(context["order"]["name"], bill2)
		self.assertIsNone(self.as_user(self.waiter, get_table_order_context, self.table, new_bill=1)["order"])

		# Updating one bill leaves the other alone.
		self.order(second, invoice=bill2, also=[first])
		self.assertEqual(len(frappe.get_doc("POS Invoice", bill1).items), 1)

		# Orders list: "T · Bill 1", "T · Bill 2".
		rows = _add_staff_names([{"name": n, "restaurant_table": self.table} for n in (bill1, bill2)])
		self.assertEqual([r.get("table_bill_no") for r in rows], [no1, no2])

		# Printing bills doesn't free the table: the guests are still there.
		self.assertEqual(self.as_user(self.waiter, qz_print_update, bill1)["status"], "Success")
		self.assertEqual(self.as_user(self.waiter, qz_print_update, bill2)["status"], "Success")
		self.assertEqual(self.occupied(), 1)

		# Each group pays its own bill; the table is free once both are paid.
		for i, name in enumerate((bill1, bill2)):
			doc = frappe.get_doc("POS Invoice", name)
			self.as_user(
				self.cashier, make_invoice, customer=doc.customer,
				payments=[{"mode_of_payment": "Cash", "amount": doc.rounded_total}], cashier=None,
				pos_profile=self.restaurant.profile, owner=None, invoice=name, table=self.table,
			)
			self.assertEqual(frappe.db.get_value("POS Invoice", name, "docstatus"), 1)
			self.assertAlmostEqual(flt(frappe.db.get_value("POS Invoice", name, "paid_amount")), flt(doc.rounded_total))
			self.assertEqual(self.occupied(), 1 if i == 0 else 0)

	def test_only_the_tables_waiter_adds_a_bill_and_unpaid_tables_stay_taken(self):
		from ury.ury.api.ury_print import qz_print_update
		from ury.ury.doctype.ury_order.ury_order import get_table_bills
		from ury.ury_pos.api import getPosInvoice, searchPosInvoice

		first, second = self.items
		stale = frappe.get_all("POS Invoice", {"restaurant_table": self.table, "docstatus": 0}, pluck="name")
		if stale:
			self.skipTest(f"Table {self.table} already has unpaid bills: {stale}")
		other = add_staff("waiter2", "URY Captain", self.restaurant)
		bill1 = self.order(first)["name"]
		# Printed but unpaid: the guests are still there.
		self.as_user(self.waiter, qz_print_update, bill1)

		# Another waiter can't take the table, with or without a new bill.
		with self.assertRaises(Exception):
			self.order(second, waiter=other)
		with self.assertRaises(frappe.PermissionError):
			self.order(second, waiter=other, new_bill=1)
		self.assertFalse(self.as_user(other, get_table_bills, self.table)[0]["can_add_bill"])
		self.assertTrue(self.as_user(self.waiter, get_table_bills, self.table)[0]["can_add_bill"])
		self.assertEqual(
			frappe.get_all("POS Invoice", {"restaurant_table": self.table, "docstatus": 0}, pluck="name"), [bill1]
		)

		# The waiter who took it can.
		bill2 = self.order(second, new_bill=1)["name"]
		self.assertNotEqual(bill1, bill2)

		# Each waiter lists and finds only their own orders.
		def listed(user):
			names = set()
			for status in ("Draft", "Unbilled"):
				names |= {o["name"] for o in self.as_user(user, getPosInvoice, status, 100, 0)["data"]}
			names |= {o["name"] for o in self.as_user(user, searchPosInvoice, self.table, "Unbilled")["data"]}
			names |= {o["name"] for o in self.as_user(user, searchPosInvoice, self.table, "Draft")["data"]}
			return names

		self.assertTrue({bill1, bill2} <= listed(self.waiter))
		self.assertFalse({bill1, bill2} & listed(other))
		self.assertTrue({bill1, bill2} <= listed(self.cashier))

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in reversed(self.made):
			if not frappe.db.exists("POS Invoice", name):
				continue
			kots = frappe.get_all("URY KOT", {"invoice": name}, pluck="name")
			if kots:
				frappe.db.delete("URY Print Job", {"reference_name": ["in", kots]})
				frappe.db.delete("URY KOT Items", {"parent": ["in", kots]})
				frappe.db.delete("URY KOT", {"name": ["in", kots]})
			if frappe.db.get_value("POS Invoice", name, "docstatus") == 1:
				doc = frappe.get_doc("POS Invoice", name)
				doc.flags.ignore_permissions = True
				doc.flags.ignore_links = True
				doc.cancel()
			frappe.delete_doc("POS Invoice", name, force=True, ignore_permissions=True)
		frappe.db.set_value("URY Table", self.table, "occupied", 0, update_modified=False)
		frappe.db.commit()
