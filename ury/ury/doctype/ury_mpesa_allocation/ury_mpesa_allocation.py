from frappe.model.document import Document


class URYMpesaAllocation(Document):
	"""How much of one received M-Pesa payment one bill used (ury.ury.payments.mpesa).

	A payment can be shared by several bills: it stays unused until these
	add up to its amount."""
