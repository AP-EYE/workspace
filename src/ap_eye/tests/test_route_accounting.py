import unittest

from scopeweaver_lab.routes_accounting import model_accounting


class AccountingTests(unittest.TestCase):
    def test_interrupted_inference_keeps_subtotal_but_not_total(self):
        row = {"isolation": {"llm_call_budget": {"admitted_calls": 2},
               "model_active_slots_before_forced_stop": 1,
               "llm_usage": [{"status": "ok", "input_tokens": 100, "output_tokens": 12},
                             {"status": "error", "input_tokens": 0, "output_tokens": 0}]}}
        result = model_accounting(row)
        self.assertEqual(result["observed_input_tokens"], 100)
        self.assertIsNone(result["total_input_tokens"])
        self.assertIsNone(result["unobserved_tokens"])
        self.assertIsNone(result["total_cost"])

    def test_missing_ledger_is_unknown(self):
        result = model_accounting({"isolation": {"llm_call_budget": {"admitted_calls": 3}}})
        self.assertIsNone(result["observed_input_tokens"])
        self.assertIsNone(result["ledger_rows"])
        self.assertFalse(result["complete_token_accounting"])

    def test_zero_admitted_calls_and_complete_ledger(self):
        result = model_accounting({"isolation": {"llm_call_budget": {"admitted_calls": 0}}})
        self.assertEqual(result["total_input_tokens"], 0)
        self.assertTrue(result["complete_token_accounting"])
        result = model_accounting({"isolation": {"llm_call_budget": {"admitted_calls": 1},
            "model_active_slots_before_forced_stop": 0,
            "llm_usage": [{"status": "ok", "input_tokens": 100, "output_tokens": 12}]}})
        self.assertEqual(result["total_output_tokens"], 12)
        self.assertTrue(result["complete_token_accounting"])


if __name__ == "__main__":
    unittest.main()
