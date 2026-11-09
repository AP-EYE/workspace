"""Frozen pre-#141 calibrated rule snapshot for compatibility tests."""
from pathlib import Path

from ap_eye.analyzers.rule_config import load_rules


def legacy_rules() -> dict:
    return load_rules(Path(__file__).with_name('fixtures') / 'legacy_rules.json')
