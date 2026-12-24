from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ury.ury import closing_status

ERROR = "Valuation Rate for the Item <a href='x'>Pizza box</a>, is required"


def _doc(status="Failed", user=None, error=ERROR):
	doc = MagicMock()
	doc.name = "POS-CLO-TEST-1"
	doc.status = status
	doc.docstatus = 1
	doc.user = user or frappe.session.user
	doc.pos_opening_entry = "POS-OPE-TEST-1"
	doc.error_message = error
	return doc


class TestClosingStatus(FrappeTestCase):
	@patch("frappe.get_doc")
	def test_failed_close_reports_its_error(self, get_doc):
		get_doc.return_value = _doc()
		state = closing_status.get_closing_status("POS-CLO-TEST-1")
		self.assertEqual(state["status"], "Failed")
		self.assertEqual(state["error_message"], ERROR)

	@patch("frappe.get_doc")
	def test_submitted_close_has_no_error(self, get_doc):
		get_doc.return_value = _doc(status="Submitted", error="old message")
		self.assertEqual(closing_status.get_closing_status("POS-CLO-TEST-1")["error_message"], "")

	@patch("ury.ury.roles.is_manager", return_value=False)
	@patch("frappe.get_doc")
	def test_someone_elses_close_needs_read_permission(self, get_doc, _manager):
		doc = _doc(user="someone.else@example.com")
		doc.check_permission.side_effect = frappe.PermissionError
		get_doc.return_value = doc
		with self.assertRaises(frappe.PermissionError):
			closing_status.get_closing_status("POS-CLO-TEST-1")

	@patch("frappe.get_doc")
	@patch("frappe.get_all", return_value=[SimpleNamespace(name="POS-CLO-TEST-1", status="Failed")])
	@patch("frappe.db.get_value", return_value="Open")
	def test_open_session_shows_its_failed_close(self, _status, _rows, get_doc):
		get_doc.return_value = _doc()
		self.assertEqual(closing_status.unfinished_close("POS-OPE-TEST-1")["name"], "POS-CLO-TEST-1")

	@patch("frappe.get_all", return_value=[SimpleNamespace(name="POS-CLO-TEST-2", status="Submitted")])
	@patch("frappe.db.get_value", return_value="Open")
	def test_latest_close_succeeded_means_nothing_to_show(self, _status, _rows):
		self.assertIsNone(closing_status.unfinished_close("POS-OPE-TEST-1"))

	@patch("frappe.get_all")
	@patch("frappe.db.get_value", return_value="Closed")
	def test_closed_session_has_nothing_to_show(self, _status, rows):
		self.assertIsNone(closing_status.unfinished_close("POS-OPE-TEST-1"))
		rows.assert_not_called()

	@patch("frappe.get_doc")
	def test_retry_runs_the_same_entry_again(self, get_doc):
		doc = _doc()

		def retry():
			doc.status = "Queued"

		doc.retry.side_effect = retry
		get_doc.return_value = doc
		state = closing_status.retry_close("POS-CLO-TEST-1")
		doc.retry.assert_called_once()
		self.assertEqual(state["status"], "Queued")

	@patch("frappe.db.commit")
	@patch("frappe.db.rollback")
	@patch("frappe.get_doc")
	def test_retry_that_fails_again_returns_the_failure(self, get_doc, _rollback, _commit):
		doc = _doc()
		doc.retry.side_effect = frappe.ValidationError("still no valuation rate")
		get_doc.return_value = doc
		state = closing_status.retry_close("POS-CLO-TEST-1")
		self.assertEqual(state["status"], "Failed")
		self.assertEqual(state["error_message"], ERROR)

	@patch("frappe.get_doc")
	def test_only_a_failed_close_can_be_retried(self, get_doc):
		get_doc.return_value = _doc(status="Submitted")
		with self.assertRaises(frappe.ValidationError):
			closing_status.retry_close("POS-CLO-TEST-1")

	@patch("ury.ury.roles.is_manager", return_value=False)
	@patch("frappe.get_doc")
	def test_another_cashier_cannot_retry(self, get_doc, _manager):
		get_doc.return_value = _doc(user="someone.else@example.com")
		with self.assertRaises(frappe.PermissionError):
			closing_status.retry_close("POS-CLO-TEST-1")
