"""Rule editor UI helpers are exercised with Node in the platform test suite."""
import subprocess
import unittest
from pathlib import Path


class RuleEditorUiTests(unittest.TestCase):
    def test_add_rule_and_form_controls(self):
        script = Path(__file__).with_name('rule_editor_ui.mjs')
        result = subprocess.run(['node', str(script)], capture_output=True, text=True,
                                timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
