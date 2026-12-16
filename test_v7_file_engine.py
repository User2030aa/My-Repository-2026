import hashlib
import tempfile
import unittest
from pathlib import Path
from v7_file_engine import inventory, csv_reference
from v7_verification import reconcile

class FileEngineTests(unittest.TestCase):
    def test_inventory_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "sample.csv"
            data = b"amount,vat\n100,15\n200,30\n"
            p.write_bytes(data)
            self.assertEqual(inventory(p, 3)["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(inventory(p)["bytes"], len(data))
            ref = csv_reference(p, ["amount", "vat"])
            self.assertEqual(ref["rows"], 2)
            self.assertEqual(ref["totals"], {"amount":"300", "vat":"45"})
            self.assertTrue(reconcile(ref["totals"], ref["totals"], ref["totals"])["passed"])
    def test_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "bad.csv"
            p.write_text("amount\nNaN\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                csv_reference(p, ["amount"])

if __name__ == "__main__":
    unittest.main()
