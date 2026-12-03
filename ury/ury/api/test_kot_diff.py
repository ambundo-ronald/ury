"""What the kitchen is told when an order changes (ury_kot_generate.compare_two_array)."""

import unittest

from ury.ury.api.ury_kot_generate import compare_two_array


def lines(*rows):
	return [{"item_code": code, "item_name": code, "qty": qty, "comments": note} for code, qty, note in rows]


def changes(now, before):
	return {(r["item_code"], r["qty"]) for r in compare_two_array(lines(*now), lines(*before))}


class TestKotDiff(unittest.TestCase):
	def test_same_item_ordered_again_on_a_second_line_is_more_not_a_cancellation(self):
		# Order #76: Fries x3, then one more Fries on its own line.
		self.assertEqual(
			changes([("Fries", 3, ""), ("Nuggets", 1, ""), ("Fries", 1, "")], [("Fries", 3, ""), ("Nuggets", 1, "")]),
			{("Fries", 1)},
		)

	def test_reduced_and_removed_items_are_cancellations(self):
		self.assertEqual(
			changes([("Fries", 1, "")], [("Fries", 3, ""), ("Soda", 2, "")]),
			{("Fries", -2), ("Soda", -2)},
		)

	def test_unchanged_order_sends_nothing(self):
		self.assertEqual(changes([("Fries", 2, ""), ("Fries", 1, "")], [("Fries", 3, "")]), set())

	def test_new_item_keeps_its_note(self):
		result = compare_two_array(lines(("Tea", 1, "no sugar")), lines())
		self.assertEqual(result[0]["comments"], "no sugar")


if __name__ == "__main__":
	unittest.main()
