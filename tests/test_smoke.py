# SPDX-License-Identifier: Apache-2.0
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "bach-bwv849.mid"


class SmokeTest(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "midiscope", *args],
            capture_output=True, text=True, cwd=ROOT,
            env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"})

    def test_summary(self):
        r = self.run_cli("summary", str(SAMPLE))
        self.assertEqual(0, r.returncode, r.stderr[-300:])
        self.assertIn("notes", r.stdout.lower())

    def test_diff_self(self):
        r = self.run_cli("diff", str(SAMPLE), str(SAMPLE))
        self.assertEqual(0, r.returncode, r.stderr[-300:])


if __name__ == "__main__":
    unittest.main()
