import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const context = vm.createContext({
  safe: (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char])),
  kst: (value) => value,
});
vm.runInContext(fs.readFileSync(new URL('../ap_eye/ops/web/operations.js', import.meta.url), 'utf8'), context);
const render = (execution) => context.opsResults([{
  id: 'scan-1', username: 'admin', at: '2026-11-13T00:00:00Z',
  payload: { status: 'completed', state: 'open', result: { execution, target: 'local test', findings: [], requests_sent: 2 } },
}], 'scan', { role: 'viewer' });

assert.match(render({ scanner: 'configured', llm_used: false }), /설정 기반 두 계정 GET · 검사 중 AI: 사용 안 함/);
assert.match(render({ scanner: 'get_adapter', llm_used: true }), /GET 어댑터 · 검사 중 AI: 사용/);
assert.match(render(undefined), /검사 방식: 미기록 · 검사 중 AI: 미기록/);
assert.match(render({ scanner: 'get_adapter', llm_used: 'false' }), /검사 중 AI: 미기록/);
assert.match(render({ scanner: '<img src=x>', llm_used: null }), /&lt;img/);
assert.doesNotMatch(render({ scanner: '<img src=x>' }), /<img/);
assert.match(context.opsScanForm({ role: 'admin' }), /AI를 호출하지 않습니다/);
assert.match(context.opsScanForm({role:'admin'}), /ARTEX Worker/);
assert.match(context.opsScanForm({role:'admin'}), /모델 호출 상한/);
assert.match(render({scanner:'artex',llm_used:true}), /ARTEX Worker · 검사 중 AI: 사용/);
console.log('PASS: provenance, legacy unknowns, escaping and ARTEX form');
const preview = {plan_id: 'test-plan', warnings: ['짧은 보호 쿼리(page)', '<img src=x onerror=bad>']};
const html = context.opsScanPreview(preview);
assert.match(html, /role="alert"/);
assert.match(html, /짧은 보호 쿼리\(page\)/);
assert.match(html, /&lt;img/);
assert.doesNotMatch(html, /<img/);
assert.match(html, /test-plan/);
assert.doesNotMatch(context.opsScanPreview({plan_id:'public-only', warnings:[]}), /role="alert"/);
assert.doesNotMatch(context.opsScanPreview({plan_id:'older-server'}), /role="alert"/);
console.log('Scan preview: protected-query warnings, escaped operator input and optional warning list passed');
