"""Recipe ingredients come out of stock when the shift is closed.

TestRecipeMath needs only a company with a warehouse and rolls back.
TestRecipeStockAtClosing runs real shifts (order, pay, close) like the shift
handover test, so it needs a restaurant with a POS session open and commits;
it removes what it made and leaves the till open for the same cashier.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from ury.ury import pos_session
from ury.ury.hooks import ury_recipe_stock
from ury.ury import test_shift_handover as handover
from ury.ury.test_shift_handover import add_staff, close_shift, open_shift

PREFIX = "URY Recipe Test"
FLOUR, EGG, SAUCE, SODA, DISH = (f"{PREFIX} {n}" for n in ("Flour", "Egg", "Sauce", "Soda", "Pizza"))


def make_item(code, stock, uom):
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": uom,
				"is_stock_item": stock,
				"valuation_rate": 100 if stock else 0,
			}
		).insert(ignore_permissions=True)


def make_bom(item, company, quantity, lines):
	"""A submitted default BOM; `lines` are (item, qty)."""
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": item,
			"company": company,
			"quantity": quantity,
			"is_default": 1,
			"is_active": 1,
			"rm_cost_as_per": "Valuation Rate",
			"items": [{"item_code": code, "qty": qty, "rate": 100} for code, qty in lines],
		}
	)
	bom.insert(ignore_permissions=True)
	bom.submit()
	return bom.name


def make_recipes(company, dish=DISH):
	"""Pizza = 0.25 Kg flour + 1 egg + 0.5 L sauce; 2 L sauce = 0.2 Kg flour.

	So one pizza uses 0.3 Kg flour and 1 egg.
	"""
	make_item(FLOUR, 1, "Kg")
	make_item(EGG, 1, "Nos")
	make_item(SAUCE, 0, "Litre")
	make_item(SODA, 1, "Nos")
	if dish == DISH:
		make_item(DISH, 0, "Nos")
	boms = [make_bom(SAUCE, company, 2, [(FLOUR, 0.2)])]
	boms.append(make_bom(dish, company, 1, [(FLOUR, 0.25), (EGG, 1), (SAUCE, 0.5)]))
	return boms


def any_company():
	return frappe.db.get_value("Warehouse", {"is_group": 0, "company": ["is", "set"]}, "company")


class TestRecipeMath(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.company = any_company()
		if not self.company:
			self.skipTest("Needs a company with a warehouse")
		make_recipes(self.company)

	def tearDown(self):
		frappe.db.rollback()

	def test_nested_recipe(self):
		used = ury_recipe_stock.ingredients_used({DISH: 3})
		self.assertAlmostEqual(used[FLOUR], 0.9)
		self.assertAlmostEqual(used[EGG], 3)
		self.assertNotIn(SAUCE, used)

	def test_stock_items_sold_directly_are_left_to_erpnext(self):
		self.assertEqual(ury_recipe_stock.ingredients_used({SODA: 4}), {})

	def test_dish_without_a_recipe_uses_nothing(self):
		make_item(f"{PREFIX} Plain", 0, "Nos")
		self.assertEqual(ury_recipe_stock.ingredients_used({f"{PREFIX} Plain": 2}), {})

	def test_whole_number_units_round_up(self):
		warehouse = frappe.db.get_value("Warehouse", {"is_group": 0, "company": self.company}, "name")
		closing = frappe._dict(name="X", company=self.company, posting_date=None)
		entry = ury_recipe_stock.build_stock_entry(closing, warehouse, None, {EGG: 1.5, FLOUR: 0.3333333333})
		qty = {row.item_code: row.qty for row in entry.items}
		self.assertEqual(qty[EGG], 2)
		self.assertEqual(qty[FLOUR], 0.333333)
		self.assertEqual(entry.purpose, "Material Issue")
		self.assertEqual(
			entry.items[0].expense_account, frappe.get_cached_value("Company", self.company, "default_expense_account")
		)


class TestRecipeStockAtClosing(FrappeTestCase):
	take_away = handover.TestShiftHandover.take_away
	pay = handover.TestShiftHandover.pay

	def setUp(self):
		frappe.set_user("Administrator")
		previous = frappe.in_test
		frappe.in_test = True
		self.addCleanup(setattr, frappe, "in_test", previous)

		from ury.ury.station.test_order_attribution import find_restaurant

		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with today's session open, a free table and a menu")
		self.dish = self.restaurant.item.item
		if frappe.db.get_value("Item", self.dish, "is_stock_item") or frappe.db.get_value("Item", self.dish, "default_bom"):
			self.skipTest("Needs a menu item that is not a stock item and has no recipe")
		profile = frappe.db.get_value(
			"POS Profile",
			self.restaurant.profile,
			["company", "custom_deduct_recipe_ingredients", "custom_ingredients_warehouse"],
			as_dict=True,
		)
		self.company = profile.company
		self.cashier = pos_session.open_session(self.restaurant.profile).user
		self.manager = add_staff("manager", "URY Manager", self.restaurant)
		self.boms = []
		self.addCleanup(self.cleanup, profile)

		self.store = self.make_warehouse("Store")
		self.empty_store = self.make_warehouse("Empty")
		self.boms = make_recipes(self.company, dish=self.dish)
		frappe.db.commit()
		receipt = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"company": self.company,
				"to_warehouse": self.store,
				"items": [
					{"item_code": FLOUR, "qty": 10, "basic_rate": 200, "t_warehouse": self.store},
					{"item_code": EGG, "qty": 20, "basic_rate": 20, "t_warehouse": self.store},
				],
			}
		)
		receipt.insert(ignore_permissions=True)
		receipt.submit()
		self.receipt = receipt.name
		frappe.db.commit()

	def make_warehouse(self, name):
		abbr = frappe.get_cached_value("Company", self.company, "abbr")
		full = f"{PREFIX} {name} - {abbr}"
		if not frappe.db.exists("Warehouse", full):
			frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": f"{PREFIX} {name}", "company": self.company}
			).insert(ignore_permissions=True)
		return full

	def use_recipes(self, warehouse):
		frappe.db.set_value(
			"POS Profile",
			self.restaurant.profile,
			{"custom_deduct_recipe_ingredients": 1, "custom_ingredients_warehouse": warehouse},
		)
		frappe.db.commit()

	def shift_selling(self, qty):
		"""Close the open shift, sell `qty` of the dish in a new one and close it."""
		close_shift(pos_session.open_session(self.restaurant.profile), self.manager)
		session = open_shift(self.cashier, self.restaurant)
		self.restaurant.item = frappe._dict(self.restaurant.item)
		for _ in range(qty):
			self.pay(self.take_away(self.cashier), self.cashier)
		closing = close_shift(frappe._dict(name=session), self.manager)
		frappe.db.commit()
		return closing

	def entry_for(self, closing):
		name = frappe.db.get_value("Stock Entry", {ury_recipe_stock.LINK_FIELD: closing.name}, "name")
		return name and frappe.get_doc("Stock Entry", name)

	def test_closing_takes_the_recipes_out_of_stock(self):
		self.use_recipes(self.store)
		closing = self.shift_selling(2)

		entry = self.entry_for(closing)
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.purpose, "Material Issue")
		qty = {row.item_code: flt(row.qty) for row in entry.items}
		self.assertAlmostEqual(qty[FLOUR], 0.6)
		self.assertEqual(qty[EGG], 2)
		self.assertNotIn(SAUCE, qty)
		self.assertAlmostEqual(flt(frappe.db.get_value("Bin", {"item_code": FLOUR, "warehouse": self.store}, "actual_qty")), 9.4)

		ury_recipe_stock.on_cancel(closing)
		self.assertEqual(frappe.db.get_value("Stock Entry", entry.name, "docstatus"), 2)
		self.assertAlmostEqual(flt(frappe.db.get_value("Bin", {"item_code": FLOUR, "warehouse": self.store}, "actual_qty")), 10)

	def test_short_stock_does_not_stop_the_closing(self):
		self.use_recipes(self.empty_store)
		closing = self.shift_selling(1)

		self.assertEqual(closing.docstatus, 1)
		entry = self.entry_for(closing)
		self.assertEqual(entry.docstatus, 0)
		comments = frappe.get_all(
			"Comment", {"reference_doctype": "POS Closing Entry", "reference_name": closing.name}, pluck="content"
		)
		self.assertTrue(any(entry.name in c for c in comments))

		ury_recipe_stock.on_cancel(closing)
		self.assertFalse(frappe.db.exists("Stock Entry", entry.name))

	def test_off_by_default(self):
		closing = self.shift_selling(1)
		self.assertIsNone(self.entry_for(closing))

	def cleanup(self, profile):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		session = pos_session.open_session(self.restaurant.profile)
		if session and session.user != self.cashier:
			close_shift(session, self.manager)
			session = None
		if not session:
			open_shift(self.cashier, self.restaurant)
		frappe.db.set_value("URY Table", self.restaurant.table, "occupied", 0, update_modified=False)
		frappe.db.set_value(
			"POS Profile",
			self.restaurant.profile,
			{
				"custom_deduct_recipe_ingredients": profile.custom_deduct_recipe_ingredients or 0,
				"custom_ingredients_warehouse": profile.custom_ingredients_warehouse,
			},
		)
		frappe.db.commit()

		touched = set(frappe.get_all("Stock Entry Detail", {"item_code": ["like", f"{PREFIX}%"]}, pluck="parent"))
		for name in frappe.get_all(
			"Stock Entry", {"name": ["in", list(touched) or [""]], "docstatus": 1}, pluck="name", order_by="creation desc"
		):
			frappe.get_doc("Stock Entry", name).cancel()
		for name in frappe.get_all("Stock Entry", {"name": ["in", list(touched) or [""]], "docstatus": 0}, pluck="name"):
			frappe.delete_doc("Stock Entry", name, ignore_permissions=True)
		for bom in reversed(self.boms):
			frappe.get_doc("BOM", bom).cancel()
		frappe.db.set_value("Item", self.dish, "default_bom", None)
		frappe.db.commit()
