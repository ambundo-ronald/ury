"""Orders without a customer get the POS Profile's customer for their order type."""

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury.doctype.ury_order.ury_order import default_customer_for


def profile(**values):
	return frappe._dict(
		{
			"customer": None,
			"custom_dine_in_customer": None,
			"custom_take_away_customer": None,
			"custom_delivery_customer": None,
			**values,
		}
	)


class TestDefaultCustomerFor(FrappeTestCase):
	def test_each_order_type_has_its_own_customer(self):
		p = profile(
			customer="General",
			custom_dine_in_customer="Walk-in",
			custom_take_away_customer="Take away",
			custom_delivery_customer="Delivery",
		)
		self.assertEqual(default_customer_for(p, "Dine In"), "Walk-in")
		self.assertEqual(default_customer_for(p, "Take Away"), "Take away")
		self.assertEqual(default_customer_for(p, "Delivery"), "Delivery")

	def test_falls_back_to_the_profile_customer(self):
		p = profile(customer="General", custom_dine_in_customer="Walk-in")
		self.assertEqual(default_customer_for(p, "Take Away"), "General")
		self.assertEqual(default_customer_for(p, "Phone In"), "General")
		self.assertEqual(default_customer_for(p, None), "General")

	def test_nothing_set_gives_none(self):
		self.assertIsNone(default_customer_for(profile(), "Dine In"))

	def test_the_fields_exist_on_pos_profile(self):
		meta = frappe.get_meta("POS Profile")
		for field in ("custom_dine_in_customer", "custom_take_away_customer", "custom_delivery_customer"):
			with self.subTest(field=field):
				self.assertEqual(meta.get_field(field).options, "Customer")


class TestOrderWithoutCustomer(FrappeTestCase):
	"""A real Dine In order with no customer, through a PIN sign-in. Needs a
	working restaurant (see test_order_attribution); skipped elsewhere."""

	def setUp(self):
		from ury.ury.station import test_utils as utils
		from ury.ury.station.test_order_attribution import find_restaurant

		self.utils = utils
		frappe.set_user("Administrator")
		utils.run_jobs_inline(self)
		utils.cleanup()
		self.restaurant = find_restaurant()
		if not self.restaurant:
			self.skipTest("Needs a POS Profile with an open POS session, a free table and a menu")
		utils.make_station()
		self.addCleanup(utils.restore_settings, utils.stored_settings())
		frappe.db.set_single_value("URY Station Settings", "waiter_email_domain", utils.EMAIL_DOMAIN)

		self.customer = "Test Dine In Default"
		if not frappe.db.exists("Customer", self.customer):
			frappe.get_doc({"doctype": "Customer", "customer_name": self.customer, "customer_type": "Individual"}).insert(
				ignore_permissions=True
			)
		fields = ["customer", "custom_dine_in_customer"]
		self.saved = frappe.db.get_value("POS Profile", self.restaurant.profile, fields, as_dict=True)
		frappe.db.set_value("POS Profile", self.restaurant.profile, {"customer": None, "custom_dine_in_customer": self.customer})
		self.invoices = []
		self.addCleanup(self.remove_test_data)

	def remove_test_data(self):
		frappe.set_user("Administrator")
		for invoice in self.invoices:
			for kot in frappe.get_all("URY KOT", filters={"invoice": invoice}, pluck="name"):
				frappe.db.delete("URY Print Job", {"reference_name": kot})
				frappe.db.delete("URY KOT Items", {"parent": kot})
				frappe.db.delete("URY KOT", {"name": kot})
			frappe.delete_doc("POS Invoice", invoice, force=True, ignore_permissions=True)
		frappe.db.set_value("URY Table", self.restaurant.table, "occupied", 0, update_modified=False)
		frappe.db.set_value("POS Profile", self.restaurant.profile, dict(self.saved))
		frappe.delete_doc("Customer", self.customer, force=True, ignore_permissions=True)
		self.utils.cleanup()
		frappe.db.commit()

	def test_dine_in_order_without_a_customer_gets_the_dine_in_customer(self):
		from ury.ury.station.test_utils import Browser
		from ury.ury.station.waiter import create_waiter

		pin = self.utils.new_pin()
		create_waiter("Default Customer Tester", pin, self.restaurant.branch, self.restaurant.profile)
		browser = Browser()
		self.assertTrue(browser.sign_in(pin)["ok"])
		item = self.restaurant.item
		response = browser._request(
			"post",
			"/api/method/ury.ury.doctype.ury_order.ury_order.sync_order",
			json=dict(
				items=[{"item": item.item, "item_name": item.item_name, "rate": item.rate, "qty": 1}],
				table=self.restaurant.table,
				room=self.restaurant.room,
				order_type="Dine In",
				pos_profile=self.restaurant.profile,
				no_of_pax=1,
				mode_of_payment="Cash",
				last_invoice=None,
				invoice=None,
				customer=None,
				waiter=None,
				cashier=None,
				owner=None,
			),
		)
		self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[-2000:])
		invoice = response.get_json()["message"]
		self.invoices.append(invoice["name"])
		self.assertEqual(frappe.db.get_value("POS Invoice", invoice["name"], "customer"), self.customer)
