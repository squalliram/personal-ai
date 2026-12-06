import shutil
import subprocess
import unittest
from pathlib import Path


class OwnerPhotoTransferTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for transfer action checks")
    def test_transfer_action_offline(self):
        tests = Path(__file__).with_name("owner_photo_transfer.cjs")
        result = subprocess.run(["node", "--test", str(tests)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
