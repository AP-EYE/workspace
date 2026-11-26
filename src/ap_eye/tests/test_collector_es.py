"""#242: ES에서 읽은 로그가 파일에서 읽은 로그와 같은 이벤트·피처가 된다. 실제 ES 없이 가짜 검색으로 본다."""
import contextlib
import copy
import datetime
import io
import json
import os
import unittest
from unittest.mock import patch

from ap_eye.collector.es import read_es_events
from ap_eye.collector.gateway import read_gateway_log
from ap_eye.screening import es_features
from ap_eye.screening.features import collector_events

SAMPLE = os.path.join(os.path.dirname(__file__), "data", "gateway_access.jsonl")
KEY = b"test-key-1234567890"
UTC = datetime.timezone.utc

# src/ap_eye/gateway/filebeat/filebeat.yml (#212)의 rename 표
RENAME = {"request_id": ("http", "request", "id"), "method": ("http", "request", "method"),
          "status": ("http", "response", "status_code"), "host": ("url", "domain"), "path": ("url", "path"),
          "query": ("url", "query"), "client": ("ap_eye", "client"), "duration_ms": ("ap_eye", "duration_ms"),
          "upstream_status": ("ap_eye", "upstream_status"), "request": ("ap_eye", "request"),
          "response": ("ap_eye", "response")}


def _put(doc, path, value):
    for key in path[:-1]:
        doc = doc.setdefault(key, {})
    doc[path[-1]] = value


def filebeat(record: dict, offset: int) -> dict:
    """filebeat.yml 프로세서를 그대로 흉내 낸다: timestamp, copy_fields, rename, drop gw, _value 감싸기."""
    gw = copy.deepcopy(record)
    moment = datetime.datetime.fromisoformat(gw.pop("time")).astimezone(UTC)
    doc = {"@timestamp": moment.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "log": {"offset": offset}}
    for part in ("request", "response"):
        if ((gw.get(part) or {}).get("body") or {}).get("bytes") is not None:
            _put(doc, ("http", part, "body", "bytes"), gw[part]["body"]["bytes"])
    for name, path in RENAME.items():
        if name in gw:
            value = gw.pop(name)
            if path[0] == "http" and isinstance(value, dict):  # http.request/response는 위 copy와 합친다
                value = {**value}
            existing = doc
            for key in path[:-1]:
                existing = existing.setdefault(key, {})
            if isinstance(existing.get(path[-1]), dict) and isinstance(value, dict):
                existing[path[-1]].update(value)
            else:
                existing[path[-1]] = value
    for part in ("request", "response"):
        body = ((doc.get("ap_eye") or {}).get(part) or {}).get("body") or {}
        if "content" in body and body["content"] is not None and (
                not isinstance(body["content"], dict) or isinstance(body["content"], list)):
            body["content"] = {"_value": body["content"]}
    return doc


class FakeES:
    """bool.filter의 @timestamp range(gte/lt), sort 3개 키, size, search_after만 흉내 낸다."""

    def __init__(self, docs):
        self.docs = docs
        self.calls = []

    @staticmethod
    def _key(doc):
        moment = datetime.datetime.fromisoformat(doc["@timestamp"])
        return [int(moment.timestamp() * 1000), doc["log"]["offset"], (doc.get("http") or {}).get("request", {}).get("id") or ""]

    def __call__(self, body):
        self.calls.append(body)
        span = body["query"]["bool"]["filter"][0]["range"]["@timestamp"]
        low, high = (datetime.datetime.fromisoformat(span[k]) for k in ("gte", "lt"))
        found = sorted((self._key(doc), doc) for doc in self.docs
                       if low <= datetime.datetime.fromisoformat(doc["@timestamp"]) < high)
        if "search_after" in body:
            found = [(key, doc) for key, doc in found if key > body["search_after"]]
        return [{"_id": str(i), "_source": doc, "sort": key} for i, (key, doc) in enumerate(found[:body["size"]])]


