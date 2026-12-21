"""Switching POS Profile: supervisors and managers on more than one.

Each POS Profile belongs to one branch, and the POS works in the branch of
the signed-in user (ury.ury_pos.api.getBranch). A supervisor or manager who
is on two or more POS Profiles that tick "Supervisors and Managers Can
Switch POS Profile" may pick which one they work in from the POS header.

The pick belongs to this sign-in (the session), so the same person signed in
on two screens can work in a different profile on each. Signing out, or
losing the right (taken off the profile, the setting unticked, demoted),
falls back to the user's usual branch.
"""

import frappe
from frappe import _

from ury.ury import roles

SETTING = "custom_allow_profile_switch"
EXPIRES = 24 * 60 * 60


def _key():
	return f"ury_active_pos_profile:{frappe.session.sid}"


def switchable_profiles(user=None):
	"""The POS Profiles this user may switch between: none unless there are two or more."""
	user = user or frappe.session.user
	if user == "Guest" or not roles.is_manager(user=user):
		return []
	if not frappe.get_meta("POS Profile").has_field(SETTING):
		return []
	names = set(
		frappe.get_all("POS Profile User", filters={"user": user, "parenttype": "POS Profile"}, pluck="parent")
	)
	if len(names) < 2:
		return []
	rows = frappe.get_all(
		"POS Profile",
		filters={"name": ["in", list(names)], "disabled": 0, SETTING: 1, "branch": ["is", "set"]},
		fields=["name", "branch"],
		order_by="name asc",
	)
	# The POS finds a profile by its branch: one profile per branch.
	seen, profiles = set(), []
	for row in rows:
		if row.branch not in seen:
			seen.add(row.branch)
			profiles.append(row)
	return profiles if len(profiles) >= 2 else []


def active():
	"""The profile picked in this sign-in, while the user may still switch to it; else None."""
	sid = getattr(frappe.session, "sid", None)
	if not sid or frappe.session.user == "Guest":
		return None
	name = frappe.cache.get_value(_key())
	if not name:
		return None
	for profile in switchable_profiles():
		if profile.name == name:
			return profile
	frappe.cache.delete_value(_key())
	return None


@frappe.whitelist()
def get_options():
	"""For the POS header: the profiles to switch between (empty = no switcher)."""
	return {"profiles": [p.name for p in switchable_profiles()]}


@frappe.whitelist(methods=["POST"])
def switch(pos_profile):
	allowed = {p.name: p for p in switchable_profiles()}
	if pos_profile not in allowed:
		frappe.throw(_("You can't switch to POS Profile {0}.").format(pos_profile), frappe.PermissionError)
	frappe.cache.set_value(_key(), pos_profile, expires_in_sec=EXPIRES)
	return {"pos_profile": pos_profile, "branch": allowed[pos_profile].branch}
