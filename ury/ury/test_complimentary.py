"""Complimentary bills: closed without a sale, their cost charged to an expense account."""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from ury.ury import complimentary, pos_session
from ury.ury.test_shift_handover import add_staff


def expense_account(company):
	return frappe.db.get_value(
		"Account", {"company": company, "root_type": "Expense", "is_group": 0, "account_type": ["in", ["", None]]}, "name"
	) or frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 0}, "name")


class TestCostAtRecipe(FrappeTestCase):
	"""A dish made from a stock ingredient: the ingredient leaves stock at its cost."""

	def setUp(self):
		frappe.set_user("Administrator")
		self.profile = frappe.db.get_value("POS Profile", {"disabled": 0}, ["name", "company", "warehouse"], as_dict=True)
		if not self.profile or not self.profile.warehouse:
			self.skipTest("needs a POS Profile with a warehouse")
		self.account = expense_account(self.profile.company)
		self.flour = self.item("TEST-COMP-FLOUR", stock=1)
		self.cake = self.item("TEST-COMP-CAKE", stock=0)
		bom = frappe.get_doc(
			{
				"doctype": "BOM", "item": self.cake, "company": self.profile.company, "quantity": 1,
				"is_default": 1, "is_active": 1, "rm_cost_as_per": "Valuation Rate",
				"items": [{"item_code": self.flour, "qty": 0.5, "rate": 100}],
			}
		)
		bom.insert(ignore_permissions=True)
		bom.submit()
		receipt = frappe.get_doc(
			{
				"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "purpose": "Material Receipt",
				"company": self.profile.company,
				"items": [{"item_code": self.flour, "qty": 10, "basic_rate": 100, "t_warehouse": self.profile.warehouse,
					"uom": "Test Comp Kg", "stock_uom": "Test Comp Kg", "conversion_factor": 1}],
			}
		)
		receipt.insert(ignore_permissions=True)
		receipt.submit()

	def tearDown(self):
		frappe.db.rollback()

	def item(self, code, stock):
		uom = "Test Comp Kg" if stock else "Nos"
		if stock and not frappe.db.exists("UOM", uom):
			frappe.get_doc({"doctype": "UOM", "uom_name": uom, "must_be_whole_number": 0}).insert(ignore_permissions=True)
		if not frappe.db.exists("Item", code):
			frappe.get_doc(
				{"doctype": "Item", "item_code": code, "item_name": code, "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				 "stock_uom": uom, "is_stock_item": stock, "valuation_rate": 100 if stock else 0}
			).insert(ignore_permissions=True)
		return code

	def test_ingredients_leave_stock_at_cost_into_the_account(self):
		bill = frappe.new_doc("POS Invoice")
		bill.update({"pos_profile": self.profile.name, "company": self.profile.company, "order_type": "Dine In"})
		bill.name = "TEST-COMP-BILL"
		bill.append("items", {"item_code": self.cake, "item_name": "Cake", "qty": 2, "stock_qty": 2, "conversion_factor": 1})
		used, uncosted = complimentary.items_used(bill)
		self.assertEqual(used, {self.flour: 1.0})
		self.assertEqual(uncosted, [])

		entry, _uncosted, problem = complimentary._issue_stock(bill, self.account)
		self.assertIsNone(problem)
		self.assertEqual(entry.docstatus, 1)
		self.assertAlmostEqual(flt(entry.total_outgoing_value), 100, 2)  # 1 kg of flour at 100, not the menu price
		self.assertEqual({r.expense_account for r in entry.items}, {self.account})
		debit = frappe.db.sql(
			"SELECT SUM(debit) FROM `tabGL Entry` WHERE voucher_no = %s AND account = %s AND is_cancelled = 0",
			(entry.name, self.account),
		)[0][0]
		self.assertAlmostEqual(flt(debit), 100, 2)


class TestComplimentaryBill(FrappeTestCase):
	"""On a real order: who may, the reason and approval, the bill closed without a sale, the table freed."""

	def setUp(self):
		frappe.set_user("Administrator")
		previous = frappe.in_test
		frappe.in_test = True
		self.addCleanup(setattr, frappe, "in_test", previous)
		from ury.ury.station.test_order_attribution import find_restaurant

		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with today's session open, a free table and a menu")
		if not frappe.get_meta("POS Profile").has_field(complimentary.ACCOUNT):
			self.skipTest("complimentary fields not installed (run migrate)")
		self.table = self.restaurant.table
		if frappe.get_all("POS Invoice", {"restaurant_table": self.table, "docstatus": 0}):
			self.skipTest(f"Table {self.table} has unpaid bills")
		menu = frappe.db.get_value("URY Menu", {"branch": self.restaurant.branch, "enabled": 1}, "name")
		self.item = frappe.get_all(
			"URY Menu Item", {"parent": menu, "disabled": 0, "rate": [">", 0]}, ["item", "item_name", "rate"], limit=1
		)[0]
		self.waiter = add_staff("waiter", "URY Captain", self.restaurant)
		self.manager = add_staff("manager", "URY Manager", self.restaurant)
		self.cashier = pos_session.open_session(self.restaurant.profile).user
		company = frappe.db.get_value("POS Profile", self.restaurant.profile, "company")
		self.previous_account = frappe.db.get_value("POS Profile", self.restaurant.profile, complimentary.ACCOUNT)
		frappe.db.set_value("POS Profile", self.restaurant.profile, complimentary.ACCOUNT, expense_account(company))
		frappe.db.commit()
		self.made = []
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

	def test_closed_without_a_sale_and_the_table_freed(self):
		from ury.ury.doctype.ury_order.ury_order import sync_order

		bill = self.as_user(
			self.waiter, sync_order,
			items=[{"item": self.item.item, "item_name": self.item.item_name, "rate": self.item.rate, "qty": 2}],
			cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=2, last_invoice=None, waiter=self.waiter,
			pos_profile=self.restaurant.profile, table=self.table, invoice=None, order_type="Dine In",
		)["name"]
		self.made.append(bill)
		self.assertEqual(frappe.db.get_value("URY Table", self.table, "occupied"), 1)

		# A waiter may not; a cashier needs a reason, then a manager's PIN.
		with self.assertRaises(frappe.PermissionError):
			self.as_user(self.waiter, complimentary.make_complimentary, bill, "owner's guests")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.cashier, complimentary.make_complimentary, bill, "")
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.cashier, complimentary.make_complimentary, bill, "owner's guests")
		self.assertEqual(frappe.db.get_value("POS Invoice", bill, "docstatus"), 0)

		result = self.as_user(self.manager, complimentary.make_complimentary, bill, "owner's guests")
		state = frappe.db.get_value(
			"POS Invoice", bill, ["docstatus", "status", complimentary.FLAG, "cancel_reason", "paid_amount"], as_dict=True
		)
		self.assertEqual((state.docstatus, state.status, state.get(complimentary.FLAG)), (2, "Cancelled", 1))
		self.assertIn("owner's guests", state.cancel_reason)
		self.assertFalse(flt(state.paid_amount))
		self.assertEqual(frappe.db.get_value("URY Table", self.table, "occupied"), 0)
		# This menu's dishes have no stock or recipe here: nothing to issue, and the POS is told.
		if result["stock_entry"] is None:
			self.assertEqual(result["uncosted"], [self.item.item_name])
		self.assertTrue(
			frappe.db.exists("URY Order Approval Log", {"invoice": bill, "action": "Complimentary", "approved_by": self.manager})
		)
		# The kitchen keeps its tickets: no cancelled ticket for food that was served.
		self.assertFalse(frappe.db.exists("URY KOT", {"invoice": bill, "docstatus": 2}))

		# It shows in the day report, not in its sales.
		from frappe.utils import add_to_date, now_datetime

		rows = complimentary.for_day(self.restaurant.branch, add_to_date(now_datetime(), hours=-1), add_to_date(now_datetime(), hours=1))
		self.assertIn(bill, [r.name for r in rows])

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.db.set_value("POS Profile", self.restaurant.profile, complimentary.ACCOUNT, self.previous_account)
		for name in self.made:
			kots = frappe.get_all("URY KOT", {"invoice": name}, pluck="name")
			if kots:
				frappe.db.delete("URY Print Job", {"reference_name": ["in", kots]})
				frappe.db.delete("URY KOT Items", {"parent": ["in", kots]})
				frappe.db.delete("URY KOT", {"name": ["in", kots]})
			frappe.db.delete("URY Order Approval Log", {"invoice": name})
			frappe.db.delete("POS Invoice Item", {"parent": name})
			frappe.db.delete("POS Invoice", {"name": name})
		frappe.db.set_value("URY Table", self.table, "occupied", 0, update_modified=False)
		frappe.db.commit()
