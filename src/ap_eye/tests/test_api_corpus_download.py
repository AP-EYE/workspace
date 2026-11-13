"""CLI download helpers: the ATRDF validation-only GitHub blob fallback."""
import base64
import io
import json
import unittest
from unittest.mock import patch

from ap_eye.research.api_corpus import __main__ as cli


class FakeResponse:
    def __init__(self, data: bytes):
        self._buffer = io.BytesIO(data)

    def read(self, n=-1):
        return self._buffer.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class AtrdfValFallbackTests(unittest.TestCase):
    def test_falls_back_to_pinned_blob_when_raw_url_fails(self):
        payload = b'[{"request": {"method": "GET"}}]'
        digest = __import__("hashlib").sha256(payload).hexdigest()

        def fake_urlopen(request, timeout=60):
            url = request.full_url if hasattr(request, "full_url") else request
            if "raw.githubusercontent.com" in url:
                raise OSError("simulated transient failure")
            if "api.github.com" in url:
                body = json.dumps({"content": base64.b64encode(payload).decode()}).encode()
                return FakeResponse(body)
            raise AssertionError("unexpected URL: " + url)

        with patch.object(cli, "ATRDF_VAL_SHA256", digest), \
             patch.object(cli.urllib.request, "urlopen", side_effect=fake_urlopen), \
             patch.object(cli.shutil, "which", return_value=None):
            # 7z is not required to reach this assertion: the size/hash check
            # (which proves the fallback path actually ran) happens before
            # extraction, and a missing 7z binary fails loudly afterward.
            with self.assertRaises(RuntimeError):
                cli.download_atrdf(validation=True)

    def test_raw_url_failure_is_not_swallowed_for_train(self):
        def fake_urlopen(request, timeout=60):
            raise OSError("simulated transient failure")

        with patch.object(cli.urllib.request, "urlopen", side_effect=fake_urlopen):
            with self.assertRaises(OSError):
                cli.download_atrdf(validation=False)


if __name__ == "__main__":
    unittest.main()
