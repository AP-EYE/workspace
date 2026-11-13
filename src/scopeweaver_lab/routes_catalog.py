"""Host-only additional known-object inputs, without expected outcomes.

Memos24 mappings cover every authenticated source request. Each list mapping
selects one declared object; this is not a complete arbitrary-list detector.
"""

from .routes_cases import cases


def expanded_cases():
    result = cases()
    result.append({"case_id": "C09", "source_case": "Memos-021", "owner": "bob", "reader": "bob",
                   "object_id": 6, "path": "/api/memo/6", "visibility": "private"})
    for index, (reader, owner) in enumerate((("alice", "alice"), ("alice", "bob"),
                                            ("bob", "alice"), ("bob", "bob"))):
        principal = 1 if owner == "alice" else 2
        first = 1 if owner == "alice" else 4
        for offset in range(6):
            number = index * 6 + offset + 1
            if offset < 3:
                obj = first + offset
                path = f"/api/memo/{obj}"
                visibility = ("public", "shared", "private")[offset]
            else:
                # Plain cross-account list: known public object, not absent private.
                # Override lists: known private object, matched to the source ID.
                obj = first if offset == 3 and reader != owner else first + 2
                visibility = "public" if obj == first else "private"
                path = f"/api/memo?creatorId={principal}"
                if offset > 3:
                    path += "&visibility=" + ("PRIVATE" if offset == 4 else "PUBLIC,PROTECTED,PRIVATE")
            result.append({"case_id": f"M{number:02}", "source_case": f"Memos-{number:03}",
                           "owner": owner, "reader": reader, "object_id": obj,
                           "path": path, "visibility": visibility})
    return result
