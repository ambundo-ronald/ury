"""Who may do what in URY, in one place.

URY's roles nest: each level can do everything the level below can.

    Waiter  (URY Captain)  take orders on their own tables, print the bill
    Cashier (URY Cashier)  + take payment, open and close the till,
                             transfer tables and see every table
    Manager (URY Manager)  + cancel orders and remove sent items without
                             approval, reports, staff and PINs
    Admin   (URY Admin)    + setup and accounting in the Desk

    Supervisor (URY Supervisor) is a manager inside the POS only: everything
    a manager does at the POS (approvals with their PIN, cancelling, removing
    sent items, payment, shifts, tables), signing in at a station with a PIN
    like a waiter. No Desk, no reports, no staff, no setup: those check
    `is_back_office_manager`, which a supervisor is not.

The POS Profile's role tables can grant a capability to extra roles
("Allowed for Billing", "Transfer Role Permissions"), but never take one
away from a level that already has it. "Restricted for Table Order" still
restricts.

Use these helpers instead of comparing role names, so the POS screens
(via pos_capabilities) and the server checks always agree.
"""

import frappe

WAITER = 1
CASHIER = 2
MANAGER = 3
ADMIN = 4

ROLE_LEVELS = {
	"URY Captain": WAITER,
	"URY Cashier": CASHIER,
	"URY Supervisor": MANAGER,  # a manager inside the POS only
	"URY Manager": MANAGER,
	"URY Admin": ADMIN,
	"System Manager": ADMIN,
}

# How each URY role is shown to people.
ROLE_LABELS = {
	"URY Captain": "Waiter",
	"URY Cashier": "Cashier",
	"URY Supervisor": "Supervisor",
	"URY Manager": "Manager",
	"URY Admin": "Admin",
}


def _roles(user_roles=None, user=None):
	if user_roles is not None:
		return set(user_roles)
	return set(frappe.get_roles(user))


def level(user_roles=None, user=None) -> int:
	"""Highest URY level among the roles; 0 for none."""
	if (user or frappe.session.user) == "Administrator" and user_roles is None:
		return ADMIN
	return max((ROLE_LEVELS.get(role, 0) for role in _roles(user_roles, user)), default=0)


def _granted_by_profile(roles, rows) -> bool:
	return any(row.role in roles for row in (rows or []))


def can_bill(user_roles=None, pos_profile=None, user=None) -> bool:
	"""Take payment and settle bills."""
	roles = _roles(user_roles, user)
	return level(user_roles, user) >= CASHIER or _granted_by_profile(
		roles, pos_profile and pos_profile.get("role_allowed_for_billing")
	)


def can_manage_tables(user_roles=None, pos_profile=None, user=None) -> bool:
	"""Transfer tables and orders between waiters, and see every table."""
	roles = _roles(user_roles, user)
	return level(user_roles, user) >= CASHIER or _granted_by_profile(
		roles, pos_profile and pos_profile.get("transfer_role_permissions")
	)


def require_table_management(pos_profile=None, message=None):
	"""Merging tables or bills: not for waiters (see can_manage_tables)."""
	if isinstance(pos_profile, str):
		pos_profile = frappe.get_cached_doc("POS Profile", pos_profile)
	if not can_manage_tables(pos_profile=pos_profile):
		frappe.throw(
			message or frappe._("Only a cashier or manager can merge tables or bills."), frappe.PermissionError
		)


def is_restricted_from_table_orders(user_roles=None, pos_profile=None, user=None) -> bool:
	return _granted_by_profile(
		_roles(user_roles, user), pos_profile and pos_profile.get("role_restricted_for_table_order")
	)


SUPERVISOR_ROLE = "URY Supervisor"


def is_manager(user_roles=None, user=None) -> bool:
	"""Manager powers at the POS: managers, admins and supervisors."""
	return level(user_roles, user) >= MANAGER


def is_back_office_manager(user_roles=None, user=None) -> bool:
	"""Managers and admins, not supervisors: reports, staff, setup, the Desk."""
	if (user or frappe.session.user) == "Administrator" and user_roles is None:
		return True
	roles = _roles(user_roles, user) - {SUPERVISOR_ROLE}
	return max((ROLE_LEVELS.get(role, 0) for role in roles), default=0) >= MANAGER


def is_admin(user_roles=None, user=None) -> bool:
	return level(user_roles, user) >= ADMIN


def require_manager(message=None):
	"""Back-office work (staff, setup): managers and admins, not supervisors."""
	if not is_back_office_manager():
		frappe.throw(message or "Only a manager can do this.", frappe.PermissionError)


def assignable_roles(user=None) -> list[str]:
	"""URY roles this user may give to staff: managers hand out Waiter,
	Cashier, Supervisor and Manager; only an admin hands out Admin. A
	supervisor hands out nothing."""
	if not is_back_office_manager(user=user):
		return []
	if level(user=user) >= ADMIN:
		return ["URY Captain", "URY Cashier", "URY Supervisor", "URY Manager", "URY Admin"]
	return ["URY Captain", "URY Cashier", "URY Supervisor", "URY Manager"]


def check_can_assign(role, user=None):
	if role not in assignable_roles(user):
		frappe.throw(
			frappe._("You are not allowed to give the role {0}.").format(role), frappe.PermissionError
		)


