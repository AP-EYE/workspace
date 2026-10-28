"""명세 가져오기: OpenAPI 3.x, Swagger 2.0 문서 → 인벤토리 레코드."""

import json
import os
import unittest

from ap_eye.inventory import endpoint_inventory
from ap_eye.inventory.openapi import import_spec, parse_spec, read_spec
from ap_eye.inventory.store import connect, get_api, list_apis
from ap_eye.tests.test_inventory_store import DSN, database_up

DATA = os.path.join(os.path.dirname(__file__), "data")
DEMO = os.path.join(os.path.dirname(__file__), "..", "..", "platform_demo", "fixtures")


def load(*parts: str) -> dict:
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return json.load(handle)


def by_key(operations: list[dict]) -> dict:
    return {(op["method"], op["path"]): op for op in operations}


class OpenApi3Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.operations, self.failures = read_spec(load(DATA, "openapi3_sample.json"))
        self.ops = by_key(self.operations)

    def test_every_operation_is_listed_with_server_base_path(self) -> None:
        self.assertEqual(set(self.ops), {
            ("GET", "/v1/users/{userId}"), ("DELETE", "/v1/users/{userId}"), ("POST", "/v1/users"),
            ("GET", "/v1/orders/{id}"), ("POST", "/v1/tree"), ("GET", "/v1/legacy"),
        })

    def test_path_level_parameter_is_inherited_and_resolved(self) -> None:
        params = self.ops[("GET", "/v1/users/{userId}")]["schema"]["parameters"]
        self.assertEqual(params, [{"name": "userId", "in": "path", "required": True, "schema": {"type": "integer"}}])

    def test_operation_parameter_overrides_path_parameter(self) -> None:
        params = self.ops[("DELETE", "/v1/users/{userId}")]["schema"]["parameters"]
        self.assertEqual([p["schema"]["format"] for p in params], ["uuid"])

    def test_request_body_reference_is_resolved(self) -> None:
        body = self.ops[("POST", "/v1/users")]["schema"]["request_body"]
        self.assertEqual(set(body["properties"]), {"name", "phone"})

    def test_recursive_schema_keeps_reference_without_failure(self) -> None:
        body = self.ops[("POST", "/v1/tree")]["schema"]["request_body"]
        self.assertEqual(body["properties"]["children"]["items"], {"$ref": "#/components/schemas/Node"})

    def test_external_reference_is_reported_and_api_is_kept(self) -> None:
        self.assertIn(("GET", "/v1/orders/{id}"), self.ops)
        self.assertEqual(self.failures, [{"method": "GET", "path": "/v1/orders/{id}",
                                          "reason": "external $ref not supported: shared.yaml#/components/parameters/Id"}])


class Swagger2Tests(unittest.TestCase):
    def test_base_path_body_parameter_and_definitions(self) -> None:
        operations, failures = read_spec(load(DATA, "swagger2_sample.json"))
        ops = by_key(operations)
        self.assertEqual(set(ops), {("GET", "/v2/pets/{petId}"), ("PUT", "/v2/pets/{petId}")})
        put = ops[("PUT", "/v2/pets/{petId}")]["schema"]
        self.assertEqual([p["name"] for p in put["parameters"]], ["petId"])
        self.assertEqual(set(put["request_body"]["properties"]), {"name", "owner"})
        self.assertIsNone(ops[("GET", "/v2/pets/{petId}")]["schema"]["request_body"])
        self.assertEqual(failures, [])


class ParseTests(unittest.TestCase):
    YAML = """
swagger: 2.0
host: api.example.test
basePath: /v2
paths:
  /pets/{petId}:
    get:
      parameters:
        - {name: petId, in: path, required: true, type: integer}
      responses:
        200: {description: pet}
"""

    def test_yaml_and_json_give_the_same_operations(self) -> None:
        from_yaml, _ = read_spec(parse_spec(self.YAML))
        from_json, _ = read_spec(parse_spec(json.dumps(parse_spec(self.YAML))))
        self.assertEqual([(o["method"], o["path"]) for o in from_yaml], [("GET", "/v2/pets/{petId}")])
        self.assertEqual(from_yaml, from_json)

    def test_yaml_cannot_build_python_objects(self) -> None:
        # 남이 준 명세 파일이 코드를 실행하지 못하게 safe_load만 쓴다
        with self.assertRaises(ValueError):
            parse_spec("!!python/object/apply:os.system ['echo pwned']")

    def test_non_mapping_document_is_rejected(self) -> None:
        for text in ("- just\n- a list\n", "plain text", ""):
            with self.assertRaises(ValueError):
                parse_spec(text)


class VersionAndDemoTests(unittest.TestCase):
    def test_unknown_version_is_rejected(self) -> None:
        for doc in ({"swagger": "1.2", "paths": {}}, {"openapi": "4.0.0", "paths": {}}, {"paths": {}}):
            with self.assertRaises(ValueError):
                read_spec(doc)

    def test_demo_inventory_is_unchanged(self) -> None:
        inventory = endpoint_inventory(load(DEMO, "openapi.json"), load(DEMO, "traffic.json"))
        self.assertEqual(inventory, [{"api_id": "GET /api/records/{recordId}", "source": ["openapi", "traffic"], "observed": True}])


@unittest.skipUnless(database_up(), f"PostgreSQL not reachable at {DSN}; run docker compose up -d --wait in src/")
class ImportTests(unittest.TestCase):
    def test_import_writes_rows_and_returns_failures(self) -> None:
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis")
            failures = import_spec(conn, load(DATA, "swagger2_sample.json"))
            self.assertEqual(failures, [])
            self.assertEqual([row["api_id"] for row in list_apis(conn)], ["GET /v2/pets/{petId}", "PUT /v2/pets/{petId}"])
            row = get_api(conn, "PUT /v2/pets/{petId}")
            self.assertEqual((row["sources"], row["last_seen"]), (["openapi"], None))
            self.assertEqual(set(row["schema"]["request_body"]["properties"]), {"name", "owner"})


if __name__ == "__main__":
    unittest.main()
