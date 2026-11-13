import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const context = vm.createContext({
  safe: (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[char])),
});
vm.runInContext(fs.readFileSync(new URL('../ap_eye/ops/web/operations.js', import.meta.url), 'utf8'), context);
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
