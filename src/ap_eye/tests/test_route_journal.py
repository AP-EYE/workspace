import json
import tempfile
import unittest
from pathlib import Path

from scopeweaver_lab.routes_journal import attempt_path, begin_attempt, finish_attempt


class JournalTests(unittest.TestCase):
    def test_crashed_attempt_cannot_be_silently_restarted(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "runs"
            row = {"run_id": "a" * 24, "mode": "worker", "repeat": 1, "case_id": "C03", "route": "R0"}
            begin_attempt(output, row)
            with self.assertRaises(FileExistsError):
                begin_attempt(output, {**row, "run_id": "b" * 24})
            observed = json.loads(attempt_path(output, row).read_text())
            self.assertEqual(observed["run_id"], row["run_id"])
            self.assertEqual(observed["state"], "started")
            finish_attempt(output, {**row, "failure": "interrupted"})
            observed = json.loads(attempt_path(output, row).read_text())
            self.assertEqual(observed["state"], "failed")
            self.assertEqual(observed["failure"], "interrupted")


if __name__ == "__main__":
    unittest.main()
