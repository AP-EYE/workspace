"""Rule editor UI helpers are exercised with Node in the platform test suite."""
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from ap_eye.analyzers.rule_config import validate_rules
from ap_eye.tests.sample_rules import fixed_rules as load_rules


class RuleEditorUiTests(unittest.TestCase):
    def test_add_rule_and_form_controls(self):
        script = Path(__file__).with_name('rule_editor_ui.mjs')
        result = subprocess.run(['node', str(script)], capture_output=True, text=True, encoding='utf-8',
                                timeout=20, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rule_purpose_is_validated_and_persistable(self):
        config = deepcopy(load_rules())
        config['rules']['many_objects']['description'] = '짧은 구간에 여러 객체를 조회'
        self.assertEqual(validate_rules(config)['rules']['many_objects']['description'], '짧은 구간에 여러 객체를 조회')
        for purpose in ('', 'x' * 201, 12):
            config['rules']['many_objects']['description'] = purpose
            with self.assertRaises(ValueError):
                validate_rules(config)


if __name__ == '__main__':
    unittest.main()
