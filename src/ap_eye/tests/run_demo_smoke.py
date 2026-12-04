"""Check a normal request through the local demo without an external model or target."""
from __future__ import annotations

import json
import time
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

from ap_eye.collector.exact_search import CollectionError
from ap_eye.collector.gateway import to_event
from ap_eye.collector.session import es_search, to_record


def main() -> None:
    with urlopen("http://127.0.0.1:52180/login", timeout=5) as response:
        if response.status != 200:
            raise RuntimeError(f"Dashboard login returned HTTP {response.status}")

    marker = f"smoke={uuid4().hex}"
    with urlopen(f"http://gateway:8080/catalog.json?{marker}", timeout=5) as response:
        if response.status != 200 or not json.load(response).get("products"):
            raise RuntimeError("Gateway did not return the demo catalog")

    search = es_search()
    query = {"size": 2, "query": {"term": {"url.query": marker}}}
    deadline = time.monotonic() + 60
    pending = None
    while time.monotonic() < deadline:
        try:
            hits = search(query)
        except HTTPError as error:
            if error.code not in (404, 503):  # The first data stream may not be searchable yet.
                raise
            hits = []
        except CollectionError as error:  # No mapping until Filebeat ships the first event.
            pending, hits = error, []
        if hits:
            event = to_event(to_record(hits[0]["_source"]))
            if len(hits) != 1 or event["path"] != "/catalog.json" or event["status"] != 200 or not event["request_id"]:
                raise RuntimeError("Elasticsearch did not contain one matching gateway event")
            print(f"Dashboard HTTP 200, gateway HTTP 200, Elasticsearch event {event['request_id']}")
            return
        time.sleep(2)
    raise RuntimeError("The demo catalog request did not reach Elasticsearch") from pending


if __name__ == "__main__":
    main()
