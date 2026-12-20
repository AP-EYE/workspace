# Per-request ML migration: bundles, activation, rollback

Unit of ML screening is **one HTTP request**. Rules still evaluate completed 300 s actor x API windows;
only after a valid rule clear are that window's requests scored one by one. This is a screening signal, not a BOLA verdict.

## Feature contract `ap-eye.ml-request-features/2` (owner-aware; supersedes `/1`)
Sample: one completed request of one canonical `METHOD /templated/path`, `unit=request`. Response-derived
features make this **post-response screening**, not a pre-response authorization control.

Persisted `feature_order` (every key present; unknown = `-1`, never `null`):

| # | feature | definition |
|---|---|---|
| 1 | `response_bytes` | original response body bytes (any status) |
| 2 | `response_object_count` | fully captured JSON: top-level array length, object = 1 |
| 3 | `status_class` | HTTP status hundreds digit (1xx..5xx) |
| 4 | `duration_ms` | gateway-measured elapsed time |
| 5 | `request_bytes` | original request body bytes |
| 6 | `query_param_count` | non-empty `&` components of the query (repeats count; none = 0) |
| 7 | `record_sequential` | actor x API causal enumeration flag `1/0/-1` (`screening.features`, #189) |
| 8 | `owner_is_other` | response owner != login-linked requester `1/0/-1` (`screening.ownership`, #233) |

**Estimator input (16-dim)** = those eight values with `-1 -> 0`, then eight `<feature>_was_missing` 0/1 indicators
in the same order (`response_bytes_was_missing`, ..., `owner_is_other_was_missing`). The bundle's `features` list
carries these 16 names; persisted order and estimator order are checked by one shared test.
`response_bytes`, `status_class`, `duration_ms`, `request_bytes`, `query_param_count` are mandatory: if missing the
request is unscorable (held). `response_object_count`, `record_sequential`, `owner_is_other` may be `-1` and are
scored with their indicator. Invalid types (bool, null, NaN/Inf), out-of-range values, missing or **extra** keys are
unscorable. Unknown ownership is **never** "other", and a non-anomalous score with unknown ownership is *no ML signal*, not
"ownership verified". Actor/owner/record/token/path/timestamp/request ids are never model inputs.

**Honest limits.** `owner_is_other = 1` is close to isomorphic to a read-BOLA label where ownership is configured
and linked: a model that fires on it is the ownership rule re-expressed as a feature, not learned behaviour. No
hidden owner rule is added to make a model "succeed". Report owner-IN, owner-OUT (ablation), owner-rule and
sequence-only baselines separately; an IsolationForest is not guaranteed to flag an unseen owner value (a constant
owner column cannot be split on). `/1` four-feature bundles and owner-OUT ablation bundles
(`feature_schema=ap-eye.ml-request-features/2-ablation`) fail closed: they never score and cannot be activated.
Bundle format `schema_version=2` and the feature schema `/2` are different concepts.

**#318 object IDs from an owner query key (`screening-features/7`, `request-features/3`).** For an API whose
template has no path variable, the object ID is now the value of the reviewed owner rule's `query` key
(`features.request_object_id`, e.g. DVAPI `GET /api/getNote?username=`, VulnShop `GET /api/cart?user_id=`).
On such APIs `record_sequential` (#7) can now be 0/1 for numeric query IDs instead of always `-1`, and the extra
feature `unique_targets_recent` counts those IDs. APIs with a path variable are unchanged. The feature schema stays
`ap-eye.ml-request-features/2`: bumping it would make every existing bundle fail closed, and the bundles (#214
`vulnshop_request_bola_v1` in develop, `request_bola_multimodel_v1` in PR #327 under review) only cover
`GET /api/users/{id}`, whose values do not change, so they need **no retraining**. A new bundle for an API with an
owner `query` rule must be trained on post-#318 features. Measurement: `docs/research/2026-11-15-api-request-features/`
section 12.

## Privacy-safe capture (`gateway/evidence.js`, `nginx.evidence.conf`)
`log.js` persists redacted body content (its secret regex misses notes/email/card/owner ids) and `metadata.js`
captures no response data. `evidence.js` reads request/response bodies **transiently** in njs and writes only: byte
sizes, JSON object count, query-param count and query presence, token fingerprints (Authorization scheme prefix
stripped, same rule as the login-response token), owner/login/self-user pseudonyms from one domain, reviewed
self-endpoint credential fingerprints, owner status (`public` = shared-excluded),
IP/UA fingerprints+kinds, an opaque correlation id and the raw path (needed for `record_sequential`, which is computed
in `normalize_events` from the numeric id before it is discarded and only the flag is stored). Bodies, query values
and names, emails, notes, cards, hashes, raw owner ids, coordinates, arbitrary and response headers never reach
`access.log`. The versioned `evidence` extension (`ap-eye.request-evidence/1`) is re-validated by
`collector.gateway` and consumed by `ownership.py`/`ml_request_adapter`; the reduced body is logged as `derived`,
never `full`. Residual: the request path itself is logged (as by `metadata.js`); a path that embeds a secret or an
email is not redacted. `EvidenceRealNginxTests` ran the capture against a real `nginx:1.31.5-alpine` + njs container
(request id, measurements and hostile-marker absence checked in the log file and container output); Filebeat/ES were not
run in this change.

### Compatibility and privacy of existing logs ([#345](https://github.com/AP-EYE/workspace/issues/345))

The v1 change is additive. New records can contain `request.query_present` and a `self` pair made only
from the request credential fingerprint and self-response user pseudonym. Existing
`ap-eye.request-evidence/1` records remain valid without either field. Their missing `self` remains an
unknown identity and is never reconstructed from current settings. The collector also accepts valid v1
evidence without a `config` mark and leaves that mark absent. A missing mark does not establish which
settings produced the record, so saved settings do not accept it. The environment policy can explicitly
accept an unmarked record because it also accepts its own marked shared-file records.

The first stage and session summary use a `self` pair only when all of these are true: the active reviewed
configuration still contains the matching `selves` route, the evidence `config` mark is accepted by that
configuration, the stored credential equals the request actor, and the response is successful. For
`query_absent: true`, the gateway stores only a boolean query-presence flag. `true` or a missing flag fails
closed; the query text is never persisted.

The [collector](../src/ap_eye/collector/gateway.py) copies only recognized evidence fields.
An unsupported schema, malformed configuration mark or missing required section yields
`evidence=None` on an otherwise valid event. This rule applies to the evidence extension only.
It does not sanitize the raw path or remove data from older full-body logs.

From `src/`, run
`python -m unittest -v ap_eye.tests.test_gateway_request_metadata.EvidenceOwnershipTests
ap_eye.tests.test_gateway_request_metadata.EvidenceLeakTests ap_eye.tests.test_stage2_ownership_config`
with Node.js installed. The synthetic profile cases cover Authorization and cookie credentials, query-presence
failure, configuration revision mismatch, full-body/derived identity parity, and absence of raw authorization,
cookie, user ID, email and body markers. The Node.js gateway tests use a mocked njs request. They do not by
themselves prove the deployed Filebeat/Elasticsearch retention state.

## Bundles
- Schema 2 carries `unit='request'` and `feature_schema`. Schema 1 (aggregate-window 4D/17D) is rejected at load
  with an explicit "legacy aggregate-window" error. A schema-2 bundle labelled `unit='window'` loads, but is not
  servable and cannot be activated.
- `train_ml_screening --input` with `requests` trains a request model. With legacy `baseline_windows` it can only
  produce `unit=window` (never relabelled as request).
- `train_ml_screening --input` with `requests` requires a `split_manifest` (`train`/`calibration`/`evaluation` request keys,
  disjoint), a single `api_id`, only `/2` projections (no labels/extra keys) and reports excluded requests.
- A model trained here is **unvalidated**; no accuracy or threshold claim exists.

## Activation / rollback (registry rows and pointers are not rewritten by this change)
- Existing stored legacy models stay in the registry untouched; they remain listable/deletable.
- `activate` re-verifies the stored bundle: legacy window bundles, `/1` request bundles and ablation experiments are refused (409 invalid, or 400 incompatible).
- If the active pointer already references a legacy bundle, nothing is rewritten; request scoring reports
  `unavailable/incompatible_model` and the route is held (`ml_unusable`), never clear. Rolling back to a legacy
  model therefore cannot restore scoring: activate an older **request** bundle, or use the default (no model ->
  `unavailable/no_request_model`, held). There is no placeholder fallback.

## Completeness and interpretation
`window_verified` remains False for import, replay, and auto-ingest because the available `last_seen` field
is an event timestamp, not a producer-provided ingestion watermark. It must not be promoted to True based on
`last_seen >= window end`: a late-written older event can still arrive. Two valid clears route to
`no_signal/both_clear` regardless of this metadata, consistent with the sequential routing policy; this
means no screening signal was observed **in the supplied input**, not that the window is complete or that
BOLA/IDOR is absent. Rule or ML hits remain `suspect`. Unusable rules/ML and mismatched or missing request
projections remain `insufficient` and cannot be treated as clear. A future complete-window guarantee
requires a producer watermark or a tested lateness policy; neither is implemented here.

## Coverage limits
- Only the latest completed window per actor x API is evaluated per import; omitted windows/requests are
  recorded as `request_coverage` and are not scored or claimed clear.
- Anonymous requests (no actor) are excluded; historical normalized events cannot be projected (metadata was dropped).
- DB integration (evaluate_import / replay endpoint / stage2 enqueue, auto-ingest, model upload/activation) ran against a
  disposable PostgreSQL `*_test` database. This is a contract/integration check only: thresholds stay
  `threshold_validated=false` and no detection-quality or BOLA-recall claim is made.

## ML mode switch: window compatibility (default) vs explicit request mode
`AP_EYE_ML_MODE` selects the ONE ML route used after a valid rule clear. It is read on every evaluation (no cache), by
`evaluate_import` and by manual replay through the same `route_window`, and the resolved value is stored as `ml_mode` on
every saved analysis (changing it revises the saved record; `input_digest` stays mode-independent).

| value | route after a valid rule clear | notes |
|---|---|---|
| `window` (default / unset) | pre-existing aggregate-window route (shared placeholder IForest, or a legacy active window model) | pipeline-wiring placeholder only; no request projection or /2 model is read. An active /2 model is not a window model: it yields `error` -> held |
| `request` | per-request `/2` scoring with the active compatible model only | no model / legacy or incompatible model / missing projection -> `unavailable` -> held (`ml_unusable`) |
| anything else | none | `error` -> held; `ml_mode` is stored as `invalid` |

Invariants: a rule hit never runs ML in either mode (`not_run/rule_hit`); a missing or unusable ML result is held,
never clear; there is no automatic window->request or request->window fallback and no default request model.
The UI "ML 모드" row shows the stored mode of that record (window = `구간 호환 모드`, request = `요청 단위 모드`).

Reproducible activation (no DB is touched by this change):
1. Keep `AP_EYE_ML_MODE` unset (or `window`): behaviour is unchanged from before the per-request PR.
2. Train and upload a `/2` request bundle (`train_ml_screening --input` with `requests` + `split_manifest`), validate it
   out of band, then activate it in the model registry (activation re-verifies the `/2` contract).
3. Set `AP_EYE_ML_MODE=request` in the service environment and restart; new imports/replays are scored per request.
4. Roll back: set `AP_EYE_ML_MODE=window` (or unset) and restart. Records saved under `request` keep their stored `ml_mode`.

### Isolated integrated service (`scripts/service.py`)
Only `src/docker-compose.service.yml` wires this in; the shared `docker-compose.yml`, `docker-compose.demo.yml` and
`nginx.conf` keep the `window` default and the `log.js` gateway.
- `ops` runs with `AP_EYE_ML_MODE=request`. No request model is active by default: without one, windows are held
  (`unavailable`), never cleared.
- `gateway` mounts `nginx.evidence.conf` (as the nginx template), `evidence.js` and `origin.js`, keeps the reputation
  includes/mounts, and answers with the same ID on `X-Request-ID` and the older `X-AP-EYE-Request-ID`; the access-log
  line carries that ID as `request_id`. Upstream headers of those names are hidden.
- The gateway reads ownership as a JSON **string** in `AP_EYE_OWNERSHIP`; `ops` reads the same repo file
  (`examples/ownership-vulnshop.json`) by path. The launcher validates the file, compacts it and passes it through the
  environment variable `AP_EYE_SERVICE_GATEWAY_OWNERSHIP` (never printed; it holds no secrets, only JSON Pointers).
- #288: while the dashboard's ownership switch is on, `ops` writes the saved version to the shared volume
  `ownership_share` (`AP_EYE_OWNERSHIP_SHARE`, ops writes) and the gateway reads it on every request
  (`AP_EYE_OWNERSHIP_FILE`, read-only), so no restart is needed. Without the file the gateway keeps using
  `AP_EYE_OWNERSHIP`. See `docs/research/2026-11-25-owner-field-suggestion/` section 11.
- `python scripts/service.py verify-ml` (also run by `up` and `verify`) runs `ap_eye.tests.run_service_ml_smoke` in the
  ops container: it trains a tiny fixture `/2` model on synthetic data, uploads and activates it in the service's own test
  scope (`ap_eye_demo_test`, source `AP_EYE_OPS_TEST_SOURCE`), sends one login + one own-profile read through the real
  gateway (rule-clear: the service rule needs two objects), and reads back the persisted analysis: score, threshold, model
  id/digest, coverage counts and the request ID (header = log line = analysis anchor). It then restores the previous
  active-model selection and deletes the fixture. The report is `.runtime/service/last-ml-check.json`.
  This proves plumbing only: the fixture's score is not a detection-quality result and the fixture is never a default.
