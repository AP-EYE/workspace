"""#214 (12/4) variable-feature request bundles: any subset/order of KNOWN_FEATURES, never an
opaque/undefined name. The fixed /2 contract (16-dim ESTIMATOR_FEATURES) is UNCHANGED and remains
the default; this is an additive second schema, VARIABLE_REQUEST_FEATURE_SCHEMA."""
import unittest

from ap_eye.analyzers.ml_request_adapter import (KNOWN_FEATURES, MISSING, REQUEST_FEATURE_SCHEMA,
                                                  VARIABLE_REQUEST_FEATURE_SCHEMA, project_requests,
                                                  unscorable_reason_variable, variable_request_row,
                                                  variable_schema_ok)
from ap_eye.analyzers.ml_request_scoring import incompatible_reason, activation_problem

GOOD = {'response_bytes': 20, 'response_object_count': 1, 'status_class': 2, 'duration_ms': 5.0,
        'request_bytes': 10, 'query_param_count': 1, 'record_sequential': 0, 'owner_is_other': 0,
        'unique_targets_recent': 3}


class _Bundle:
    def __init__(self, unit, feature_schema, features):
        self.unit, self.feature_schema, self.features = unit, feature_schema, features


class VariableSchemaOkTests(unittest.TestCase):
    def test_any_known_subset_and_order_is_ok(self):
        self.assertTrue(variable_schema_ok(['owner_is_other']))
        self.assertTrue(variable_schema_ok(['unique_targets_recent', 'owner_is_other', 'owner_is_other_was_missing']))
        self.assertTrue(variable_schema_ok(['response_bytes', 'request_bytes']))

    def test_unknown_opaque_name_is_never_ok(self):
        self.assertFalse(variable_schema_ok(['f1', 'f2']))
        self.assertFalse(variable_schema_ok(['owner_is_other', 'some_made_up_feature']))

    def test_empty_duplicate_or_non_list_is_not_ok(self):
        self.assertFalse(variable_schema_ok([]))
        self.assertFalse(variable_schema_ok(['owner_is_other', 'owner_is_other']))
        self.assertFalse(variable_schema_ok('owner_is_other'))
        self.assertFalse(variable_schema_ok(None))

    def test_every_registered_name_is_individually_ok(self):
        for name in KNOWN_FEATURES:
            with self.subTest(name=name):
                self.assertTrue(variable_schema_ok([name]))
                self.assertTrue(variable_schema_ok([name + '_was_missing']))


class VariableRowTests(unittest.TestCase):
    def test_subset_in_a_different_order_builds_the_declared_order(self):
        names = ['owner_is_other', 'unique_targets_recent', 'response_bytes']
        row = variable_request_row(names, GOOD)
        self.assertEqual([0.0, 3.0, 20.0], row)

    def test_missing_indicator_reflects_the_base_value(self):
        features = {**GOOD, 'owner_is_other': MISSING}
        row = variable_request_row(['owner_is_other', 'owner_is_other_was_missing'], features)
        self.assertEqual([0.0, 1.0], row)

    def test_a_feature_this_bundle_never_declares_can_be_missing_without_holding_it(self):
        # the bundle only uses owner_is_other; query_param_count being unmeasured is irrelevant to it
        features = {**GOOD, 'query_param_count': MISSING}
        self.assertIsNone(unscorable_reason_variable(['owner_is_other'], features))
        self.assertEqual([0.0], variable_request_row(['owner_is_other'], features))

    def test_a_mandatory_feature_this_bundle_DOES_declare_being_missing_holds_it(self):
        features = {**GOOD, 'response_bytes': MISSING}
        self.assertEqual('missing_feature', unscorable_reason_variable(['response_bytes'], features))
        self.assertIsNone(variable_request_row(['response_bytes'], features))

    def test_out_of_bounds_value_is_invalid(self):
        features = {**GOOD, 'owner_is_other': 7}
        self.assertEqual('invalid_feature', unscorable_reason_variable(['owner_is_other'], features))


