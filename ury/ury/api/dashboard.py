"""Data for the /ury admin dashboard (managers and admins).

The figures are the POS dashboard's (ury_dashboard), so both always agree:
today's business day, paid bills, for the chosen branch or all branches.
"""

import frappe
from frappe.utils import flt

from ury.ury import roles

# The records the /ury admin pages list (Menu, Branch, Rooms, Tables,
# Production Units, Users). Nothing else is served here.
MODULE_DOCTYPES = {
	"Branch",
	"Item",
	"Item Group",
	"URY Menu",
	"URY Menu Course",
	"URY Production Unit",
	"URY Room",
	"URY Table",
	"User",
}
USER_FIELDS = ["name", "email", "first_name", "last_name", "full_name", "enabled", "user_type", "last_login"]


def _branch(branch):
	return None if not branch or branch == "all" else branch


@frappe.whitelist()
def get_dashboard_summary(branch=None):
	roles.require_manager()
	from ury.ury.api.ury_dashboard import _business_day_bounds, get_dashboard_stats

	branch = _branch(branch)
	stats = get_dashboard_stats(branch)
	start, end = _business_day_bounds(branch)

	open_filters = {"docstatus": 0, "creation": ["between", [start, end]]}
	session_filters = {"status": "Open", "docstatus": 1}
	menu_filters = {"enabled": 1}
	if branch:
		open_filters["branch"] = branch
		session_filters["branch"] = branch
		menu_filters["branch"] = branch
	menus = frappe.get_all("URY Menu", filters=menu_filters, pluck="name")

	return {
		"today_sales": flt(stats.get("todays_sales")),
		"today_orders": stats.get("orders_today") or 0,
		"avg_order_value": flt(stats.get("avg_order_value")),
		"occupied_tables": stats.get("active_tables") or 0,
		"total_tables": stats.get("total_tables") or 0,
		# Orders taken today and not paid yet (the kitchen at most restaurants
		# works from printed tickets, so "not served" can't be known).
		"pending_kitchen_orders": frappe.db.count("POS Invoice", open_filters),
		"active_cashiers": len(set(frappe.get_all("POS Opening Entry", filters=session_filters, pluck="user"))),
		"total_menu_items": frappe.db.count("URY Menu Item", {"parent": ["in", menus or [""]], "disabled": 0}),
	}


@frappe.whitelist()
def get_dashboard_charts(branch=None):
	roles.require_manager()
	return {
		"sales_trend": [],
		"hourly_sales": [],
		"payment_methods": [],
		"order_types": [],
		"top_items": [],
		"revenue_by_branch": [],
		"sales_by_course": [],
	}


@frappe.whitelist()
def get_recent_transactions(branch=None, limit=10):
	roles.require_manager()
	filters = {"docstatus": ["in", [0, 1]]}
	branch = _branch(branch)
	if branch:
		filters["branch"] = branch
	invoices = frappe.get_all(
		"POS Invoice",
		filters=filters,
		fields=[
			"name", "customer", "posting_date", "posting_time", "grand_total", "rounded_total",
			"status", "docstatus", "order_type", "restaurant_table", "cashier",
		],
		order_by="creation desc",
		limit=min(int(limit or 10), 50),
	)
	for inv in invoices:
		inv["grand_total"] = inv.rounded_total or inv.grand_total
		if not inv.get("status"):
			inv["status"] = "Draft" if inv.docstatus == 0 else "Paid"
		if not inv.get("order_type"):
			inv["order_type"] = "Dine In"
	return invoices


@frappe.whitelist()
def get_module_records(doctype, branch=None):
	roles.require_manager()
	if doctype not in MODULE_DOCTYPES or not frappe.db.exists("DocType", doctype):
		frappe.throw(frappe._("Not available here."), frappe.PermissionError)

	filters = {}
	branch = _branch(branch)
	meta = frappe.get_meta(doctype)
	if branch:
		if meta.has_field("branch"):
			filters["branch"] = branch
		elif meta.has_field("custom_branch"):
			filters["custom_branch"] = branch

	fields = USER_FIELDS if doctype == "User" else ["*"]
	records = frappe.get_list(doctype, filters=filters, fields=fields, limit_page_length=0)
	if doctype == "User":
		for r in records:
			r["roles"] = frappe.get_all("Has Role", filters={"parent": r.name, "parenttype": "User"}, fields=["role"])
	return records