def sample():
    with open(SAMPLE, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return lines, [filebeat(json.loads(line), offset) for offset, line in enumerate(lines)]


START = datetime.datetime(2026, 10, 30, tzinfo=UTC)
END = datetime.datetime(2026, 10, 31, tzinfo=UTC)


class ReadTests(unittest.TestCase):
    def test_round_trip_matches_the_file_reader(self):
        lines, docs = sample()
        from_file, file_counts = read_gateway_log(lines)
        from_es, es_counts = read_es_events(FakeES(docs), START, END)
        self.assertEqual(from_es, from_file)
        self.assertEqual(es_counts, file_counts)
        self.assertEqual(collector_events(from_es, pseudonym_key=KEY), collector_events(from_file, pseudonym_key=KEY))

    def test_pages_cover_every_document_once_even_within_one_second(self):
        lines, docs = sample()
        search = FakeES(docs)
        events, counts = read_es_events(search, START, END, page=3)
        self.assertEqual(counts["parsed"], len(lines))
        self.assertEqual(len(search.calls), len(lines) // 3 + 1)
        self.assertEqual(events, read_gateway_log(lines)[0])
        same_second = [d["@timestamp"] for d in docs]
        self.assertLess(len(set(same_second)), len(same_second))  # the sample really has ties

    def test_range_is_half_open(self):
        lines, docs = sample()
        first = datetime.datetime.fromisoformat(docs[0]["@timestamp"])
        events, _ = read_es_events(FakeES(docs), START, first)
        self.assertEqual(events, [])
        events, _ = read_es_events(FakeES(docs), first, END)
        self.assertEqual(len(events), len(lines))

    def test_non_object_bodies_are_unwrapped(self):
        """Filebeat puts list bodies under content._value; the response object count must match the file."""
        record = {"time": "2026-10-30T06:00:00+00:00", "method": "GET", "path": "/api/memo", "status": 200,
                  "request": {"headers": {"authorization": "hmac:a"}},
                  "response": {"body": {"bytes": 30, "logged": "full", "content": [{"id": 1}, {"id": 2}]}}}
        doc = filebeat(record, 0)
        self.assertEqual(doc["ap_eye"]["response"]["body"]["content"], {"_value": [{"id": 1}, {"id": 2}]})
        (event,), _ = read_es_events(FakeES([doc]), START, END)
        self.assertEqual(event["response"]["content"], [{"id": 1}, {"id": 2}])
        self.assertEqual(collector_events([event], pseudonym_key=KEY)[0]["response_object_count"], 2)

    def test_broken_documents_are_counted_not_dropped(self):
        _, docs = sample()
        broken = {"@timestamp": docs[0]["@timestamp"], "log": {"offset": 99}, "error": {"message": "bad json"}}
        events, counts = read_es_events(FakeES(docs[:2] + [broken]), START, END)
        self.assertEqual((len(events), counts["received"], counts["failed"]), (2, 3, 1))
        self.assertTrue(counts["failures"][0]["reason"].startswith("missing"))

    def test_range_needs_timezones_and_order(self):
        with self.assertRaises(ValueError):
            read_es_events(FakeES([]), START.replace(tzinfo=None), END)
        with self.assertRaises(ValueError):
            read_es_events(FakeES([]), END, START)


class FeatureTests(unittest.TestCase):
    def test_windows_match_the_file_and_skip_the_incomplete_tail(self):
        lines, docs = sample()
        first = datetime.datetime.fromisoformat(docs[0]["@timestamp"]).replace(second=0)
        end = first + datetime.timedelta(minutes=5)
        result = es_features.extract(FakeES(docs), first, end, pseudonym_key=KEY, seconds=60)
        self.assertEqual(result["counts"]["parsed"], len(lines))
        self.assertTrue(result["windows"])
        self.assertEqual(sum(w["requests"] for w in result["windows"]) + result["incomplete_tail_requests"],
                         len(result["events"]) - result["anonymous_requests"])

    def test_incomplete_last_window_is_counted_not_computed(self):
        """Reads at +10s and +70s with end at +90s and 60s windows: [0, 60) is a window, +70s is a tail."""
        def at(second):
            return filebeat({"time": (START + datetime.timedelta(seconds=second)).isoformat(), "method": "GET",
                             "path": "/api/records/1", "status": 200, "request_id": f"r{second}",
                             "request": {"headers": {"authorization": "hmac:a"}}}, second)
        result = es_features.extract(FakeES([at(10), at(70)]), START, START + datetime.timedelta(seconds=90),
                                     pseudonym_key=KEY, seconds=60)
        self.assertEqual([(w["requests"], w["seconds"]) for w in result["windows"]], [(1, 60)])
        self.assertEqual(result["incomplete_tail_requests"], 1)

    def test_cli_prints_no_raw_values(self):
        _, docs = sample()
        out = io.StringIO()
        with patch.dict(os.environ, {"AP_EYE_PSEUDONYM_KEY": "k" * 16}), contextlib.redirect_stdout(out),                 contextlib.redirect_stderr(io.StringIO()):
            es_features.main(["--start", "2026-10-30T00:00:00Z", "--end", "2026-10-31T00:00:00Z"], search=FakeES(docs))
        text = out.getvalue()
        result = json.loads(text)
        self.assertEqual(result["source"], "elasticsearch")
        for raw in ("hmac:93d6ba1bc963bf5e", "synthetic-only", "172.29.0.1", "/api/records/2"):
            self.assertNotIn(raw, text)


SPEC = {"openapi": "3.0.0", "info": {"title": "t", "version": "1"},
        "paths": {"/api/users/{username}": {"get": {"responses": {"200": {"description": "ok"}}}}}}


def named(second, path):
    return filebeat({"time": (START + datetime.timedelta(seconds=second)).isoformat(), "method": "GET",
                     "path": path, "status": 200, "request_id": f"r{second}",
                     "request": {"headers": {"authorization": "hmac:a"}}}, second)


class SpecTemplateTests(unittest.TestCase):
    """#243 리뷰: 숫자가 아닌 경로 값(사용자 이름)이 api_id로 나가지 않게 명세 템플릿을 받는다."""

    def run_cli(self, argv, key="k" * 16):
        docs = [named(10, "/api/users/alice"), named(20, "/api/users/bob"), named(30, "/api/notes/carol/7")]
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"AP_EYE_PSEUDONYM_KEY": key}), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            es_features.main(["--start", "2026-10-30T00:00:00Z", "--end", "2026-10-31T00:00:00Z", *argv],
                             search=FakeES(docs))
        return out.getvalue(), err.getvalue()

    def test_spec_hides_names_and_unmaps_routes_outside_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "openapi.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(SPEC, handle)
            text, err = self.run_cli(["--spec", path])
        result = json.loads(text)
        self.assertEqual([e["api_id"] for e in result["events"]],
                         ["GET /api/users/{username}", "GET /api/users/{username}", "GET /unmapped"])
        self.assertEqual((result["spec_templates"], result["unmapped_requests"]), (1, 1))
        self.assertEqual((result["events"][2]["record_id"], result["events"][2]["record_sequential"]), (None, -1))
        self.assertTrue(result["events"][0]["record_id"])  # 명세 경로의 객체는 가명으로 남는다
        for raw in ("alice", "bob", "carol", "/api/notes"):
            self.assertNotIn(raw, text)
        self.assertEqual(err, "")

    def test_without_spec_names_can_remain_and_a_warning_says_so(self):
        text, err = self.run_cli([])
        self.assertIn("GET /api/users/alice", text)  # 명세가 없으면 숫자·UUID만 가린다(이전과 같음)
        self.assertIn("--spec", err)
        self.assertEqual(json.loads(text)["spec_templates"], 0)

    def test_short_pseudonym_key_is_a_cli_error(self):
        with self.assertRaises(SystemExit) as raised:
            self.run_cli([], key="short")
        self.assertEqual(raised.exception.code, 2)

    def test_unreadable_spec_is_a_cli_error(self):
        with self.assertRaises(SystemExit) as raised:
            self.run_cli(["--spec", os.path.join(os.path.dirname(__file__), "no-such-spec.json")])
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
