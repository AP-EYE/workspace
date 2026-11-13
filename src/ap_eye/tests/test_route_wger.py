"""A matching hold must not mask an invalid wger public fixture."""

import copy
import unittest

from scopeweaver_lab.routes_wger import validate_access


class WgerAccessTests(unittest.TestCase):
    def fixture(self, statuses, public):
        row = {"config": {"apis": [{"path": "/api/v2/routine/2/", "objects": [{"id": 2}]}]},
               "expected_status": statuses, "expected_is_public": public, "expected_contract_verdict": "보류"}
        measured = {"target_receipts": [{"method": "GET", "path": "/api/v2/routine/2/", "status": s,
                      "is_public": public if s == 200 else None, "record_id": 2 if s == 200 else None,
                      "owner_field_present": False} for s in statuses],
                    "result": {"requests_sent": 2, "findings": [{"verdict": "보류", "evidence": [
                        {"status": s, "owner": None, "record_id": None,
                         "error": "response_mapping_failed" if s == 200 else None} for s in statuses]}]}}
        return row, measured

    def test_real_access_with_absent_owner_is_a_valid_portability_hold(self):
        for statuses, public in (([200, 404], False), ([200, 200], True), ([200, 200], False)):
            with self.subTest(statuses=statuses, public=public):
                validate_access(*self.fixture(statuses, public))

    def test_matching_hold_does_not_accept_the_observed_public_fixture_bug(self):
        row, measured = self.fixture([200, 200], True)
        broken = copy.deepcopy(measured)
        broken["target_receipts"][0]["is_public"] = False
        broken["target_receipts"][1].update(status=404, is_public=None, record_id=None)
        broken["result"]["findings"][0]["evidence"][1].update(status=404, error=None)
        self.assertEqual(broken["result"]["findings"][0]["verdict"], "보류")
        with self.assertRaisesRegex(ValueError, "fixture access"):
            validate_access(row, broken)


if __name__ == "__main__":
    unittest.main()
