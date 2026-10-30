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

    def test_yaml_dates_and_number_keys_become_json_values(self) -> None:
        doc = parse_spec("openapi: 3.0.0\npaths: {}\nx: {d: 2024-01-01, 200: ok}\n")
        self.assertEqual(doc["x"], {"d": "2024-01-01", "200": "ok"})

    def test_hostile_documents_fail_with_value_error(self) -> None:
        # 남이 준 명세가 프로세스를 죽이지 못해야 한다: 자기 참조 별칭, 너무 깊은 중첩
        for text in ("openapi: 3.0.0\npaths:\n  /a: &a\n    get: {x: *a}\n", "[" * 100000):
            with self.assertRaises(ValueError):
                parse_spec(text)


class EdgeCaseTests(unittest.TestCase):
    def test_empty_path_item_is_reported_not_crashing(self) -> None:
        operations, failures = read_spec(parse_spec("openapi: 3.0.0\npaths:\n  /x:\n  /y: {get: {}}\n"))
        self.assertEqual([o["path"] for o in operations], ["/y"])
        self.assertEqual(failures, [{"method": "", "path": "/x", "reason": "path item is not an object"}])

    def test_path_item_reference_expands_recursive_schema_once(self) -> None:
        doc = {"openapi": "3.0.0", "paths": {"/t": {"$ref": "#/x/T"}}, "x": {
            "T": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/x/N"}}}}}},
            "N": {"properties": {"c": {"$ref": "#/x/N"}}}}}
        body = read_spec(doc)[0][0]["schema"]["request_body"]
        self.assertEqual(body, {"properties": {"c": {"$ref": "#/x/N"}}})

    def test_unresolved_parameters_are_all_kept(self) -> None:
        doc = {"openapi": "3.0.0", "paths": {"/a": {"get": {"parameters": [{"$ref": "a.yaml#/p"}, {"$ref": "b.yaml#/q"}]}}}}
        operations, failures = read_spec(doc)
        self.assertEqual(len(operations[0]["schema"]["parameters"]), 2)
        self.assertEqual(len(failures), 2)

    def test_relative_server_url_gets_leading_slash(self) -> None:
        doc = {"openapi": "3.0.0", "servers": [{"url": "v1/"}], "paths": {"/a": {"get": {}}}}
        self.assertEqual(read_spec(doc)[0][0]["path"], "/v1/a")

    def test_exponential_reference_graph_stops_at_limit(self) -> None:
        # 참조가 두 갈래씩 22단계 이어지면 펼친 크기가 2^22이 된다. 한도에서 멈추고 실패로 남긴다
        schemas = {f"S{i}": {"properties": {"a": {"$ref": f"#/c/S{i + 1}"}, "b": {"$ref": f"#/c/S{i + 1}"}}} for i in range(22)}
        schemas["S22"] = {"type": "string"}
        doc = {"openapi": "3.0.0", "c": schemas,
               "paths": {"/a": {"post": {"requestBody": {"content": {"application/json": {"schema": {"$ref": "#/c/S0"}}}}}}}}
        operations, failures = read_spec(doc)
        self.assertEqual(len(operations), 1)
        self.assertTrue(any("too large" in f["reason"] for f in failures))
        self.assertLess(len(json.dumps(operations)), 20_000_000)


class VersionAndDemoTests(unittest.TestCase):
    def test_unknown_version_is_rejected(self) -> None:
        for doc in ({"swagger": "1.2", "paths": {}}, {"openapi": "4.0.0", "paths": {}}, {"paths": {}}):
            with self.assertRaises(ValueError):
                read_spec(doc)

    def test_demo_inventory_is_unchanged(self) -> None:
        inventory = endpoint_inventory(load(DEMO, "openapi.json"), load(DEMO, "traffic.json"))
        self.assertEqual(inventory, [  # #73에서 호출되지 않는 GET /api/records를 데모 명세에 더했다
            {"api_id": "GET /api/records", "source": ["openapi"], "observed": False},
            {"api_id": "GET /api/records/{recordId}", "source": ["openapi", "traffic"], "observed": True},
        ])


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

    def test_yaml_spec_with_date_example_can_be_stored(self) -> None:
        text = ("openapi: 3.0.0\npaths:\n  /a:\n    post:\n      requestBody:\n        content:\n"
                "          application/json:\n            schema: {type: object, example: {d: 2024-01-01}}\n")
        with connect(DSN) as conn:
            conn.execute("TRUNCATE apis")
            import_spec(conn, parse_spec(text))
            self.assertEqual(get_api(conn, "POST /a")["schema"]["request_body"]["example"], {"d": "2024-01-01"})


if __name__ == "__main__":
    unittest.main()
