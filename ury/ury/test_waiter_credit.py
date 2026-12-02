"""Shared tables and per-item waiter credit (ury.ury.waiter_credit).

TestCreditRows needs only the doctype and rolls back. TestSharedTable runs a
real order, payment and report on a restaurant with a POS session open, a
free table and a menu (like the shift handover test); it removes what it made.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from ury.ury import pos_session, waiter_credit
from ury.ury.test_shift_handover import add_staff


class TestCreditRows(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def credits(self, invoice):
		return [(r.waiter, r.item_code, flt(r.qty), flt(r.amount)) for r in invoice.get(waiter_credit.TABLE)]

	def test_each_waiter_is_credited_with_what_they_added(self):
		invoice = frappe.new_doc("POS Invoice")
		lines = lambda *rows: [{"item_code": c, "item_name": c, "qty": q, "rate": r} for c, q, r in rows]  # noqa: E731

		waiter_credit.update_credits(invoice, {}, lines(("Chicken", 1, 900)), user="a@x")
		waiter_credit.update_credits(invoice, {"Chicken": 1}, lines(("Chicken", 1, 900), ("Soda", 2, 200)), user="b@x")
		self.assertEqual(self.credits(invoice), [("a@x", "Chicken", 1, 900), ("b@x", "Soda", 2, 400)])

		# B asks for one more chicken: B is credited with that one.
		waiter_credit.update_credits(
			invoice, {"Chicken": 1, "Soda": 2}, lines(("Chicken", 2, 900), ("Soda", 2, 200)), user="b@x"
		)
		self.assertEqual(
			self.credits(invoice),
			[("a@x", "Chicken", 1, 900), ("b@x", "Soda", 2, 400), ("b@x", "Chicken", 1, 900)],
		)

		# A manager takes a chicken off: it comes off the latest credit.
		waiter_credit.update_credits(
			invoice, {"Chicken": 2, "Soda": 2}, lines(("Chicken", 1, 900), ("Soda", 2, 200)), user="m@x"
		)
		self.assertEqual(self.credits(invoice), [("a@x", "Chicken", 1, 900), ("b@x", "Soda", 2, 400)])

	def test_an_older_order_is_its_waiters_before_new_credits(self):
		invoice = frappe.new_doc("POS Invoice")
		invoice.waiter = "a@x"
		waiter_credit.update_credits(
			invoice,
			{"Chicken": 1},
			[{"item_code": "Chicken", "item_name": "Chicken", "qty": 1, "rate": 900},
			 {"item_code": "Soda", "item_name": "Soda", "qty": 1, "rate": 400}],
			user="b@x",
		)
		self.assertEqual(self.credits(invoice), [("a@x", "Chicken", 1, 900), ("b@x", "Soda", 1, 400)])


class TestSharedTable(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		previous = frappe.in_test
		frappe.in_test = True
		self.addCleanup(setattr, frappe, "in_test", previous)

		from ury.ury.station.test_order_attribution import find_restaurant

		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with today's session open, a free table and a menu")
		menu = frappe.db.get_value("URY Menu", {"branch": self.restaurant.branch, "enabled": 1}, "name")
		self.items = frappe.get_all(
			"URY Menu Item", {"parent": menu, "disabled": 0, "rate": [">", 0]}, ["item", "item_name", "rate"],
			limit=2, order_by="idx",
		)
		if len(self.items) < 2:
			self.skipTest("Needs two priced menu items")
		self.waiter_a = add_staff("waiter.a", "URY Captain", self.restaurant)
		self.waiter_b = add_staff("waiter.b", "URY Captain", self.restaurant)
		self.cashier = pos_session.open_session(self.restaurant.profile).user
		self.setting = frappe.db.get_value("POS Profile", self.restaurant.profile, waiter_credit.SETTING)
		self.invoice = None
		frappe.db.commit()
		self.addCleanup(self.cleanup)

	def share(self, on):
		frappe.db.set_value("POS Profile", self.restaurant.profile, waiter_credit.SETTING, 1 if on else 0)
		frappe.clear_document_cache("POS Profile", self.restaurant.profile)

	def sync(self, user, items, invoice=None):
		from ury.ury.doctype.ury_order.ury_order import sync_order

		frappe.set_user(user)
		try:
			return sync_order(
				items=[{"item": i.item, "item_name": i.item_name, "rate": i.rate, "qty": q} for i, q in items],
				cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=2, last_invoice=invoice,
				waiter=user, pos_profile=self.restaurant.profile, table=self.restaurant.table, invoice=invoice,
				order_type="Dine In",
				last_modified_time=invoice and str(frappe.db.get_value("POS Invoice", invoice, "modified")),
			)
		finally:
			frappe.set_user("Administrator")

	def test_off_by_default_another_waiter_is_refused(self):
		self.share(False)
		first, second = self.items
		self.invoice = self.sync(self.waiter_a, [(first, 1)])["name"]
		with self.assertRaises(frappe.PermissionError):
			self.sync(self.waiter_b, [(first, 1), (second, 1)], self.invoice)

	def test_another_waiter_adds_and_each_is_credited(self):
		from ury.ury.doctype.ury_order.ury_order import get_table_order_context
		from ury.ury.report_api.employees import get_employee_sales

		self.share(True)
		first, second = self.items
		self.invoice = self.sync(self.waiter_a, [(first, 1)])["name"]

		frappe.set_user(self.waiter_b)
		permissions = get_table_order_context(self.restaurant.table)["permissions"]
		frappe.set_user("Administrator")
		self.assertTrue(permissions["view"] and permissions["modify"] and permissions["add_only"])
		self.assertFalse(permissions["reduce_items"] or permissions["remove_items"] or permissions["print_bill"])

		self.sync(self.waiter_b, [(first, 1), (second, 1)], self.invoice)
		invoice = frappe.get_doc("POS Invoice", self.invoice)
		self.assertEqual(invoice.waiter, self.waiter_a)  # still A's order
		credits = [(r.waiter, r.item_code, flt(r.qty)) for r in invoice.get(waiter_credit.TABLE)]
		self.assertEqual(credits, [(self.waiter_a, first.item, 1), (self.waiter_b, second.item, 1)])
		kot = frappe.get_all("URY KOT", {"invoice": self.invoice}, pluck="name", order_by="creation desc", limit=1)
		if kot:
			self.assertEqual(frappe.get_all("URY KOT Items", {"parent": kot[0]}, pluck="item"), [second.item])

		# B may only add.
		with self.assertRaises(frappe.PermissionError):
			self.sync(self.waiter_b, [(second, 1)], self.invoice)

		# Paid: the report gives each waiter their own items' share of the bill.
		self.pay()
		frappe.set_user("Administrator")
		rows = {
			r.employee_id: r
			for r in get_employee_sales(nowdate(), nowdate(), self.restaurant.branch)["employees"]
		}
		total = flt(frappe.db.get_value("POS Invoice", self.invoice, "grand_total"))
		a_share = total * flt(first.rate) / (flt(first.rate) + flt(second.rate))
		self.assertAlmostEqual(flt(rows[self.waiter_a].sales_amount), round(a_share, 2), delta=0.02)
		self.assertAlmostEqual(flt(rows[self.waiter_b].sales_amount), round(total - a_share, 2), delta=0.02)

		# The dashboard's "Waiter Sales Today" splits it the same way.
		from ury.ury.api.ury_dashboard import get_waiter_sales

		frappe.cache().delete_value(f"ury_dashboard_waiter_sales:{self.restaurant.branch}")
		today = {r["waiter"]: r for r in get_waiter_sales(self.restaurant.branch)}
		self.assertAlmostEqual(today[self.waiter_a]["sales"], round(a_share, 2), delta=0.02)
		self.assertAlmostEqual(today[self.waiter_b]["sales"], round(total - a_share, 2), delta=0.02)
		self.assertEqual(today[self.waiter_a]["waiter_name"], "waiter.a")

	def pay(self):
		from ury.ury.api.ury_print import qz_print_update
		from ury.ury.doctype.ury_order.ury_order import make_invoice

		frappe.set_user(self.waiter_a)
		qz_print_update(self.invoice)
		frappe.set_user(self.cashier)
		doc = frappe.get_doc("POS Invoice", self.invoice)
		make_invoice(
			customer=doc.customer, payments=[{"mode_of_payment": "Cash", "amount": doc.rounded_total or doc.grand_total}],
			cashier=None, pos_profile=self.restaurant.profile, owner=None, invoice=self.invoice,
			table=self.restaurant.table,  # the POS sends the table of a dine-in order
		)
		frappe.set_user("Administrator")

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		if self.invoice and frappe.db.exists("POS Invoice", self.invoice):
			kots = frappe.get_all("URY KOT", {"invoice": self.invoice}, pluck="name")
			if kots:
				frappe.db.delete("URY Print Job", {"reference_name": ["in", kots]})
				frappe.db.delete("URY KOT Items", {"parent": ["in", kots]})
				frappe.db.delete("URY KOT", {"name": ["in", kots]})
			doc = frappe.get_doc("POS Invoice", self.invoice)
			if doc.docstatus == 1:
				doc.flags.ignore_permissions = True
				doc.cancel()
			frappe.delete_doc("POS Invoice", self.invoice, force=True, ignore_permissions=True)
		frappe.db.set_value("POS Profile", self.restaurant.profile, waiter_credit.SETTING, self.setting or 0)
		# Leave the profile's and branch's user lists as they were: other tests
		# read the last row.
		for doctype, name in (("POS Profile", self.restaurant.profile), ("Branch", self.restaurant.branch)):
			frappe.db.delete(
				"POS Profile User" if doctype == "POS Profile" else "URY User",
				{"parent": name, "user": ["in", [self.waiter_a, self.waiter_b]]},
			)
		frappe.db.set_value("URY Table", self.restaurant.table, "occupied", 0, update_modified=False)
		frappe.db.commit()
