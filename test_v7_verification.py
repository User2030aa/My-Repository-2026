import unittest
from v7_verification import reconcile, sum_amounts

class VerificationTests(unittest.TestCase):
    def test_decimal_sum(self):
        self.assertEqual(sum_amounts(["0.1", "0.2"]), "0.3")
    def test_match(self):
        self.assertTrue(reconcile({"vat":"45"}, {"vat":"45.00"}, {"vat":"45"})["passed"])
    def test_shared_error(self):
        self.assertFalse(reconcile({"vat":44}, {"vat":44}, {"vat":45})["passed"])
    def test_missing(self):
        self.assertFalse(reconcile({}, {"vat":45}, {"vat":45})["passed"])
    def test_nonfinite(self):
        with self.assertRaises(ValueError):
            sum_amounts(["NaN"])
    def test_empty(self):
        self.assertFalse(reconcile({}, {}, {})["passed"])

if __name__ == "__main__":
    unittest.main()
