"""Integrity checks for locally generated research artifacts."""
import json
import tempfile
import unittest
from pathlib import Path

from ap_eye.research.api_corpus.verify import verify_run
from ap_eye.research.api_corpus.pipeline import build_fur_corpus


class CorpusVerifyTests(unittest.TestCase):
    def test_checksums_and_accounting_are_checked(self):
        source = ("timestamp,method,request_url,status,source_ip,type\n"
                  "2024/01/02 03:04,GET,/a,200,192.0.2.1,normal\n").encode()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_fur_corpus({"fur-train": source}, root, b"test-key")
            self.assertEqual(verify_run(root)["events"], 1)
            with (root / "labels.jsonl").open("a") as stream:
                stream.write(json.dumps({"event_id": "fake", "original_label": "normal"}) + "\n")
            with self.assertRaises(ValueError):
                verify_run(root)


if __name__ == "__main__":
    unittest.main()