class ScoringCompatibilityTests(unittest.TestCase):
    """#291: structural validity (variable_schema_ok) is necessary but not sufficient for operational
    activation/inference -- incompatible_reason/activation_problem additionally enforce owner_is_other
    and reject unique_targets_recent for ANY variable-1 bundle, new or already set/active."""

    def test_variable_schema_bundle_with_owner_is_other_and_no_unique_targets_recent_is_allowed(self):
        bundle = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['owner_is_other', 'response_bytes'])
        self.assertIsNone(incompatible_reason(bundle))
        self.assertIsNone(activation_problem(bundle))

    def test_variable_schema_bundle_missing_owner_is_other_is_rejected(self):
        bundle = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['response_bytes'])
        self.assertIsNotNone(incompatible_reason(bundle))
        self.assertIsNotNone(activation_problem(bundle))

    def test_variable_schema_bundle_declaring_unique_targets_recent_is_rejected(self):
        for feature in ('unique_targets_recent', 'unique_targets_recent_was_missing'):
            with self.subTest(feature=feature):
                bundle = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['owner_is_other', feature])
                self.assertIsNotNone(incompatible_reason(bundle))
                self.assertIsNotNone(activation_problem(bundle))

    def test_both_violations_report_the_owner_is_other_error_first(self):
        # fixed error-priority order: structural error -> owner_is_other missing -> unique_targets_recent
        bundle = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['unique_targets_recent'])
        self.assertEqual('owner-aware production slot requires the owner_is_other feature',
                         incompatible_reason(bundle))
        self.assertEqual(incompatible_reason(bundle), activation_problem(bundle))

    def test_variable_schema_bundle_with_an_opaque_name_is_incompatible(self):
        bundle = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['f1', 'f2', 'f3', 'f4'])
        self.assertIsNotNone(incompatible_reason(bundle))
        self.assertIsNotNone(activation_problem(bundle))

    def test_fixed_2_contract_still_requires_the_exact_16(self):
        bundle = _Bundle('request', REQUEST_FEATURE_SCHEMA, ['owner_is_other'])  # too few
        self.assertIsNotNone(incompatible_reason(bundle))

    def test_unrecognized_schema_id_is_incompatible(self):
        bundle = _Bundle('request', 'made-up-schema/9', ['owner_is_other'])
        self.assertIsNotNone(incompatible_reason(bundle))

    def test_a_previously_active_or_directly_injected_bundle_gets_the_same_verdict(self):
        # no grandfathering: a bundle that is already set/active sees identical policy, not just new uploads
        already_active = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['unique_targets_recent', 'owner_is_other'])
        directly_injected = _Bundle('request', VARIABLE_REQUEST_FEATURE_SCHEMA, ['unique_targets_recent', 'owner_is_other'])
        self.assertEqual(incompatible_reason(already_active), incompatible_reason(directly_injected))
        self.assertEqual(activation_problem(already_active), activation_problem(directly_injected))
        self.assertIsNotNone(incompatible_reason(already_active))


class ProjectionCarriesExtraFeatureTests(unittest.TestCase):
    def test_project_requests_always_includes_unique_targets_recent(self):
        items = [{'event': {'time': '2026-12-04T00:00:00+00:00', 'request_id': 'r1',
                            'status': 200, 'response': {'bytes': 1}, 'request': {}},
                 'api_id': 'GET /x', 'actor': 'a', 'record_id': '5'}]
        projection = project_requests(items)[0]
        self.assertIn('unique_targets_recent', projection['features'])
        self.assertEqual(0, projection['features']['unique_targets_recent'])  # nothing seen before this one

    def test_second_distinct_target_for_the_same_actor_in_one_batch_increments_the_count(self):
        def item(rid, record_id, second):
            return {'event': {'time': f'2026-12-04T00:00:{second:02}+00:00', 'request_id': rid,
                              'status': 200, 'response': {'bytes': 1}, 'request': {}},
                    'api_id': 'GET /x', 'actor': 'a', 'record_id': record_id}
        projections = project_requests([item('r1', '5', 0), item('r2', '7', 1), item('r3', '5', 2)])
        self.assertEqual([0, 1, 2], [p['features']['unique_targets_recent'] for p in projections])


    def test_idless_key_is_stable_when_batch_local_target_count_changes(self):
        def item(second, record_id):
            return {'event': {'time': f'2026-12-04T00:00:{second:02}+00:00',
                              'status': 200, 'response': {'bytes': 1}, 'request': {}},
                    'api_id': 'GET /x', 'actor': 'pseudonym', 'record_id': record_id}
        previous, target = item(0, 'hashA'), item(1, 'hashB')
        alone = project_requests([target])[0]
        batched = project_requests([previous, target])[1]
        self.assertNotEqual(alone['features']['unique_targets_recent'],
                            batched['features']['unique_targets_recent'])
        self.assertEqual(alone['request_key'], batched['request_key'])

if __name__ == '__main__':
    unittest.main()
