"""Optional browser check of the rule/ML route element (no server, no DB, synthetic fixture only).

Run from src/: python -m ap_eye.tests.run_routing_browser
Requires Playwright and an installed Chromium browser.
"""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'ops' / 'web'
RULE = {'api_id': 'GET /notes', 'status': 'ok', 'alert': False, 'signals': {}}
ML_HIT = {'status': 'ok', 'analyzer': 'ml_screening', 'anomalous': True, 'score': 0.9, 'threshold': 0.5, 'detail': {}}
ROUTES = {
    'suspect': {'state': 'suspect', 'reason': 'ml_hit', 'rule_state': 'clear', 'ml_state': 'hit', 'window_verified': False},
    'insufficient': {'state': 'insufficient', 'reason': 'ml_unusable', 'rule_state': 'clear', 'ml_state': 'error',
                     'window_verified': False},
    'no_signal': {'state': 'no_signal', 'reason': 'both_clear', 'rule_state': 'clear', 'ml_state': 'clear',
                  'window_verified': False},
    'unknown': None,
}


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page.set_content('<style>' + (WEB / 'app.css').read_text(encoding='utf-8') + '</style><div id="out"></div>')
        page.evaluate("window.safe = (v) => String(v ?? '').replace(/[&<>\"']/g, (c) => "
                      "({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));"
                      "window.kst = String; window.opsTime = () => 'now';")
        page.add_script_tag(content=(WEB / 'operations.js').read_text(encoding='utf-8'))
        for key, route in ROUTES.items():
            rows = [{'id': key, 'at': '2026-11-01T00:00:00Z', 'username': 'u',
                     'payload': {'origin': 'auto_window', 'result': RULE, 'ml_result': ML_HIT, 'routing': route}}]
            page.evaluate("([rows]) => { document.getElementById('out').innerHTML = "
                          "opsResults(rows, 'analysis', {role: 'viewer'}); }", [rows])
            routing = page.locator('[data-routing-state]')
            expect(routing).to_have_count(1)
            expect(routing).to_have_attribute('data-routing-state', key)
            # The route lives in the closed detail drawer's collapsed "기술 기록" section (#263).
            page.evaluate("() => { const d = document.querySelector('[data-result-drawer]'); "
                          "d.showModal(); d.querySelector('details.drawer-tech').open = true; }")
            expect(routing).to_be_visible()
            expect(page.locator('[data-ml-result]')).to_have_count(1)  # separate from the ML badge
            text = page.locator('#out').inner_text()
            for banned in ('BOLA 확정', '정상 확정', '안전'):
                assert banned not in routing.inner_text(), (key, banned)
            # The card keeps its own title and signal label (#263: ML hit labels it 이상 징후).
            assert 'GET /notes' in text and '이상 징후' in text, key
        page.locator('[data-routing-state]').screenshot(path=str(Path('.runtime') / 'routing-signal.png'))
        browser.close()
    print('routing browser check passed')


if __name__ == '__main__':
    Path('.runtime').mkdir(exist_ok=True)
    main()
