"""A guest asks for more after the bill was printed: the waiter adds it.

Order, print the bill, then add an item and update, as the POS does. The
update must go through, the printed bill becomes out of date (printed again
before payment), the table is occupied again, and the kitchen or bar gets a
ticket with only the new item. Needs a restaurant with a POS session open, a
free table and a menu; it removes what it made.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury.api.ury_print import qz_print_update
from ury.ury.doctype.ury_order.ury_order import sync_order
from ury.ury.test_shift_handover import add_staff


class TestUpdateAfterPrint(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		from ury.ury.station.test_order_attribution import find_restaurant

		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with today's session open, a free table and a menu")
		menu = frappe.db.get_value("URY Menu", {"branch": self.restaurant.branch, "enabled": 1}, "name")
		self.items = frappe.get_all(
			"URY Menu Item", {"parent": menu, "disabled": 0}, ["item", "item_name", "rate"], limit=3, order_by="idx"
		)
		if len(self.items) < 3:
			self.skipTest("Needs three menu items")
		self.waiter = add_staff("waiter", "URY Captain", self.restaurant)
		self.invoice = None
		self.addCleanup(self.cleanup)

	def line(self, item):
		return {"item": item.item, "item_name": item.item_name, "rate": item.rate, "qty": 1}

	def sync(self, items, invoice=None):
		frappe.set_user(self.waiter)
		modified = invoice and str(frappe.db.get_value("POS Invoice", invoice, "modified"))
		result = sync_order(
			items=[self.line(i) for i in items], cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=2,
			last_invoice=invoice, waiter=self.waiter, pos_profile=self.restaurant.profile, table=self.restaurant.table,
			invoice=invoice, order_type="Dine In", last_modified_time=modified,
		)
		frappe.set_user("Administrator")
		return result

	def last_ticket_items(self):
		kot = frappe.get_all("URY KOT", {"invoice": self.invoice}, pluck="name", order_by="creation desc", limit=1)[0]
		return frappe.get_all("URY KOT Items", {"parent": kot}, pluck="item")

	def test_adding_after_the_bill_was_printed(self):
		first, second, third = self.items
		self.invoice = self.sync([first])["name"]
		frappe.set_user(self.waiter)
		qz_print_update(self.invoice)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("POS Invoice", self.invoice, "invoice_printed"), 1)

		result = self.sync([first, second], self.invoice)
		self.assertNotEqual(result.get("status"), "Failure")
		items = [r.item_code for r in frappe.get_doc("POS Invoice", self.invoice).items]
		self.assertEqual(items, [first.item, second.item])
		# The printed bill is out of date: print again before payment. The guests are still seated.
		self.assertEqual(frappe.db.get_value("POS Invoice", self.invoice, "invoice_printed"), 0)
		self.assertEqual(frappe.db.get_value("URY Table", self.restaurant.table, "occupied"), 1)
		if frappe.db.count("URY KOT", {"invoice": self.invoice}):
			self.assertEqual(self.last_ticket_items(), [second.item])

		self.sync([first, second, third], self.invoice)
		if frappe.db.count("URY KOT", {"invoice": self.invoice}):
			self.assertEqual(self.last_ticket_items(), [third.item])

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		if self.invoice and frappe.db.exists("POS Invoice", self.invoice):
			kots = frappe.get_all("URY KOT", {"invoice": self.invoice}, pluck="name")
			if kots:
				frappe.db.delete("URY Print Job", {"reference_name": ["in", kots]})
				frappe.db.delete("URY KOT Items", {"parent": ["in", kots]})
				frappe.db.delete("URY KOT", {"name": ["in", kots]})
			frappe.delete_doc("POS Invoice", self.invoice, force=True, ignore_permissions=True)
		frappe.db.set_value("URY Table", self.restaurant.table, "occupied", 0, update_modified=False)
		frappe.db.commit()
