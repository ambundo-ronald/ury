import frappe

from frappe.query_builder.functions import Sum
from frappe.utils import get_datetime, add_to_date, flt, today

from ury.ury import roles


def _require_dashboard():
	"""The day's takings and stock: cashiers and managers, never waiters."""
	roles.require_dashboard_permission()


def seated_since(branch=None):
	"""{table: when its oldest unpaid bill was opened, and that bill's name}.

	URY Table.latest_invoice_time is a time of day with no date, so a table
	opened yesterday evening looked like it opened this evening (negative
	minutes), and one opened yesterday afternoon looked a few minutes old.
	The unpaid bills' own creation date and time are exact. A bill merged
	from other tables counts for those tables too."""
	filters = {"docstatus": 0}
	if branch:
		filters["branch"] = branch
	since = {}
	for bill in frappe.get_all(
		"POS Invoice",
		filters=filters,
		fields=["name", "restaurant_table", "custom_merged_tables", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	):
		tables = [bill.restaurant_table] + [t.strip() for t in (bill.custom_merged_tables or "").split(",")]
		for table in tables:
			if table and table not in since:
				since[table] = frappe._dict(creation=get_datetime(bill.creation), invoice=bill.name)
	return since


@frappe.whitelist(methods=["GET"])
def get_service_line(branch=None):
	_require_dashboard()
	cache_key = f"ury_dashboard_service_line:{branch}"
	cached = frappe.cache().get_value(cache_key)
	if cached:
		return cached

	table_filters = {"branch": branch} if branch else {}
	tables = frappe.get_all(
		"URY Table",
		filters=table_filters,
		fields=["name", "occupied", "latest_invoice_time", "is_take_away"],
		order_by="name",
	)

	now = get_datetime()
	since = seated_since(branch)
	result = []
	for t in tables:
		if t.is_take_away:
			continue

		if not t.occupied:
			result.append({"table": t.name, "stage": "open", "minutes": None})
			continue

		minutes = None
		seated = since.get(t.name)
		if seated:
			minutes = max(int((now - seated.creation).total_seconds() // 60), 0)

		invoice = frappe.db.sql(
			"""
			SELECT name FROM `tabPOS Invoice`
			WHERE restaurant_table = %(table)s AND docstatus = 0
			ORDER BY creation DESC LIMIT 1
			""",
			{"table": t.name},
			as_dict=True,
		)

		stage = "seated"
		if invoice:
			kot = frappe.db.sql(
				"""
				SELECT order_status FROM `tabURY KOT`
				WHERE invoice = %(invoice)s
				ORDER BY creation DESC LIMIT 1
				""",
				{"invoice": invoice[0].name},
				as_dict=True,
			)
			if kot:
				stage = "served" if kot[0].order_status == "Served" else "fired"

		if minutes is not None and minutes > 75:
			stage = "over"

		result.append({"table": t.name, "stage": stage, "minutes": minutes})

	frappe.cache().set_value(cache_key, result, expires_in_sec=15)
	return result


@frappe.whitelist(methods=["GET"])
def get_running_low(branch=None):
	_require_dashboard()
	cache_key = f"ury_dashboard_running_low:{branch}"
	cached = frappe.cache().get_value(cache_key)
	if cached:
		return cached

	warehouse = None
	if branch:
		pos_profile = frappe.db.get_value("POS Profile", {"branch": branch}, "warehouse")
		warehouse = pos_profile

	from ury.ury import business_day

	shift_start, shift_end = business_day.bounds(branch)
	hours_elapsed = max((get_datetime() - shift_start).total_seconds() / 3600, 0.5)

	sold_conditions = (
		"inv.`docstatus` = 1 AND item.`is_stock_item` = 1"
		" AND TIMESTAMP(inv.`posting_date`, inv.`posting_time`) >= %(start)s"
		" AND TIMESTAMP(inv.`posting_date`, inv.`posting_time`) < %(end)s"
	)
	sold_params = {"start": shift_start, "end": shift_end}
	if branch:
		sold_conditions += " AND inv.`branch` = %(branch)s"
		sold_params["branch"] = branch

	sold_rows = frappe.db.sql(
		f"""
		SELECT ii.`item_code` AS item_code, ii.`item_name` AS item_name, SUM(ii.`qty`) AS qty_sold
		FROM `tabPOS Invoice Item` ii
		JOIN `tabPOS Invoice` inv ON inv.`name` = ii.`parent`
		JOIN `tabItem` item ON item.`name` = ii.`item_code`
		WHERE {sold_conditions}
		GROUP BY ii.`item_code`, ii.`item_name`
		HAVING qty_sold > 0
		ORDER BY qty_sold DESC
		LIMIT 20
		""",
		sold_params,
		as_dict=True,
	)

	result = []
	for row in sold_rows:
		actual_qty = _get_actual_qty(row.item_code, warehouse)

		data_quality_issue = actual_qty < 0
		remaining = max(actual_qty, 0)

		sell_rate_per_hour = row.qty_sold / hours_elapsed
		eta_minutes = round((remaining / sell_rate_per_hour) * 60) if sell_rate_per_hour > 0 else None

		result.append({
			"item_code": row.item_code,
			"item_name": row.item_name,
			"remaining": remaining,
			"qty_sold_today": row.qty_sold,
			"eta_minutes": eta_minutes,
			"data_quality_issue": data_quality_issue,
		})

	result.sort(key=lambda r: (r["eta_minutes"] is None, r["eta_minutes"]))

	frappe.cache().set_value(cache_key, result[:6], expires_in_sec=60)
	return result[:6]


def _get_actual_qty(item_code, warehouse=None):
	# Frappe v16 rejects SQL function strings like "sum(actual_qty)" in get_value fields
	Bin = frappe.qb.DocType("Bin")
	query = frappe.qb.from_(Bin).select(Sum(Bin.actual_qty)).where(Bin.item_code == item_code)
	if warehouse:
		query = query.where(Bin.warehouse == warehouse)
	return flt(query.run()[0][0])