def can_settle_payment(pos_profile=None, user=None) -> bool:
	"""Take payment on an order: cashiers and above (or a role the POS Profile allows to bill)."""
	return can_bill(_roles(None, user), pos_profile) or level(None, user) >= CASHIER


def require_payment_permission(pos_profile=None):
	if not can_settle_payment(pos_profile):
		frappe.throw(frappe._("Only a cashier or manager can take payment."), frappe.PermissionError)


def can_view_dashboard(user=None) -> bool:
	"""The POS dashboard shows the day's takings: cashiers and above."""
	return level(None, user) >= CASHIER


def require_dashboard_permission():
	if not can_view_dashboard():
		frappe.throw(frappe._("Only a cashier or manager can see the dashboard."), frappe.PermissionError)


def is_cashier_only(user=None) -> bool:
	"""A cashier who is not a manager: they settle bills, they don't take or print them."""
	return level(None, user) == CASHIER


# Splitting and merging bills: cashiers and managers (and admins), not
# supervisors or waiters.
BILL_SPLIT_MERGE_ROLES = {"URY Cashier", "URY Manager", "URY Admin", "System Manager"}


SUPERVISORS_SPLIT_MERGE = "custom_supervisors_split_merge_bills"


def can_split_merge_bills(user=None, pos_profile=None) -> bool:
	"""Cashiers and managers; supervisors too when the POS Profile allows it."""
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	user_roles = _roles(None, user)
	if BILL_SPLIT_MERGE_ROLES & user_roles:
		return True
	if SUPERVISOR_ROLE in user_roles and pos_profile:
		if isinstance(pos_profile, str):
			return bool(frappe.db.get_value("POS Profile", pos_profile, SUPERVISORS_SPLIT_MERGE))
		return bool(pos_profile.get(SUPERVISORS_SPLIT_MERGE))
	return False


def require_bill_split_merge(pos_profile=None):
	if not can_split_merge_bills(pos_profile=pos_profile):
		frappe.throw(frappe._("Only a cashier or manager can split or merge bills."), frappe.PermissionError)


def sees_all_orders(user=None) -> bool:
	"""Waiters see only their own orders; cashiers and above see everyone's."""
	return level(None, user) >= CASHIER


def can_add_table_bill(first_waiter, user=None) -> bool:
	"""Another bill on an occupied table: only the waiter who took the table
	(its first unpaid bill), or a manager or supervisor."""
	user = user or frappe.session.user
	return (first_waiter and user == first_waiter) or is_manager(user=user)


def can_take_orders(user=None) -> bool:
	"""The menu and new or changed orders: waiters, managers and admins, not cashiers."""
	return not is_cashier_only(user)


def require_order_taking():
	if not can_take_orders():
		frappe.throw(frappe._("Cashiers don't take orders. Ask a waiter or a manager."), frappe.PermissionError)


def can_print_bill(user=None) -> bool:
	"""Printing an unpaid bill: waiters, managers and admins, not cashiers."""
	return not is_cashier_only(user)


def require_bill_printing(doctype, name):
	"""Refuse a cashier printing an unpaid bill; a paid invoice's receipt may still print."""
	if can_print_bill() or doctype != "POS Invoice":
		return
	if frappe.db.get_value(doctype, name, "docstatus") == 0:
		frappe.throw(frappe._("Cashiers don't print bills. The waiter prints the bill."), frappe.PermissionError)


def pos_capabilities(pos_profile=None, user=None) -> dict:
	"""What the POS should offer this user. Server checks use the same rules."""
	from ury.ury import waiter_credit

	roles = _roles(None, user)
	user_level = level(None, user)
	billing = can_settle_payment(pos_profile, user)
	return {
		"level": user_level,
		"role_label": next(
			(ROLE_LABELS[r] for r in sorted(ROLE_LABELS, key=ROLE_LEVELS.get, reverse=True) if r in roles),
			None,
		),
		"canTakeTableOrders": not is_restricted_from_table_orders(roles, pos_profile),
		"canAccessOtherCaptainsTables": can_manage_tables(roles, pos_profile) or billing,
		"canTransferCaptain": can_manage_tables(roles, pos_profile),
		# Merging and unmerging tables, merging bills: not for waiters.
		"canMergeTables": can_manage_tables(roles, pos_profile),
		"canSettlePayment": billing,
		"canViewDashboard": user_level >= CASHIER,
		"canApplyDiscount": billing,
		"canOpenPOS": user_level >= CASHIER,
		"canClosePOS": user_level >= CASHIER,
		# Cashiers can request these; a manager approves (see order approvals).
		"canCancelOrder": billing,
		"cancelNeedsApproval": user_level < MANAGER,
		# Removing items already sent to the kitchen: always possible, with a
		# manager's approval PIN below manager (see ury.ury.approvals).
		"canRemoveSentItems": True,
		"removeNeedsApproval": user_level < MANAGER,
		"isManager": user_level >= MANAGER,
		# /ury and the Desk: managers and admins, not supervisors.
		"hasBackOffice": is_back_office_manager(user=user),
		# POS Profile setting: waiters may add items to each other's tables.
		"canAddToOtherTables": waiter_credit.can_add_to_others(pos_profile, user),
		"canTakeOrders": user_level != CASHIER,
		"canPrintBills": user_level != CASHIER,
		"canSplitMergeBills": can_split_merge_bills(user, pos_profile),
	}
