"""Printing a bill must not count as an edit of the order.

The POS sends the order's `modified` with each change and the server refuses
the change if `modified` moved ("This order has been modified"). Printing the
bill used to move it, so a waiter who printed and then added an item had to
reload. Needs a draft POS Invoice on the site; skipped where there is none.
"""

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury.api.ury_print import network_printing

PRINTER = "Test Keep Order Printer"
AGENT = "Test Keep Order PC"


class TestPrintKeepsOrder(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.invoice = frappe.db.get_value("POS Invoice", {"docstatus": 0}, "name", order_by="creation desc")
		if not self.invoice:
			self.skipTest("Needs a draft POS Invoice")
		if not frappe.db.exists("Network Printer Settings", PRINTER):
			frappe.get_doc(
				{"doctype": "Network Printer Settings", "name": PRINTER, "printer_name": PRINTER, "server_ip": "localhost", "port": 631}
			).insert(ignore_permissions=True, set_name=PRINTER)
		if frappe.db.exists("URY Print Agent", AGENT):
			frappe.delete_doc("URY Print Agent", AGENT, force=True, ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "URY Print Agent",
				"agent_name": AGENT,
				"branch": frappe.db.get_value("POS Invoice", self.invoice, "branch") or frappe.db.get_value("Branch", {}, "name"),
				"enabled": 1,
				"printers": [{"printer": PRINTER, "windows_printer": "Bills"}],
			}
		).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()

	def test_printing_the_bill_keeps_modified(self):
		frappe.db.set_value("POS Invoice", self.invoice, "invoice_printed", 0, update_modified=False)
		before = frappe.db.get_value("POS Invoice", self.invoice, "modified")
		self.assertEqual(network_printing("POS Invoice", self.invoice, PRINTER), "Success")
		printed, after = frappe.db.get_value("POS Invoice", self.invoice, ["invoice_printed", "modified"])
		self.assertEqual(printed, 1)
		self.assertEqual(after, before)
