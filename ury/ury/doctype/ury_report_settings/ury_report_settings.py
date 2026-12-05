# Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import re

import frappe
from frappe.model.document import Document

class URYReportSettings(Document):
	def validate(self):
		if self.extended_hours ==1 and self.hours == 0:
			frappe.throw(msg=('Value cannot be zero for URY Report Settings: <strong>No Of Hours<strong>'), title=("Zero Value"))
		self.validate_daily_report()

	def validate_daily_report(self):
		from frappe.utils import add_days, getdate, now_datetime

		from ury.ury.daily_report import recipients

		if not self.get("daily_report_enabled"):
			return
		listed = [e for e in re.split(r"[\s,;]+", self.daily_report_recipients or "") if e]
		valid = recipients(self.daily_report_recipients)
		wrong = [e for e in listed if e not in valid]
		if wrong:
			frappe.throw(frappe._("Not an email address: {0}").format(", ".join(wrong)))
		if not valid:
			frappe.throw(frappe._("Add at least one email address to send the day report to."))
		# Just turned on: the first report is for today, sent once today is over.
		if not self.daily_report_last_sent:
			from ury.ury.daily_report import _last_finished_day

			self.daily_report_last_sent = _last_finished_day(self.branch)
