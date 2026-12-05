"""The restaurant's day, which may run past midnight.

URY Report Settings (per branch): with "Extended Hours" on, "No Of Hours" is
the hour a new day starts, e.g. 3 for 3 AM. Sales at 1 AM then belong to
the day before, the dashboard's "today" runs 3 AM to 3 AM, the day report
covers the same hours, and a cashier session opened in the evening keeps
working past midnight until 3 AM. Without it, the day is midnight to midnight.
"""

import frappe
from frappe.utils import add_days, cint, get_datetime, getdate, now_datetime

MAX_HOUR = 12  # a day starting after noon is a setup mistake, not a late night


def start_hour(branch=None):
	"""The hour a new day starts (0 = midnight)."""
	if not branch:
		return 0
	settings = frappe.db.get_value(
		"URY Report Settings", {"branch": branch}, ["extended_hours", "hours"], as_dict=True
	)
	if not settings or not cint(settings.extended_hours):
		return 0
	hour = cint(settings.hours)
	return hour if 0 < hour <= MAX_HOUR else 0


def date_of(moment, branch=None):
	"""The business date a moment belongs to: 1 AM on the 5th is the 4th when the day starts at 3."""
	moment = get_datetime(moment)
	return getdate(moment if moment.hour >= start_hour(branch) else add_days(moment, -1))


def bounds(branch=None, day=None):
	"""(start, end) of a business day: today's by default."""
	day = getdate(day) if day else date_of(now_datetime(), branch)
	start = get_datetime(f"{day} {start_hour(branch):02d}:00:00")
	return start, add_days(start, 1)


def branch_of_profile(pos_profile):
	return frappe.db.get_value("POS Profile", pos_profile, "branch") if pos_profile else None


def session_is_current(period_start_date, pos_profile):
	"""A till opened during today's business day (so it may still take orders)."""
	branch = branch_of_profile(pos_profile)
	return date_of(period_start_date, branch) == date_of(now_datetime(), branch)
