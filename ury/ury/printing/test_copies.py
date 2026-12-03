"""Reprints say COPY on top; the first print of a bill or receipt doesn't."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury.printing import agent, copies


class TestCopyMark(FrappeTestCase):
	def test_banner_goes_inside_the_print_format(self):
		html = '<html><body><div class="print-format-gutter"><div class="print-format small">Bill</div></div></body></html>'
		marked = copies.mark(html)
		self.assertIn('<div class="print-format small">' + copies.BANNER + "Bill", marked)
		self.assertEqual(marked.count("COPY"), 1)

	def test_banner_without_a_print_format_div(self):
		self.assertIn("<body>" + copies.BANNER, copies.mark("<html><body><p>Bill</p></body></html>"))
		self.assertTrue(copies.mark("<p>Bill</p>").startswith(copies.BANNER))

	def test_agent_marks_only_copies(self):
		job = SimpleNamespace(content="<body>Bill</body>", is_copy=0, get=lambda f: job.is_copy)
		self.assertNotIn("COPY", agent.render(job))
		job.is_copy = 1
		self.assertIn("COPY", agent.render(job))


class TestCopyCount(FrappeTestCase):
	"""On a real draft bill, rolled back afterwards."""

	def setUp(self):
		if not frappe.get_meta("POS Invoice").has_field(copies.FIELD):
			self.skipTest("custom_print_count not installed (run migrate)")
		self.invoice = frappe.db.get_value("POS Invoice", {"docstatus": 0}, "name")
		if not self.invoice:
			self.skipTest("no draft POS Invoice on this site")
		frappe.db.set_value("POS Invoice", self.invoice, copies.FIELD, 0, update_modified=False)

	def tearDown(self):
		frappe.db.rollback()

	def test_first_print_is_original_then_copies(self):
		self.assertFalse(copies.is_copy(self.invoice))
		copies.count_print(self.invoice)
		self.assertTrue(copies.is_copy(self.invoice))
		copies.count_print(self.invoice)
		self.assertEqual(frappe.db.get_value("POS Invoice", self.invoice, copies.FIELD), 2)

	def test_changed_items_start_again(self):
		copies.count_print(self.invoice)
		doc = frappe.get_doc("POS Invoice", self.invoice)
		copies.reset_if_changed(doc)
		self.assertEqual(doc.get(copies.FIELD), 1, "unchanged bill keeps its count")
		doc.total_qty = (doc.total_qty or 0) + 1
		copies.reset_if_changed(doc)
		self.assertEqual(doc.get(copies.FIELD), 0)

	def test_payment_starts_again(self):
		copies.count_print(self.invoice)
		doc = frappe.get_doc("POS Invoice", self.invoice)
		copies.reset_on_payment(doc)
		self.assertFalse(copies.is_copy(self.invoice))

	def test_one_print_on_several_printers_is_all_original(self):
		from ury.ury.api import ury_print

		sent = []
		with patch("ury.ury.printing.queue.agent_for_printer", return_value="PC"), patch(
			"ury.ury.printing.queue.send", side_effect=lambda *a, **k: sent.append(k["copy"])
		), patch("ury.ury.station.session.station_bill_printer", return_value=None), patch(
			"frappe.get_all", return_value=["P1", "P2"]
		), patch("ury.ury.roles.require_bill_printing"), patch("frappe.has_permission", return_value=True):
			ury_print.select_network_printer("Any Profile", self.invoice)
			copies.count_print(self.invoice)
			ury_print.select_network_printer("Any Profile", self.invoice)
		self.assertEqual(sent, [False, False, True, True])
