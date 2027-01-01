from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury import payment_correction as pc


def _bill(**kw):
	values = dict(name="RCINV-T1", docstatus=1, status="Paid", is_return=0, custom_complimentary=0,
		custom_merge_group=None, custom_merged_pos_invoice=None, consolidated_invoice=None)
	values.update(kw)
	return frappe._dict(values)


class TestCheckCorrectable(FrappeTestCase):
	@patch.object(pc, "_closed_by", return_value=None)
	def test_a_paid_bill_in_an_open_shift_can_be_corrected(self, _closed):
		pc.check_correctable(_bill())

	def test_an_unpaid_bill_cannot(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Only a paid bill"):
			pc.check_correctable(_bill(docstatus=0))

	@patch.object(pc, "_closed_by", return_value="POS-CLO-1")
	def test_a_bill_whose_shift_is_closed_cannot(self, _closed):
		with self.assertRaisesRegex(frappe.ValidationError, "already closed .POS-CLO-1."):
			pc.check_correctable(_bill())

	def test_a_consolidated_bill_cannot(self):
		with self.assertRaisesRegex(frappe.ValidationError, "already closed"):
			pc.check_correctable(_bill(consolidated_invoice="ACC-SINV-1"))

	def test_merged_returns_and_complimentary_bills_cannot(self):
		for kw in ({"custom_merge_group": "G1"}, {"custom_merged_pos_invoice": "RCINV-T2"}, {"is_return": 1}, {"custom_complimentary": 1}):
			with self.assertRaises(frappe.ValidationError, msg=str(kw)):
				pc.check_correctable(_bill(**kw))


class TestDescribe(FrappeTestCase):
	def test_lists_only_lines_with_money(self):
		rows = [
			{"mode_of_payment": "Cash", "amount": 0},
			{"mode_of_payment": "M-Pesa", "amount": 1200, "reference_no": "ULV3S8QPUS"},
			{"mode_of_payment": "Card", "amount": 300},
		]
		self.assertEqual(pc.describe(rows), "M-Pesa 1,200 (ULV3S8QPUS) + Card 300")
