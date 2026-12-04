import tempfile
import unittest
from pathlib import Path

from workspace_tools import Workspace


class WorkspaceSafetyTests(unittest.TestCase):
    # setUp() is called before each test method to set up a temporary workspace.
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()   # create a new empty folder somewhere in /var/folders/...
        self.addCleanup(self.temp.cleanup)          # delete it after the test, even if the test fails
        self.root = Path(self.temp.name)            # .name is the folder path as a string → turn it into a Path
        (self.root / "ok.py").write_text("x = 1\n") # put one valid file in it
        self.ws = Workspace(self.root)              # point a Workspace at that folder

    def test_read_existing_file(self):
        self.assertEqual(self.ws.read_file("ok.py"), "x = 1\n")

    def test_reject_parent_traversal(self):
        with self.assertRaises(ValueError):
            self.ws.read_file("../outside.py")

    def test_reject_other_extension(self):
        with self.assertRaises(ValueError):
            self.ws.read_file("secret.env") 

    def test_diff_and_apply(self):
        diff = self.ws.preview_edit("ok.py", "x = 2\n")
        self.assertIn("+x = 2", diff)
        self.ws.apply_edit("ok.py", "x = 1\n", "x = 2\n")
        self.assertEqual(self.ws.read_file("ok.py"), "x = 2\n")

    def test_reject_stale_edit(self):
        with self.assertRaises(ValueError):
            self.ws.apply_edit("ok.py", "x = 0\n", "x = 2\n")

    def test_reject_symlink_outside(self):
        # Upon exiting the context, the directory and everything contained within it is deleted, so the symlink points to a non-existent file.
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "outside.py"
            outside.write_text("SECRET = 1\n")
            (self.root / "link.py").symlink_to(outside)
            with self.assertRaises(ValueError):
                self.ws.read_file("link.py")


if __name__ == "__main__":
    unittest.main()
