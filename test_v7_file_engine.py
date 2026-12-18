import hashlib
import io
import csv
import tempfile
import unittest
from pathlib import Path
from v7_file_engine import inventory, csv_reference, stream_summary
from v7_verification import reconcile

class FileEngineTests(unittest.TestCase):
    def test_stream_bounded_text_and_table(self):
        raw="أهلاً\r\nworld\rnext".encode()
        result=stream_summary(io.BytesIO(raw),"txt")
        self.assertEqual(result["analysis"]["lines"],3)
        self.assertEqual(result["analysis"]["words"],3)
        self.assertEqual(result["sha256"],hashlib.sha256(raw).hexdigest())
        table=stream_summary(io.BytesIO(b"amount\tvat\n100\t15\n200\t30\n"),"tsv")
        self.assertEqual(table["analysis"]["numeric_columns"][0]["sum"],"300")
        # A quoted field may span physical lines; it is one logical record.
        multiline=stream_summary(io.BytesIO(b'a,b\n"x\ny",1\n'),"csv")
        self.assertEqual(multiline["analysis"]["rows"],2)
        self.assertEqual(multiline["analysis"]["columns"],2)
        # An unterminated quote, a ragged row and an overlong record still fail.
        for bad in (b'a,b\n"x\ny,1\n',b'a,b\n1\n',b'x\n'+b'a'*65537):
            with self.assertRaises((ValueError,csv.Error)):
                stream_summary(io.BytesIO(bad),"csv")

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
