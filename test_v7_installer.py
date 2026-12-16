"""Installation checks run on actual Windows CI and on local Linux."""
import tempfile
import unittest
from pathlib import Path
from install_v7_local import install, check_files, FILES

class InstallerTests(unittest.TestCase):
    def test_fresh_install_idempotent_and_preserves_existing(self):
        source=Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"AskClaude7"/"fixture"
            self.assertEqual(install(source,target),target)
            self.assertTrue(check_files(source,target))
            self.assertEqual(install(source,target),target)
            self.assertEqual(set(p.name for p in target.iterdir()),set(FILES))
            (target/"V7_LOCAL_SETUP.md").write_text("local change",encoding="utf-8")
            with self.assertRaises(ValueError):install(source,target)
            self.assertEqual((target/"V7_LOCAL_SETUP.md").read_text(encoding="utf-8"),"local change")
            self.assertFalse(any(p.name.startswith(".ask-claude7-") for p in target.parent.iterdir()))

if __name__=="__main__":unittest.main()
