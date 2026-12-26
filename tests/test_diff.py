import unittest

from kiloflop.diff import function_pairs


class FunctionPairsTest(unittest.TestCase):
    def test_a_side_without_symbols(self):
        """objdiff leaves the list out when the original's part of the source holds nothing."""
        added = {"name": "hen_feed", "kind": "SYMBOL_FUNCTION", "size": "4"}
        self.assertEqual(function_pairs({"left": {}, "right": {"symbols": [added]}}), [(None, added)])


if __name__ == "__main__":
    unittest.main()
