import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from v7_transfer import append_chunk, resume_offset, verify_transfer, verify_replayed_chunk

def sha(data):
    return hashlib.sha256(data).hexdigest()

class TransferTests(unittest.TestCase):
    def test_failed_sync_rolls_back(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"payload"
            append_chunk(p,0,b"abc",sha(b"abc"))
            with patch("v7_transfer.os.fsync",side_effect=[OSError("simulated sync failure"),None]):
                with self.assertRaises(OSError):
                    append_chunk(p,3,b"def",sha(b"def"))
            self.assertEqual(p.read_bytes(),b"abc")
            self.assertEqual(append_chunk(p,3,b"def",sha(b"def")),6)
            self.assertTrue(verify_transfer(p,6,sha(b"abcdef")))

    def test_replay_validation(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"payload"
            append_chunk(p,0,b"abc",sha(b"abc"))
            self.assertEqual(verify_replayed_chunk(p,0,b"abc",sha(b"abc"),3),3)
            for offset,data,digest,committed in [(0,b"abd",sha(b"abd"),3),(2,b"cd",sha(b"cd"),3),(0,b"abc","bad",3),(0,b"abc",sha(b"abc"),4)]:
                with self.assertRaises(ValueError):
                    verify_replayed_chunk(p,offset,data,digest,committed)
            self.assertEqual(p.read_bytes(),b"abc")

    def test_resume_and_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"payload"
            self.assertEqual(resume_offset(p),0)
            self.assertEqual(append_chunk(p,0,b"abc",sha(b"abc")),3)
            self.assertEqual(resume_offset(p),3)
            self.assertEqual(append_chunk(p,3,b"def",sha(b"def")),6)
            self.assertTrue(verify_transfer(p,6,sha(b"abcdef")))
            self.assertFalse(verify_transfer(p,5,sha(b"abcdef")))
            self.assertFalse(verify_transfer(p,6,sha(b"xxxxxx")))

    def test_reject_invalid_chunks(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"payload"
            append_chunk(p,0,b"a",sha(b"a"))
            for offset,data,digest in [(0,b"b",sha(b"b")),(1,b"b","bad"),(1,b"",sha(b""))]:
                with self.assertRaises(ValueError):
                    append_chunk(p,offset,data,digest)
            with self.assertRaises(ValueError):
                append_chunk(p,1,b"bc",sha(b"bc"),max_chunk=1)
            self.assertEqual(p.read_bytes(),b"a")

if __name__=="__main__":
    unittest.main()
