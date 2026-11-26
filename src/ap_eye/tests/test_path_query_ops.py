"""DB-backed path/query candidate: template config + route opt-in + import + replay (separate test DB)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.tests import test_ops
from ap_eye.tests.sample_rules import fixed_rules as legacy_rules
from ap_eye.tests.test_inventory_store import database_up
from ap_eye.tests.test_ops_integration import SPEC, gateway_log, real_gateway_body
from ap_eye.tests.test_default_analyzer import event_batch

API = "GET /api/records/{recordId}"
RULE = "path_query_object_conflict"
CANDIDATE = Path(__file__).parents[1] / "analyzers" / "candidates" / "path_query_object_conflict.rules.json"


def candidate():
    config = load_rules(CANDIDATE)
    config["rules"][RULE]["enabled"] = True
    return validate_rules(config)


def conflict_log(query):
    return "\n".join(json.dumps({
        "time": f"2026-10-01T00:00:0{i}Z", "method": "GET", "path": "/api/records/p1", "query": query,
        "status": 200, "request": {"headers": {"authorization": "source-fingerprint"}}}) for i in range(3))


@unittest.skipUnless(database_up(), "separate PostgreSQL test database required")
class PathQueryDatabaseTests(unittest.TestCase):
    def setUp(self):
        self._legacy = patch("ap_eye.ops.operations.load_rules", legacy_rules)
        self._legacy.start()
        self.addCleanup(self._legacy.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.routes = Path(folder.name, "routes.json")
        self.configure()
        env = patch.dict("os.environ", {"AP_EYE_PATH_QUERY_ROUTES": str(self.routes)})
        env.start()
        self.addCleanup(env.stop)
        test_ops.OpsServerTests.setUp(self)
        self.addCleanup(self.app.state.clear_query_plans)

    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def configure(self, *apis):
        self.routes.write_text(json.dumps({"version": 1, "routes": [
            {"api_id": api, "param": "recordId"} for api in apis]}))

    def analyses(self, admin, batch_id):
        return [row["payload"] for row in admin.get("/api/operations").json()["analyses"]
                if row["payload"].get("origin") == "import_window" and row["payload"]["batch_id"] == batch_id]

    def test_old_batch_replayed_after_opt_in_is_not_clear_and_new_import_alerts(self):
        admin = self.login("root")
        self.assertEqual(admin.post("/api/inputs/spec", json={"text": json.dumps(SPEC)}).status_code, 200)
        # 1. a batch normalized while the route was NOT opted in carries no flag
        self.assertEqual(admin.post("/api/inputs/gateway", json=real_gateway_body(gateway_log())).status_code, 200)
        actor = admin.get("/api/operations").json()["groups"][0]["actor"]
        old = event_batch()
        body = {"api_id": old["api_id"], "observed_start": old["observed_start"], "actor": actor,
                "config": candidate()}
        # 2. the operator opts the route in and enables the candidate rule from the template file
        self.configure(API)
        preview = admin.post("/api/analyzers/replay", json=body)
        self.assertEqual(preview.status_code, 200, preview.text)
        result = preview.json()["result"]
        self.assertEqual((result["status"], result["alert"]), ("insufficient_data", None))
        self.assertIsNone(result["signals"][RULE]["matched"])
        # saving needs an ok replay of the *current* batch, so the log must be read again now that
        # the route is opted in (events then carry the flag: no query captured as "" -> clear)
        again = [json.loads(line) for line in gateway_log().splitlines()]
        text = chr(10).join(json.dumps({**record, "query": ""}) for record in again)
        self.assertEqual(admin.post("/api/inputs/gateway", json=real_gateway_body(text)).status_code, 200)
        preview = admin.post("/api/analyzers/replay", json=body)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["result"]["status"], "ok")
        self.assertIs(preview.json()["result"]["signals"][RULE]["matched"], False)
        self.assertEqual(admin.post("/api/analyzers/rules", json={
            "verification_id": preview.json()["verification_id"]}).status_code, 200)
        # 3. a newly imported log with a conflicting query alerts; raw values are not stored
        imported = admin.post("/api/inputs/gateway", json=real_gateway_body(conflict_log("recordId=other-secret")))
        self.assertEqual(imported.status_code, 200, imported.text)
        rows = self.analyses(admin, imported.json()["id"])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["result"]["status"], rows[0]["result"]["alert"]), ("ok", True))
        self.assertTrue(rows[0]["result"]["signals"][RULE]["matched"])
        self.assertNotIn("other-secret", json.dumps(admin.get("/api/operations").json()))

    def test_opted_out_route_stays_not_applicable_on_import(self):
        admin = self.login("root")
        self.assertEqual(admin.post("/api/inputs/spec", json={"text": json.dumps(SPEC)}).status_code, 200)
        self.configure(API)
        old = event_batch()
        self.assertEqual(admin.post("/api/inputs/gateway", json=real_gateway_body(gateway_log())).status_code, 200)
        actor = admin.get("/api/operations").json()["groups"][0]["actor"]
        self.configure()  # opted out again: the stored flags of that batch must not count
        body = {"api_id": old["api_id"], "observed_start": old["observed_start"], "actor": actor,
                "config": candidate()}
        result = admin.post("/api/analyzers/replay", json=body).json()["result"]
        self.assertEqual((result["status"], result["alert"]), ("ok", False))
        self.assertIs(result["signals"][RULE]["matched"], False)


if __name__ == "__main__":
    unittest.main()
