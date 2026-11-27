"""The rule/ML route is rendered as its own element: never a false clean or confirmed claim."""
import subprocess
import unittest
from pathlib import Path


class RoutingUiTests(unittest.TestCase):
    def test_route_is_separate_from_rule_card_and_ml_badge(self):
        script = Path(__file__).with_name('routing_ui.mjs')
        result = subprocess.run(['node', str(script)], capture_output=True, text=True, encoding='utf-8',
                                timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_request_level_rows_coverage_and_privacy(self):
        script = Path(__file__).with_name('request_ml_ui.mjs')
        result = subprocess.run(['node', str(script)], capture_output=True, text=True, encoding='utf-8',
                                timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
