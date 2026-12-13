"""Per-request rule prefilter (#312): each rule, its order, and config validation."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.screening.prefilter import Prefilter, load_prefilter_from_env

CONFIG = {"public": ["/api/products(/.*)?"], "self": ["/api/profile"],
          "self_if_owner_matches": ["/api/cart", "/api/orders"], "admin": ["/api/admin/.+"]}


def event(status=200, path="/api/orders/7", content=None, logged="full"):
    return {"status": status, "path": path, "response": {"logged": logged, "content": content}}


class PrefilterTests(unittest.TestCase):
    def setUp(self):
        self.rules = Prefilter(CONFIG)

    def test_read_scope_first(self):
        for method in ("POST", "PUT", "HEAD"):
            self.assertEqual(self.rules.drop_reason({**event(content={"id": 1}), "method": method}), "not_read")
        self.assertIsNone(self.rules.drop_reason({**event(content={"id": 1}), "method": "GET"}))

    def test_non_2xx_first(self):
        self.assertEqual(self.rules.drop_reason(event(403, "/api/products/1")), "non_2xx")

    def test_public_and_self_paths(self):
        self.assertEqual(self.rules.drop_reason(event(path="/api/products/1", content={"id": 1})), "public_or_self")
        self.assertEqual(self.rules.drop_reason(event(path="/api/profile", content={"id": 1})), "public_or_self")
        self.assertEqual(self.rules.drop_reason(event(path="/api/%70rofile", content={"id": 1})), "public_or_self")

    def test_conditional_self_requires_confirmed_owner_match(self):
        request = event(path="/api/cart", content={"user_id": 5})
        self.assertEqual(self.rules.drop_reason(request, owner_is_other=0), "public_or_self")
        for value in (1, -1, None, False, True, "0"):
            self.assertIsNone(self.rules.drop_reason(request, owner_is_other=value), value)

    def test_no_object_data(self):
        for content in ({"status": "ok", "message": "x"}, {"items": []}, None, ""):
            self.assertEqual(self.rules.drop_reason(event(content=content)), "no_object_data")

    def test_kept(self):
        self.assertIsNone(self.rules.drop_reason(event(content={"id": 7, "owner": "u2"})))
        self.assertIsNone(self.rules.drop_reason(event(content=None, logged="none")))  # body not logged: unknown, keep
        self.assertIsNone(self.rules.drop_reason(event(path="/api/admin/users", content={"status": "ok"})))

    def test_invalid_config(self):
        for config in ({"public": "/x"}, {"self": [""]}, {"self_if_owner_matches": "/x"}, {"admin": ["("]}):
            with self.assertRaises(Exception):
                Prefilter(config)

    def test_env_loading(self):
        with patch.dict(os.environ, {"AP_EYE_PREFILTER": ""}):
            self.assertIsNone(load_prefilter_from_env())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "p.json")
            path.write_text(json.dumps(CONFIG), encoding="utf-8")
            with patch.dict(os.environ, {"AP_EYE_PREFILTER": str(path)}):
                self.assertEqual(load_prefilter_from_env().drop_reason(event(path="/api/profile")), "public_or_self")
            path.write_text('{"public": "/x"}', encoding="utf-8")
            with patch.dict(os.environ, {"AP_EYE_PREFILTER": str(path)}), self.assertRaises(ValueError):
                load_prefilter_from_env()

    def test_artex_example_loads(self):
        example = Path(__file__).resolve().parents[2] / "examples" / "prefilter-artex.json"
        Prefilter(json.loads(example.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
