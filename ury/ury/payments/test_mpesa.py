"""M-Pesa at the POS: picking received payments, STK prompts, and claiming them when settling.

The frappe_mpsa_payments app needs hrms and lending, so the test site does
not have it. These tests create stand-ins for its three doctypes with the
fields URY uses, and remove them afterwards.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from ury.ury.payments import mpesa

COMPANY = "URY Mpesa Test Co"
PAYBILL = "600111"
PROFILE = "URY Mpesa Test Profile"
MPESA = "URY Test M-Pesa"

STAND_INS = {
	"Mpesa Settings": (0, [("company", "Data"), ("business_shortcode", "Data"), ("till_number", "Data"), ("payment_gateway_name", "Data"), ("sandbox", "Check")]),
	"Mpesa C2B Payment Register": (
		1,
		[
			("full_name", "Data"), ("transid", "Data"), ("transamount", "Float"), ("businessshortcode", "Data"),
			("billrefnumber", "Data"), ("msisdn", "Data"), ("posting_date", "Date"), ("posting_time", "Time"),
			("company", "Data"), ("customer", "Data"), ("mode_of_payment", "Data"), ("submit_payment", "Check"),
			("pos_invoice", "Data"),
		],
	),
	"Mpesa Express Request": (
		1,
		[
			("settings", "Data"), ("phone_number", "Data"), ("amount", "Currency"), ("timestamp", "Datetime"),
			("reference_doctype", "Data"), ("reference_name", "Data"), ("checkout_request_id", "Data"),
			("response_description", "Data"), ("status", "Data"), ("transaction_id", "Data"), ("result_desc", "Data"),
		],
	),
}


def _make_stand_ins():
	for name, (submittable, fields) in STAND_INS.items():
		if frappe.db.exists("DocType", name):
			continue
		frappe.get_doc(
			{
				"doctype": "DocType",
				"name": name,
				"module": "URY",
				"custom": 1,
				"is_submittable": submittable,
				"autoname": "hash",
				"fields": [{"fieldname": f, "fieldtype": t, "label": f} for f, t in fields],
				"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1, "submit": submittable, "cancel": submittable}],
			}
		).insert(ignore_permissions=True)


def _drop_stand_ins():
	for name in STAND_INS:
		if frappe.db.get_value("DocType", name, "custom"):
			frappe.delete_doc("DocType", name, force=True, ignore_permissions=True)


class TestMpesaAtThePos(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		_make_stand_ins()
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		_drop_stand_ins()
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.get_doc({"doctype": "Mpesa Settings", "company": COMPANY, "business_shortcode": PAYBILL, "payment_gateway_name": "Test"}).insert()
		self.invoice = frappe._dict(name="ACC-PSINV-TEST-1", customer="Walk-In", company=COMPANY, pos_profile=PROFILE)
		self.patches = [
			patch.object(mpesa, "installed", return_value=True),
			patch.object(mpesa, "_phone_modes", return_value=[MPESA]),
			patch.object(mpesa.roles, "can_bill", return_value=True),
			patch.object(mpesa, "_profile", return_value=frappe._dict(company=COMPANY)),
		]
		for p in self.patches:
			p.start()

	def tearDown(self):
		for p in self.patches:
			p.stop()
		frappe.db.rollback()

	def _received(self, amount, code, shortcode=PAYBILL, name="Jane Wanjiku", phone="254712345678", age_hours=0):
		doc = frappe.get_doc(
			{
				"doctype": "Mpesa C2B Payment Register",
				"full_name": name,
				"transid": code,
				"transamount": amount,
				"businessshortcode": shortcode,
				"msisdn": phone,
			}
		).insert()
		if age_hours:
			doc.db_set("creation", add_to_date(now_datetime(), hours=-age_hours))
		return doc.name

	# Picking received payments

	def test_lists_recent_unused_payments_for_this_business_only(self):
		mine = self._received(500, "TKA1")
		self._received(300, "TKB2", shortcode="999999")
		self._received(200, "TKC3", age_hours=10)
		used = self._received(100, "TKD4")
		frappe.get_doc("Mpesa C2B Payment Register", used).submit()

		rows = mpesa.search_received(PROFILE)
		self.assertEqual([r["name"] for r in rows], [mine])
		self.assertEqual(rows[0]["phone"], "…678")
		self.assertNotIn("254712345678", str(rows))

	def test_search_finds_older_payments_by_code_name_or_phone(self):
		old = self._received(200, "TKC3XYZ", age_hours=30, name="Peter Otieno")
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "c3x")], [old])
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "Otieno")], [old])
		self.assertEqual(mpesa.search_received(PROFILE, "ab"), [])

	def test_search_by_amount_at_any_length(self):
		fifty = self._received(50, "TKE5AAA", age_hours=30, name="Grace Akinyi")
		big = self._received(1500, "TKF6BBB", age_hours=30, name="Loop Business")
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "50")], [fifty])
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "1,500")], [big])
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "KES 1500.00")], [big])
		self.assertEqual([r["name"] for r in mpesa.search_received(PROFILE, "Akinyi")], [fifty])

	def test_amounts_typed_in_the_search(self):
		self.assertEqual(mpesa._as_amount("1,500"), 1500)
		self.assertEqual(mpesa._as_amount("Ksh 850"), 850)
		self.assertIsNone(mpesa._as_amount("TKE5"))
		self.assertIsNone(mpesa._as_amount("0"))

	def test_claiming_marks_payments_used_and_sets_the_row(self):
		a = self._received(300, "TKA1")
		b = self._received(200, "TKB2")
		payments = [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [a, b]}, {"mode_of_payment": "Cash", "amount": 100}]
		mpesa.claim_for_invoice(self.invoice, payments)

		self.assertEqual(payments[0]["reference_no"], "TKA1, TKB2")
		self.assertEqual(payments[1], {"mode_of_payment": "Cash", "amount": 100})
		for name in (a, b):
			doc = frappe.get_doc("Mpesa C2B Payment Register", name)
			self.assertEqual((doc.docstatus, doc.customer, doc.mode_of_payment, doc.submit_payment, doc.pos_invoice), (1, "Walk-In", MPESA, 0, self.invoice.name))

	def test_a_payment_cannot_pay_two_bills(self):
		a = self._received(500, "TKA1")
		mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [a]}])
		other = frappe._dict(self.invoice, name="ACC-PSINV-TEST-2")
		with self.assertRaisesRegex(frappe.ValidationError, "already been used"):
			mpesa.claim_for_invoice(other, [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [a]}])

	def test_refuses_another_business_payment(self):
		elsewhere = self._received(500, "TKX9", shortcode="999999")
		with self.assertRaisesRegex(frappe.ValidationError, "not paid to this business"):
			mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [elsewhere]}])

	def test_refuses_an_amount_that_does_not_match(self):
		a = self._received(500, "TKA1")
		with self.assertRaisesRegex(frappe.ValidationError, "does not match"):
			mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": MPESA, "amount": 800, "mpesa_c2b": [a]}])

	def test_m_pesa_references_need_an_m_pesa_mode(self):
		a = self._received(500, "TKA1")
		with self.assertRaisesRegex(frappe.ValidationError, "not an M-Pesa mode"):
			mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": "Cash", "amount": 500, "mpesa_c2b": [a]}])

	# STK prompts

	# One payment shared by two bills

	def _bill(self, name, profile=PROFILE):
		return frappe._dict(self.invoice, name=name, pos_profile=profile)

	def _left(self, name, search=""):
		return {r["name"]: (r["amount"], r["total"]) for r in mpesa.search_received(PROFILE, search)}.get(name)

	def test_a_bill_can_take_part_and_leave_the_rest_for_another_bill(self):
		paid = self._received(500, "TKS500")
		fast_food = [{"mode_of_payment": MPESA, "amount": 200, "mpesa_c2b": [paid], "mpesa_keep_balance": True}]
		mpesa.claim_for_invoice(self._bill("FAST-FOOD-1", "Fast Food Profile"), fast_food)

		self.assertEqual((fast_food[0]["amount"], fast_food[0]["reference_no"]), (200, "TKS500"))
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", paid, "docstatus"), 0)
		self.assertEqual(self._left(paid), (300, 500))

		dining = [{"mode_of_payment": MPESA, "amount": 300, "mpesa_c2b": [paid]}]
		mpesa.claim_for_invoice(self._bill("DINING-1"), dining)
		self.assertEqual(dining[0]["amount"], 300)
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", paid, ["docstatus", "pos_invoice"]), (1, "DINING-1"))
		self.assertIsNone(self._left(paid))
		uses = frappe.get_all("URY Mpesa Allocation", filters={"mpesa_payment": paid}, fields=["pos_invoice", "pos_profile", "amount"], order_by="creation")
		self.assertEqual(
			sorted((u.pos_invoice, u.pos_profile, u.amount) for u in uses),
			[("DINING-1", PROFILE, 300), ("FAST-FOOD-1", "Fast Food Profile", 200)],
		)

	def test_giving_change_uses_the_whole_payment(self):
		paid = self._received(500, "TKS500")
		row = [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [paid], "mpesa_keep_balance": False}]
		mpesa.claim_for_invoice(self._bill("FAST-FOOD-1"), row)
		self.assertEqual(row[0]["amount"], 500)
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", paid, "docstatus"), 1)
		self.assertIsNone(self._left(paid))

	def test_a_shared_payment_cannot_pay_more_than_is_left(self):
		paid = self._received(500, "TKS500")
		mpesa.claim_for_invoice(self._bill("A"), [{"mode_of_payment": MPESA, "amount": 200, "mpesa_c2b": [paid], "mpesa_keep_balance": True}])
		with self.assertRaisesRegex(frappe.ValidationError, "does not match"):
			mpesa.claim_for_invoice(self._bill("B"), [{"mode_of_payment": MPESA, "amount": 400, "mpesa_c2b": [paid], "mpesa_keep_balance": True}])

	def test_what_is_left_stays_listed_and_is_found_by_its_amount(self):
		paid = self._received(500, "TKS500", age_hours=10)
		mpesa.claim_for_invoice(self._bill("A"), [{"mode_of_payment": MPESA, "amount": 200, "mpesa_c2b": [paid], "mpesa_keep_balance": True}])
		# Older than the recent window, but has some left: still in the list.
		self.assertEqual(self._left(paid), (300, 500))
		self.assertEqual(self._left(paid, "300"), (300, 500))
		self.assertEqual(self._left(paid, "500"), (300, 500))
		self.assertIsNone(self._left(paid, "200"))

	def test_keeping_the_balance_over_two_payments_uses_them_in_order(self):
		first = self._received(300, "TKA300")
		second = self._received(400, "TKB400")
		row = [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [first, second], "mpesa_keep_balance": True}]
		mpesa.claim_for_invoice(self._bill("A"), row)
		self.assertEqual((row[0]["amount"], row[0]["reference_no"]), (500, "TKA300, TKB400"))
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", first, "docstatus"), 1)
		self.assertEqual(self._left(second), (200, 400))

	def test_a_payment_the_bill_does_not_need_is_refused(self):
		first = self._received(500, "TKA500")
		second = self._received(100, "TKB100")
		with self.assertRaisesRegex(frappe.ValidationError, "not needed"):
			mpesa.claim_for_invoice(
				self._bill("A"), [{"mode_of_payment": MPESA, "amount": 500, "mpesa_c2b": [first, second], "mpesa_keep_balance": True}]
			)

	# Giving M-Pesa back when a bill's payment is corrected

	def test_a_corrected_bill_gives_its_share_back(self):
		paid = self._received(500, "TKS500")
		mpesa.claim_for_invoice(self._bill("A"), [{"mode_of_payment": MPESA, "amount": 200, "mpesa_c2b": [paid], "mpesa_keep_balance": True}])
		mpesa.claim_for_invoice(self._bill("B"), [{"mode_of_payment": MPESA, "amount": 300, "mpesa_c2b": [paid]}])
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", paid, "docstatus"), 1)

		released = mpesa.release_for_invoice(self._bill("B"))
		self.assertEqual(released, [{"code": "TKS500", "amount": 300}])
		self.assertEqual(frappe.db.get_value("Mpesa C2B Payment Register", paid, ["docstatus", "pos_invoice"]), (0, None))
		# Bill A's share still counts: 300 is back, not 500.
		self.assertEqual(self._left(paid), (300, 500))

	def test_a_payment_used_before_shares_were_recorded_comes_back_whole(self):
		paid = self._received(700, "TKOLD700")
		doc = frappe.get_doc("Mpesa C2B Payment Register", paid)
		doc.submit()
		doc.db_set("pos_invoice", "OLD-BILL")
		released = mpesa.release_for_invoice(self._bill("OLD-BILL"))
		self.assertEqual(released, [{"code": "TKOLD700", "amount": 700}])
		self.assertEqual(self._left(paid), (700, 700))

	def test_a_bill_without_m_pesa_releases_nothing(self):
		self.assertEqual(mpesa.release_for_invoice(self._bill("CASH-ONLY")), [])

	def _express(self, status, amount=650, reference=None, code="TKS77"):
		return frappe.get_doc(
			{
				"doctype": "Mpesa Express Request",
				"reference_doctype": "POS Invoice",
				"reference_name": reference or self.invoice.name,
				"amount": amount,
				"status": status,
				"transaction_id": code if status == "Completed" else None,
				"result_desc": "Request cancelled by user" if status == "Failed" else None,
			}
		).insert().name

	def test_stk_status_is_waiting_paid_or_failed(self):
		self.assertEqual(mpesa.stk_status(PROFILE, self._express("In Progress"))["status"], "waiting")
		self.assertEqual(mpesa.stk_status(PROFILE, self._express("Completed")), {"status": "paid", "amount": 650, "receipt": "TKS77"})
		self.assertEqual(mpesa.stk_status(PROFILE, self._express("Failed")), {"status": "failed", "message": "Request cancelled by user"})

	def test_a_completed_prompt_settles_only_its_own_order(self):
		done = self._express("Completed")
		payments = [{"mode_of_payment": MPESA, "amount": 650, "mpesa_requests": [done]}]
		mpesa.claim_for_invoice(self.invoice, payments)
		self.assertEqual(payments[0]["reference_no"], "TKS77")

		other_order = self._express("Completed", reference="ACC-PSINV-OTHER")
		with self.assertRaisesRegex(frappe.ValidationError, "not for this order"):
			mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": MPESA, "amount": 650, "mpesa_requests": [other_order]}])
		waiting = self._express("In Progress")
		with self.assertRaisesRegex(frappe.ValidationError, "has not been paid"):
			mpesa.claim_for_invoice(self.invoice, [{"mode_of_payment": MPESA, "amount": 650, "mpesa_requests": [waiting]}])

	def test_phone_numbers_are_normalised(self):
		for raw in ("0712 345 678", "712345678", "+254712345678", "254712345678"):
			self.assertEqual(mpesa.normalise_phone(raw), "254712345678")
		self.assertEqual(mpesa.normalise_phone("0110123456"), "254110123456")
		for bad in ("0812345678", "12345", ""):
			self.assertRaises(frappe.ValidationError, mpesa.normalise_phone, bad)

	def test_no_app_means_no_m_pesa_and_no_change(self):
		with patch.object(mpesa, "installed", return_value=False):
			self.assertEqual(mpesa.get_config(PROFILE)["enabled"], False)
			self.assertEqual(mpesa.search_received(PROFILE), [])
			payments = [{"mode_of_payment": "Cash", "amount": 100}]
			self.assertEqual(mpesa.claim_for_invoice(self.invoice, payments), [])
			self.assertEqual(payments, [{"mode_of_payment": "Cash", "amount": 100}])

	def test_waiters_cannot_use_it(self):
		with patch.object(mpesa.roles, "can_bill", return_value=False):
			self.assertRaises(frappe.PermissionError, mpesa.search_received, PROFILE)
			self.assertRaises(frappe.PermissionError, mpesa.stk_status, PROFILE, "x")

	def test_sending_a_prompt_creates_an_express_request_for_the_order(self):
		order = frappe._dict(name=self.invoice.name, rounded_total=650, grand_total=650)
		settings = frappe._dict(name="Test")

		def accepted(doc, *args, **kwargs):
			doc.db_set("checkout_request_id", "ws_CO_1")

		with patch.object(mpesa, "_draft_invoice", return_value=order), patch.object(mpesa, "_stk_settings", return_value=settings), patch(
			"frappe.model.document.Document.submit", autospec=True, side_effect=accepted
		):
			sent = mpesa.request_stk(PROFILE, order.name, "0712 345 678", 650)
			with self.assertRaisesRegex(frappe.ValidationError, "more than the bill"):
				mpesa.request_stk(PROFILE, order.name, "0712345678", 900)
		request = frappe.get_doc("Mpesa Express Request", sent["request"])
		self.assertEqual(
			(request.phone_number, request.amount, request.reference_doctype, request.reference_name, request.settings),
			("254712345678", 650, "POS Invoice", order.name, "Test"),
		)
		self.assertEqual(sent["phone"], "…678")

	def test_a_prompt_safaricom_refused_is_reported(self):
		order = frappe._dict(name=self.invoice.name, rounded_total=650, grand_total=650)
		with patch.object(mpesa, "_draft_invoice", return_value=order), patch.object(
			mpesa, "_stk_settings", return_value=frappe._dict(name="Test")
		), patch("frappe.model.document.Document.submit", autospec=True):
			with self.assertRaisesRegex(frappe.ValidationError, "did not accept"):
				mpesa.request_stk(PROFILE, order.name, "0712345678", 650)
