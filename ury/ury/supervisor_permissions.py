"""Document permissions for URY Supervisor: what a waiter and a cashier may do.

A supervisor is a manager inside the POS only (see ury.ury.roles). Their
manager-level POS powers are role checks in URY's code; the documents they
touch are the ones waiters and cashiers touch, so the role gets the union of
the Waiter (URY Captain) and Cashier (URY Cashier) permissions on every
DocType and nothing of the Manager's back office (accounts, purchasing,
stock, users, roles, setup).
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

ROLE = "URY Supervisor"
SOURCE_ROLES = ("URY Captain", "URY Cashier")
PERMISSION_KEYS = (
	"select", "read", "write", "create", "delete", "submit", "cancel", "amend",
	"print", "email", "report", "import", "export", "share",
)


def ensure_role():
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0}).insert(ignore_permissions=True)
	else:
		frappe.db.set_value("Role", ROLE, "desk_access", 0, update_modified=False)


def _permissions(doctype):
	"""The waiter's and cashier's rules on a DocType, read from the database:
	during a patch `frappe.get_meta` leaves out custom permissions, and ERPNext
	DocTypes keep URY's rules only there. Custom rules replace standard ones."""
	table = "Custom DocPerm" if frappe.db.exists("Custom DocPerm", {"parent": doctype}) else "DocPerm"
	return frappe.get_all(
		table,
		filters={"parent": doctype, "role": ["in", SOURCE_ROLES]},
		fields=["permlevel", *PERMISSION_KEYS],
		limit_page_length=0,
	)


def apply():
	ensure_role()
	doctypes = set()
	for table in ("DocPerm", "Custom DocPerm"):
		doctypes.update(
			frappe.get_all(
				table, filters={"role": ["in", SOURCE_ROLES]}, pluck="parent", distinct=True, limit_page_length=0
			)
		)

	for doctype in sorted(doctypes):
		if not frappe.db.exists("DocType", doctype):
			continue
		by_level = {}
		for perm in _permissions(doctype):
			wanted = by_level.setdefault(perm.permlevel or 0, set())
			wanted.update(key for key in PERMISSION_KEYS if perm.get(key))
		for permlevel, wanted in by_level.items():
			if not wanted:
				continue
			add_permission(doctype, ROLE, permlevel)
			for key in wanted:
				update_permission_property(doctype, ROLE, permlevel, key, 1, validate=False)
	frappe.clear_cache()
