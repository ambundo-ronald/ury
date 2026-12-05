"""POS Invoice with the restaurant's day (ury.ury.business_day).

ERPNext 16 refuses every order and payment once the open till was opened on
an earlier calendar date, so a cashier working past midnight is stopped at
12 AM. Here a till opened during today's business day (from 3 AM when the
day starts at 3) keeps working until the next day starts. Everything else is
ERPNext's check unchanged.
"""

import frappe
from frappe import _
from erpnext.accounts.doctype.pos_invoice.pos_invoice import POSInvoice


class URYPOSInvoice(POSInvoice):
	def validate_pos_opening_entry(self):
		from ury.ury import business_day

		opening_entries = frappe.get_all(
			"POS Opening Entry",
			fields=["name", "period_start_date"],
			filters={"pos_profile": self.pos_profile, "status": "Open"},
			order_by="period_start_date desc",
		)
		if not opening_entries:
			frappe.throw(
				title=_("POS Opening Entry Missing"),
				msg=_("No open POS Opening Entry found for POS Profile {0}.").format(frappe.bold(self.pos_profile)),
			)
		if len(opening_entries) > 1:
			frappe.throw(
				title=_("Multiple POS Opening Entry"),
				msg=_(
					"POS Profile - {0} has multiple open POS Opening Entries. Please close or cancel the existing entries before proceeding."
				).format(self.pos_profile),
			)
		if not business_day.session_is_current(opening_entries[0].period_start_date, self.pos_profile):
			frappe.throw(
				title=_("Outdated POS Opening Entry"),
				msg=_(
					"POS Opening Entry - {0} is outdated. Please close the POS and create a new POS Opening Entry."
				).format(opening_entries[0].name),
			)
