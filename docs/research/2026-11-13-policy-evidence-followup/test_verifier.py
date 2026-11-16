"""Synthetic regression/positive controls, not model evaluation or new findings."""
import unittest
from pathlib import Path

from baseline import load_baseline
from verifier import exact_matches, exact_verified, gated_decision, scope_certificate


def sample(source):
    body = {i: line for i, line in enumerate(source.splitlines(), 1)}
    return {'sample.py': body}, body


def claims(fetch, user='no', visibility='no', client='no', denial='no', quote=None):
    result = {n: {'answer': v, 'quotes': []} for n, v in enumerate(
        ('yes', user, visibility, client, denial), 1)}
    result[1]['quotes'] = [fetch]
    if quote:
        for n, text in quote.items():
            result[n]['quotes'] = [text]
    return result


class VerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.legacy = load_baseline(Path(__file__).resolve().parent / '.cache')

    def test_file_line_collision_and_order(self):
        a, b = 'return Item.objects.filter(user=request.user)', 'return object'
        sent = {'a.py': {10: a}, 'b.py': {10: b}}
        self.assertEqual(self.legacy['verified']([a], sent), [])
        self.assertEqual(exact_verified([a, b], sent), [a, b])
        self.assertEqual(exact_verified([a, b], dict(reversed(list(sent.items())))), [a, b])

    def test_operator_inversion(self):
        sent = {'a.py': {1: 'if owner_id == user_id:'}}
        quote = 'if owner_id != user_id:'
        self.assertTrue(self.legacy['verified']([quote], sent))
        self.assertFalse(exact_verified([quote], sent))

    def test_short_substring(self):
        sent = {'a.py': {1: 'return Item.objects.filter(user=request.user)'}}
        self.assertTrue(self.legacy['verified'](['user'], sent))
        self.assertFalse(exact_verified(['user'], sent))

    def test_string_whitespace_is_not_normalized(self):
        sent = {'a.py': {1: 'return "owner  only"'}}
        self.assertTrue(self.legacy['verified'](['return "owner only"'], sent))
        self.assertFalse(exact_verified(['return "owner only"'], sent))

    def test_full_multiline_statement_and_indentation(self):
        sent = {'a.py': {1: 'return Item.objects.filter(', 2: '    user=self.request.user', 3: ')'}}
        self.assertTrue(exact_matches('return Item.objects.filter(user=self.request.user)', sent))

    def test_gaps_and_other_files_cannot_complete_a_quote(self):
        self.assertFalse(exact_matches('return object', {'a.py': {1: 'return', 3: 'object'}}))
        self.assertFalse(exact_matches('return object', {'a.py': {1: 'return'}, 'b.py': {2: 'object'}}))

    def test_wrong_line_cannot_shift_across_blank(self):
        sent = {'a.py': {174: '', 175: 'return object'}}
        self.assertFalse(exact_matches('174: return object', sent))
        self.assertTrue(exact_matches('175: return object', sent))

    def test_target_scope_excludes_context(self):
        sent = {'a.py': {1: 'return public', 9: 'return secret'}}
        self.assertFalse(exact_verified(['return secret'], sent, {1: 'return public'}))

    def test_unrelated_real_lookup_is_not_user_check(self):
        sent, body = sample('def get_queryset(self):\n    return Item.objects.all()')
        quote = 'return Item.objects.all()'
        items = claims(quote, user='yes', quote={2: quote})
        self.assertEqual(self.legacy['decide'](items, sent, body)['coarse'], 'restricted')
        result = gated_decision(items, sent, body, 'sample.py')
        self.assertEqual(result['facts']['2'], 'unknown')
        self.assertEqual(result['coarse'], 'unclear')

    def test_swagger_empty_result_is_not_permission_denial(self):
        sent, body = sample("def get_queryset(self):\n    if getattr(self, 'swagger_fake_view', False):\n        return Item.objects.none()\n    return Item.objects.all()")
        items = claims('return Item.objects.all()', denial='yes', quote={5: 'return Item.objects.none()'})
        self.assertEqual(self.legacy['decide'](items, sent, body)['coarse'], 'restricted')
        self.assertEqual(gated_decision(items, sent, body, 'sample.py')['coarse'], 'unclear')

    def test_unknown_visibility_is_not_open(self):
        sent, body = sample('def get_queryset(self):\n    return Item.objects.all()')
        items = claims('return Item.objects.all()', visibility='unknown')
        self.assertEqual(self.legacy['decide'](items, sent, body)['coarse'], 'open')
        self.assertEqual(gated_decision(items, sent, body, 'sample.py')['coarse'], 'unclear')

    def test_negative_answers_need_supported_complete_scope(self):
        sent, body = sample('def get_queryset(self):\n    authorize(self.request)\n    return Item.objects.all()')
        items = claims('return Item.objects.all()')
        self.assertEqual(self.legacy['decide'](items, sent, body)['coarse'], 'open')
        self.assertEqual(gated_decision(items, sent, body, 'sample.py')['coarse'], 'unclear')

    def test_missing_answer_abstains(self):
        sent, body = sample('def get_queryset(self):\n    return Item.objects.all()')
        items = claims('return Item.objects.all()')
        del items[5]
        self.assertEqual(gated_decision(items, sent, body, 'sample.py')['coarse'], 'unclear')

    def test_supported_open_positive_control_is_not_bola(self):
        # This synthetic endpoint may intentionally list public items.
        sent, body = sample('def get_queryset(self):\n    return PublicItem.objects.all()')
        result = gated_decision(claims('return PublicItem.objects.all()'), sent, body, 'sample.py')
        self.assertEqual(result['coarse'], 'open')
        self.assertIsNone(result['security_outcome'])

    def test_supported_owner_filter_positive_control(self):
        quote = 'return Item.objects.filter(user=self.request.user)'
        sent, body = sample('def get_queryset(self):\n    ' + quote)
        result = gated_decision(claims(quote, user='yes', quote={2: quote}), sent, body, 'sample.py')
        self.assertEqual(result['coarse'], 'restricted')
        self.assertEqual(result['facts']['5'], 'unknown')

    def test_normal_public_filter_is_visibility_not_owner(self):
        quote = 'return Item.objects.filter(is_public=True)'
        sent, body = sample('def get_queryset(self):\n    ' + quote)
        result = gated_decision(claims(quote, visibility='yes', quote={3: quote}), sent, body, 'sample.py')
        self.assertEqual(result['facts']['2'], 'no')
        self.assertEqual(result['facts']['3'], 'yes')
        self.assertEqual(result['coarse'], 'restricted')
        self.assertIsNone(result['security_outcome'])

    def test_shared_public_and_user_conditions_are_distinct(self):
        quote = 'return Item.objects.filter(user=self.request.user, is_public=True)'
        sent, body = sample('def get_queryset(self):\n    ' + quote)
        result = gated_decision(claims(quote, user='yes', visibility='yes', quote={2: quote, 3: quote}), sent, body, 'sample.py')
        self.assertEqual([result['facts'][q] for q in ('2', '3')], ['yes', 'yes'])

    def test_client_supplied_user_cannot_get_a_scope_certificate(self):
        sent, body = sample("def get_queryset(self):\n    return Item.objects.filter(user=self.request.query_params['user'])")
        self.assertFalse(scope_certificate(body, 'sample.py')['supported'])

    def test_cache_early_return_and_helper_are_not_covered(self):
        _, cache = sample('def get_queryset(self):\n    if cached_data is not None:\n        return cached_data\n    return Item.objects.all()')
        _, helper = sample('def get_queryset(self):\n    return visible_items(self.request)')
        self.assertFalse(scope_certificate(cache, 'sample.py')['supported'])
        self.assertFalse(scope_certificate(helper, 'sample.py')['supported'])

    def test_real_denial_and_server_error_are_not_auto_classified(self):
        # Exact source presence alone does not infer the reason for a response.
        for status in (403, 500):
            quote = f'return Response(status={status})'
            sent, body = sample('def get_queryset(self):\n    ' + quote)
            self.assertTrue(exact_matches(quote, sent))
            result = gated_decision(claims(quote, denial='yes', quote={5: quote}), sent, body, 'sample.py')
            self.assertEqual(result['coarse'], 'unclear')

    def test_shared_or_policy_is_explicitly_out_of_scope(self):
        _, body = sample('def get_queryset(self):\n    return Item.objects.filter(Q(user=self.request.user) | Q(is_public=True))')
        self.assertFalse(scope_certificate(body, 'sample.py')['supported'])

    def test_ellipsis_does_not_reconstruct_source(self):
        self.assertFalse(exact_matches('return Item.objects.filter(...)', {'a.py': {1: 'return Item.objects.filter(user=self.request.user)'}}))

    def test_decorator_or_default_argument_can_change_behavior(self):
        for source in ('@replace\ndef get_queryset(self):\n    return Item.objects.all()',
                       'def get_queryset(self=other):\n    return Item.objects.all()'):
            _, body = sample(source)
            self.assertFalse(scope_certificate(body, 'sample.py')['supported'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
