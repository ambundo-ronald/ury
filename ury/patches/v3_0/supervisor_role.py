"""URY Supervisor: a manager inside the POS only, signing in with a PIN.

Creates the role (no Desk) and gives it the waiter's and cashier's document
permissions (ury.ury.supervisor_permissions).
"""

from ury.ury import supervisor_permissions


def execute():
	supervisor_permissions.apply()
