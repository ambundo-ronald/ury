"""Split and merged bills: never paid twice, never stuck unpaid.

Real Take Away orders on a restaurant with a POS session open and a menu
(like the shift handover test); it removes what it made.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from ury.ury import pos_session, waiter_credit
from ury.ury.test_shift_handover import add_staff


class TestSplitAndMerge(FrappeTestCase):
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
		self.waiter = add_staff("waiter", "URY Captain", self.restaurant)
		self.manager = add_staff("manager", "URY Manager", self.restaurant)
		self.cashier = pos_session.open_session(self.restaurant.profile).user
		self.made = []
		frappe.db.commit()
		self.addCleanup(self.cleanup)

	# --- what the POS does -------------------------------------------------

	def as_user(self, user, fn, *args, **kwargs):
		"""One POS request: committed when it succeeds, like a real request
		(merge_bills rolls back the whole transaction when it refuses)."""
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

	def order(self, lines, invoice=None):
		from ury.ury.doctype.ury_order.ury_order import sync_order

		result = self.as_user(
			self.waiter, sync_order,
			items=[{"item": i.item, "item_name": i.item_name, "rate": i.rate, "qty": q} for i, q in lines],
			cashier=None, owner=None, mode_of_payment="Cash", no_of_pax=1, last_invoice=invoice, waiter=self.waiter,
			pos_profile=self.restaurant.profile, invoice=invoice, order_type="Take Away",
			last_modified_time=invoice and str(frappe.db.get_value("POS Invoice", invoice, "modified")),
		)
		if not invoice:
			self.made.append(result["name"])
		return result["name"]

	def print_bill(self, invoice):
		from ury.ury.api.ury_print import qz_print_update

		self.as_user(self.waiter, qz_print_update, invoice)

	def split(self, invoice, qty):
		from ury.ury.doctype.ury_order.ury_order import split_bill

		row = frappe.get_doc("POS Invoice", invoice).items[0]
		result = self.as_user(self.cashier, split_bill, invoice, [{"name": row.name, "qty": qty}])
		new = result["new_invoice"]
		self.made.append(new)
		return new

	def merge(self, primary, secondary, user=None):
		from ury.ury_pos.api import merge_bills

		result = self.as_user(user or self.cashier, merge_bills, primary, secondary)
		# merge_bills answers a refusal instead of raising; the POS shows its message.
		if result.get("status") == "error":
			raise frappe.ValidationError(result.get("message"))
		return result

	def pay(self, invoice, amount):
		from ury.ury.doctype.ury_order.ury_order import make_invoice

		doc = frappe.get_doc("POS Invoice", invoice)
		return self.as_user(
			self.cashier, make_invoice, customer=doc.customer,
			payments=[{"mode_of_payment": "Cash", "amount": amount}], cashier=None,
			pos_profile=self.restaurant.profile, owner=None, invoice=invoice,
		)

	def total(self, invoice):
		return flt(frappe.db.get_value("POS Invoice", invoice, "rounded_total"))

	def state(self, invoice):
		return frappe.db.get_value("POS Invoice", invoice, ["docstatus", "paid_amount", "change_amount"], as_dict=True)

	# --- split ---------------------------------------------------------------

	def test_split_parts_are_each_paid_once(self):
		first, _ = self.items
		original = self.order([(first, 4)])
		self.print_bill(original)
		part = self.split(original, 2)

		# The part can be paid straight away: no waiter needed to print it.
		self.assertEqual(frappe.db.get_value("POS Invoice", part, "invoice_printed"), 1)
		# Each bill credits its waiter for exactly its own items.
		for name in (original, part):
			credits = frappe.get_doc("POS Invoice", name).get(waiter_credit.TABLE)
			self.assertEqual([flt(c.qty) for c in credits], [2], name)

		self.pay(original, self.total(original))
		self.pay(part, self.total(part))
		self.assertEqual(self.state(original).docstatus, 1)
		self.assertEqual(self.state(part).docstatus, 1)
		with self.assertRaises(frappe.ValidationError):
			self.pay(original, self.total(original))

	def test_split_parts_merge_back_and_are_paid_once_and_a_merged_bill_cannot_be_split(self):
		from ury.ury.doctype.ury_order.ury_order import split_bill

		first, second = self.items
		# Two split orders (like 386 → 442, 444 and 401 → 419), all paid as one.
		original = self.order([(first, 3)])
		self.print_bill(original)
		part1 = self.split(original, 1)
		part2 = self.split(original, 1)
		other = self.order([(second, 2)])
		self.print_bill(other)
		other_part = self.split(other, 1)
		bills = [original, part1, part2, other, other_part]
		# original and other_part already a pair from before merge groups (386 ↔ 419).
		frappe.db.set_value("POS Invoice", original, "custom_merged_pos_invoice", other_part, update_modified=False)
		frappe.db.set_value("POS Invoice", other_part, "custom_merged_pos_invoice", original, update_modified=False)
		frappe.db.commit()
		for name in (part1, part2, other):
			self.merge(original, name)
		self.assertEqual(len({frappe.db.get_value("POS Invoice", n, "custom_merge_group") for n in bills}), 1)

		# A merged bill can't be split again.
		row = frappe.get_doc("POS Invoice", part1).items[0]
		with self.assertRaises(frappe.ValidationError):
			self.as_user(self.cashier, split_bill, part1, [{"name": row.name, "qty": 1}])

		combined = sum(self.total(n) for n in bills)
		with self.assertRaises(frappe.ValidationError):
			self.pay(part2, self.total(part2))
		self.pay(part2, combined)
		for name in bills:
			self.assertEqual(self.state(name).docstatus, 1, name)
			self.assertAlmostEqual(flt(self.state(name).paid_amount), self.total(name), 2)
		with self.assertRaises(frappe.ValidationError):
			self.pay(original, self.total(original))

	# --- merge ---------------------------------------------------------------

	def test_merged_bills_are_paid_together_once(self):
		first, second = self.items
		a = self.order([(first, 1)])
		b = self.order([(second, 2)])
		self.merge(a, b)

		# Unpaid: no payment lines copied across (Mohamed's 600 on a 200 bill).
		for name in (a, b):
			self.assertLessEqual(flt(self.state(name).paid_amount), self.total(name) + 0.01, name)

		# An item added after the merge reaches the combined bill.
		self.order([(first, 2)], invoice=a)
		self.assertAlmostEqual(flt(frappe.db.get_value("POS Invoice", b, "custom_merged_total")), self.total(a))

		# Printing one prints the pair.
		self.print_bill(a)
		self.assertEqual(frappe.db.get_value("POS Invoice", b, "invoice_printed"), 1)

		combined = self.total(a) + self.total(b)
		# Short of the combined total: refused, nothing paid.
		with self.assertRaises(frappe.ValidationError):
			self.pay(a, self.total(a))
		self.assertEqual((self.state(a).docstatus, self.state(b).docstatus), (0, 0))

		# The combined total plus change: both paid, each its own total, change off the cash.
		self.pay(a, combined + 100)
		for name in (a, b):
			state = self.state(name)
			self.assertEqual(state.docstatus, 1, name)
			self.assertAlmostEqual(flt(state.paid_amount), self.total(name), msg=name)
			self.assertEqual(flt(state.change_amount), 0, name)
		with self.assertRaises(frappe.ValidationError):
			self.pay(b, self.total(b))

	def test_four_bills_paid_as_one(self):
		"""One customer pays for orders 409, 348, 405 and 420 together."""
		from ury.ury import bill_merge

		first, second = self.items
		a = self.order([(first, 1)])
		b = self.order([(second, 1)])
		c = self.order([(first, 2)])
		d = self.order([(second, 2)])
		self.merge(a, b)
		self.merge(a, c)  # a merged bill takes more bills
		self.merge(d, a)  # and joins from either side
		group = sorted(bill_merge.members(a))
		self.assertEqual(group, sorted([a, b, c, d]))
		with self.assertRaises(frappe.ValidationError):
			self.merge(b, c)  # already merged

		# Each bill carries the others' items, with the bill they came from.
		doc = frappe.get_doc("POS Invoice", a)
		self.assertEqual({r.source_invoice for r in doc.custom_merged_pos_invoice_details}, {b, c, d})
		self.assertAlmostEqual(flt(doc.custom_merged_total), self.total(b) + self.total(c) + self.total(d))

		# An item added to one bill reaches the others' combined total.
		self.order([(second, 1), (first, 1)], invoice=b)
		self.assertAlmostEqual(
			flt(frappe.db.get_value("POS Invoice", c, "custom_merged_total")),
			self.total(a) + self.total(b) + self.total(d),
		)

		self.print_bill(c)
		self.assertTrue(all(frappe.db.get_value("POS Invoice", n, "invoice_printed") for n in group))

		combined = sum(self.total(n) for n in group)
		with self.assertRaises(frappe.ValidationError):
			self.pay(a, combined - 1)
		self.assertTrue(all(self.state(n).docstatus == 0 for n in group))

		self.pay(c, combined)
		for name in group:
			state = self.state(name)
			self.assertEqual(state.docstatus, 1, name)
			self.assertAlmostEqual(flt(state.paid_amount), self.total(name), msg=name)
		with self.assertRaises(frappe.ValidationError):
			self.pay(d, self.total(d))

	def test_cancelling_one_of_three_keeps_the_others_merged(self):
		from ury.ury import bill_merge
		from ury.ury.doctype.ury_order.ury_order import cancel_order

		first, second = self.items
		a = self.order([(first, 1)])
		b = self.order([(second, 1)])
		c = self.order([(first, 1)])
		self.merge(a, b)
		self.merge(a, c)
		self.as_user(self.manager, cancel_order, b, "Guest left")
		self.assertEqual(sorted(bill_merge.members(a)), sorted([a, c]))
		self.assertAlmostEqual(flt(frappe.db.get_value("POS Invoice", a, "custom_merged_total")), self.total(c))
		self.assertFalse(frappe.db.get_value("POS Invoice", b, "custom_merge_group"))

	def test_cancelling_one_frees_the_other(self):
		from ury.ury.doctype.ury_order.ury_order import cancel_order

		first, second = self.items
		a = self.order([(first, 1)])
		b = self.order([(second, 1)])
		self.merge(a, b)
		self.as_user(self.manager, cancel_order, a, "Guest left")

		self.assertFalse(frappe.db.get_value("POS Invoice", b, "custom_merged_pos_invoice"))
		self.assertEqual(flt(frappe.db.get_value("POS Invoice", b, "custom_merged_total")), 0)
		self.print_bill(b)
		self.pay(b, self.total(b))
		self.assertEqual(self.state(b).docstatus, 1)

	# --- cleanup -------------------------------------------------------------

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in reversed([n for n in self.made if n]):
			if not frappe.db.exists("POS Invoice", name):
				continue
			kots = frappe.get_all("URY KOT", {"invoice": name}, pluck="name")
			if kots:
				frappe.db.delete("URY Print Job", {"reference_name": ["in", kots]})
				frappe.db.delete("URY KOT Items", {"parent": ["in", kots]})
				frappe.db.delete("URY KOT", {"name": ["in", kots]})
			frappe.db.set_value("POS Invoice", name, "custom_merged_pos_invoice", None, update_modified=False)
			if frappe.db.get_value("POS Invoice", name, "docstatus") == 1:
				doc = frappe.get_doc("POS Invoice", name)
				doc.flags.ignore_permissions = True
				doc.flags.ignore_links = True
				doc.cancel()
			frappe.delete_doc("POS Invoice", name, force=True, ignore_permissions=True)
		frappe.db.commit()
