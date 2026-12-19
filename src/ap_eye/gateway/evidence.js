// 요청 증거 게이트웨이(/2 owner-aware 요청 단위 ML, 계획 3절): log.js의 본문 캡처 방식을 쓰되, 본문·쿼리 값·헤더 원문은
// access.log에 그대로 쓰지 않는다. 요청·응답 본문은 일시적으로 읽어 숫자와 지문만 뽑고 버린다.
// #295 AP_EYE_PREFIX_PREVIEWS=1이면 비밀번호류의 앞 3글자 + 고정 ***를 별도 masked 필드로 전달한다.
//
// 기본으로 남기는 것: 요청 시각·메서드·경로·상태·소요시간, 요청/응답 본문 바이트, 쿼리 파라미터 개수, 응답 JSON 객체 수,
//   토큰 지문(Authorization에서 "Bearer " 같은 방식 이름을 뗀 값과 로그인 응답의 token, 같은 지문 규칙),
//   소유자·로그인·자기 조회 사용자 가명(같은 가명 도메인), 자기 조회 요청 인증 지문, 쿼리 존재 여부,
//   공개/공유 제외 상태, IP·UA 지문과 종류, 불투명한 상관 ID.
// 전체 본문, 이메일·메모·카드, 원본 소유자 ID, 좌표, 임의 헤더는 버린다. 부분 미리보기는 설정한 경우만 남긴다.
// record_sequential은 여기서 계산하지 않는다: 원본 숫자 ID가 필요하므로 경로에서 수집기(screening.features)가 계산한다.
// 설정: AP_EYE_LOG_KEY(지문 키, 없으면 지문·소유자 증거는 null/no_owner), AP_EYE_OWNERSHIP(ownership.py와 같은 JSON, 선택),
//   AP_EYE_OWNERSHIP_FILE(#288, 선택: 운영 서버가 쓰는 공유 파일 경로. 파일이 있으면 AP_EYE_OWNERSHIP 대신 이 파일을 쓴다).
//   공유 파일 설정으로 만든 줄에는 그 설정의 버전 표시(evidence.config, revision 앞 12자)를 남긴다(#317 리뷰).
// 형식은 collector.gateway.EVIDENCE_SCHEMA가 다시 검증한다. 설정 예: nginx.evidence.conf

import origin from 'origin.js';  // IP·UA 지문과 종류(#188)
import log from 'log.js';  // #295 일반 로그와 같은 부분 마스킹 규칙

const crypto = require('crypto');
const fs = require('fs');

const EVIDENCE_SCHEMA = 'ap-eye.request-evidence/1';
const BODY_LIMIT = 65536;  // 응답 본문을 읽는 최대 길이. 넘으면 객체 수·소유자는 알 수 없다(null / no_body), 바이트 수는 안다
const JSON_TYPE = /json/i;
const MAX_OWNERS = 64;
const SESSION_COOKIE = /(?:^(?:jsessionid|phpsessid)|(?:^|[._-])(?:session(?:id)?|sess(?:id)?|sid))$/i;

// 지문. 같은 값이면 같은 지문. 키가 없으면 null (log.js와 같은 규칙: hmac: + 16 hex)
function print(text) {
    const key = process.env.AP_EYE_LOG_KEY;
    return key ? 'hmac:' + crypto.createHmac('sha256', key).update(text).digest('hex').slice(0, 16) : null;
}

// 소유자·로그인 사용자 ID는 같은 도메인으로 가명화한다: 같은 원본 ID <=> 같은 가명
function pseudonym(value) {
    return print('id:' + String(value));
}

// 쿠키는 이름별 지문(log.js와 같은 규칙). 빈 값은 빈 문자열
function cookieFingerprints(text) {
    const out = {};
    text.split(';').forEach(function (part) {
        const cut = part.indexOf('=');
        const name = cut < 0 ? '' : part.slice(0, cut).trim();
        const value = (cut < 0 ? part : part.slice(cut + 1)).trim();
        out[name] = value ? (print(value) || '***') : '';
    });
    return out;
}

// 인증 헤더 지문: "Bearer abc" -> print("abc"). 로그인 응답의 token 지문과 같아야 한 사용자로 이어진다
function authorizationFingerprint(value) {
    if (typeof value !== 'string' || !value) {
        return null;
    }
    return print(value.replace(/^[A-Za-z][\w-]*\s+/, ''));
}

// collector.gateway._actor와 같은 요청자 표현. 원문은 받지 않고 이미 지문화한 헤더만 조합한다.
function requestCredential(headers) {
    if (headers.authorization) return headers.authorization;
    const cookies = headers.cookie;
    if (cookies === null || typeof cookies !== 'object' || Array.isArray(cookies)) return null;
    const all = Object.keys(cookies);
    const sessions = all.filter(function (name) { return SESSION_COOKIE.test(name); });
    const names = (sessions.length ? sessions : all).filter(function (name) { return cookies[name]; }).sort();
    if (!names.length || names.some(function (name) { return !String(cookies[name]).startsWith('hmac:'); })) return null;
    return names.map(function (name) { return name + '=' + cookies[name]; }).join('; ');
}

// 요청 본문 바이트: 명시적 Content-Length 하나, 아니면 HTTP/1 틀(본문 없음 = 0). chunked는 메모리에 받은 길이, 없으면 모름(null)
function requestBodyBytes(r) {
    const raw = r.rawHeadersIn || [];
    let lengths = 0;
    let encoded = false;
    for (let i = 0; i < raw.length; i++) {
        const name = String(raw[i][0]).toLowerCase();
        if (name === 'content-length') lengths++;
        if (name === 'transfer-encoding') encoded = true;
    }
    if (encoded) {
        const text = r.variables.request_body;
        return text ? Buffer.from(text).length : null;
    }
    if (lengths > 1) return null;
    if (lengths === 1) {
        const text = String(r.headersIn['Content-Length']).trim();
        return /^[0-9]{1,12}$/.test(text) ? Number(text) : null;
    }
    return /^HTTP\/1\.[01]$/.test(String(r.variables.server_protocol || '')) ? 0 : null;
}

// 쿼리 파라미터 수: 비어 있지 않은 &-조각 수(같은 이름 반복은 따로 센다). 쿼리가 없으면 0
function queryParamCount(uri) {
    const cut = uri.indexOf('?');
    if (cut < 0) return 0;
    return uri.slice(cut + 1).split('&').filter(function (part) { return part.length > 0; }).length;
}

// 값은 버리고 쿼리 구분자 존재 여부만 남긴다. query_absent 규칙은 '?'만 있어도 실패 폐쇄한다.
function queryPresent(uri) {
    return uri.indexOf('?') >= 0;
}

// 불투명 상관 ID: 정규 UUID 또는 32 hex만 받는다. 토큰·경로·자유 텍스트는 버린다. 없으면 nginx $request_id, 그것도 아니면 null
const OPAQUE_ID = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/;
// nginx의 $request_id는 이름으로 읽으면(설정에서 쓰지 않은 변수) 읽을 때마다 새 값이 만들어진다. 헤더 응답(X-Request-ID)과
// access.log 줄이 같은 ID를 가지도록 처음 고른 값을 js_var $ap_eye_rid에 고정한다(실제 nginx 1.31 + njs에서 확인).
function requestId(r) {
    const stored = r.variables.ap_eye_rid;
    if (typeof stored === 'string' && OPAQUE_ID.test(stored)) return stored;
    const candidates = [r.headersIn['X-Request-ID'], r.variables.request_id];
    for (let i = 0; i < candidates.length; i++) {
        const value = candidates[i];
        if (typeof value === 'string' && OPAQUE_ID.test(value.toLowerCase())) {
            const chosen = value.toLowerCase();
            r.variables.ap_eye_rid = chosen;
            return chosen;
        }
    }
    return null;
}

// ---- 소유권 설정: screening/ownership.py와 같은 의미(JSON Pointer, {name} 경로, items/visibility/public) ----

function pointerValue(document, pointer) {
    let value = document;
    const tokens = pointer ? pointer.split('/').slice(1) : [];
    for (let i = 0; i < tokens.length; i++) {
        const token = tokens[i].replace(/~1/g, '/').replace(/~0/g, '~');
        if (Array.isArray(value)) {
            if (/^(0|[1-9][0-9]*)$/.test(token) && Number(token) < value.length) {
                value = value[Number(token)];
            } else {
                return {found: false};
            }
        } else if (value !== null && typeof value === 'object' && Object.prototype.hasOwnProperty.call(value, token)) {
            value = value[token];
        } else {
            return {found: false};
        }
    }
    return {found: true, value: value};
}

// ID 값은 비어 있지 않은 문자열이나 안전한 정수만. bool·null·객체·목록·실수는 ID가 아니다
function scalar(value) {
    if (typeof value === 'string') return value === '' ? null : value;
    if (typeof value === 'number' && Number.isSafeInteger(value)) return String(value);
    return null;
}

function routePattern(key) {
    const cut = key.indexOf(' ');
    const method = cut < 0 ? '' : key.slice(0, cut).toUpperCase();
    const path = cut < 0 ? '' : key.slice(cut + 1);
    if (!method || path.charAt(0) !== '/') return null;
    const body = path.split(/(\{[^{}/]+\})/).map(function (part) {
        return /^\{[^{}/]+\}$/.test(part) ? '[^/]+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }).join('');
    return {method: method, pattern: new RegExp('^' + body + '$')};
}

function findRule(table, method, path) {
    const keys = Object.keys(table || {});
    for (let i = 0; i < keys.length; i++) {
        const route = routePattern(keys[i]);
        if (route && route.method === method && route.pattern.test(path)) return table[keys[i]];
    }
    return null;
}

function parseOwnership(text) {
    if (!text) return {};
    try {
        const config = JSON.parse(text);
        return config !== null && typeof config === 'object' && !Array.isArray(config) ? config : {};
    } catch (e) {
        return {};  // 설정이 깨졌으면 소유권 증거 없음(not_configured). 추측하지 않는다
    }
}

// #288: 운영 서버는 대시보드에서 저장한 설정을 쓰는 동안(소유자 판정 스위치 켬) 그 설정을 AP_EYE_OWNERSHIP_FILE에 쓰고,
// 쓰지 않을 때는 파일을 지운다. 요청마다 파일을 읽으므로 nginx를 다시 띄우지 않아도 다음 요청부터 바뀐다.
// 파일이 없으면 지금처럼 AP_EYE_OWNERSHIP을 쓴다. 운영 서버는 임시 파일을 쓴 뒤 이름을 바꾸므로 반쯤 쓴 파일은 읽지 않는다.
// 한도는 ownership_settings.SHARE_LIMIT과 같다. 운영 서버가 이보다 큰 설정은 저장하지 않고 파일에도 쓰지 않는다(#317 리뷰).
const OWNERSHIP_FILE_LIMIT = 65536;
function loadOwnership() {
    const path = process.env.AP_EYE_OWNERSHIP_FILE;
    if (path) {
        let text = null;
        try {
            text = fs.readFileSync(path, 'utf8');
        } catch (e) {
            text = null;  // 파일이 없으면(스위치 끔) 환경 변수 설정
        }
        if (text !== null) return text.length <= OWNERSHIP_FILE_LIMIT ? parseOwnership(text) : {};
    }
    return parseOwnership(process.env.AP_EYE_OWNERSHIP);
}

// #317 리뷰: 이 줄의 소유자·로그인 증거를 만든 설정의 버전 표시(ownership_settings.config_mark와 같은 revision 앞 12자).
// 운영 서버가 공유 파일에 넣은 revision만 쓴다. 환경 변수 설정·깨진 값이면 null(표시 없음). 수집기는 읽는 시점에
// 쓰는 설정과 표시가 다른 줄의 소유자 증거를 쓰지 않는다. 그래서 설정을 바꾸기 전에 남은 줄이 새 설정의 근거로 섞이지 않는다.
const REVISION = /^[0-9a-f]{64}$/;
function configMark(config) {
    return typeof config.revision === 'string' && REVISION.test(config.revision) ? config.revision.slice(0, 12) : null;
}

// 로그인 응답이 발급한 세션 쿠키 값. 설정한 이름의 Set-Cookie가 정확히 하나이고 형식이 맞을 때만, 아니면 null(알 수 없음)
const MAX_COOKIE = 4096;
function issuedCookie(headers, name) {
    if (!Array.isArray(headers) || !name) return null;
    let found = null;
    let count = 0;
    for (let i = 0; i < headers.length; i++) {
        if (typeof headers[i] !== 'string') return null;
        const first = headers[i].split(';')[0];
        const cut = first.indexOf('=');
        if (cut < 0 || first.slice(0, cut).trim() !== name) continue;
        count++;
        found = first.slice(cut + 1).trim();
    }
    return count === 1 && found && found.length <= MAX_COOKIE ? found : null;
}

// 응답 본문에서 (객체 수, 소유자 가명들, 상태, 로그인·자기 조회 증거). 본문은 여기서만 쓴다.
function derive(method, path, status, text, complete, config, setCookies, credential, hasQuery) {
    const evidence = {objects: null, owners: [], status: 'not_configured', login: null, self: null};
    let body = null;
    if (complete && text) {
        try {
            const parsed = JSON.parse(text);
            if (parsed !== null && typeof parsed === 'object') body = parsed;
        } catch (e) {
            body = null;
        }
    }
    if (body !== null) evidence.objects = Array.isArray(body) ? body.length : 1;
    const success = status >= 200 && status <= 299;
    const rule = findRule(config.owners, method, path);
    if (rule && typeof rule.owner === 'string') {
        if (!success) {
            evidence.status = 'no_success';
        } else if (body === null) {
            evidence.status = 'no_body';
        } else {
            let items = null;
            if (rule.items) {
                const found = pointerValue(body, rule.items);
                items = found.found && Array.isArray(found.value) ? found.value : null;
            } else {
                items = [body];
            }
            if (items === null) {
                evidence.status = 'no_owner';
            } else {
                const publicValues = Array.isArray(rule.public) ? rule.public.map(String) : [];
                let publicCount = 0;
                const seen = {};
                items.forEach(function (item) {
                    if (rule.visibility && publicValues.length) {
                        const visible = pointerValue(item, rule.visibility);
                        const marker = visible.found ? scalar(visible.value) : null;
                        if (marker !== null && publicValues.indexOf(marker) >= 0) {
                            publicCount++;
                            return;
                        }
                    }
                    const found = pointerValue(item, rule.owner);
                    const owner = found.found ? scalar(found.value) : null;
                    const printed = owner === null ? null : pseudonym(owner);
                    if (printed !== null) seen[printed] = true;
                });
                const ids = Object.keys(seen).sort().slice(0, MAX_OWNERS);
                evidence.owners = ids;
                evidence.status = ids.length ? 'ok' : (publicCount ? 'public' : 'no_owner');
            }
        }
    }
    const login = findRule(config.logins, method, path);
    if (login && typeof login.user === 'string' && success && body !== null && !Array.isArray(body)) {
        const user = pointerValue(body, login.user);
        const userId = user.found ? scalar(user.value) : null;
        let credential = null;
        if (typeof login.token === 'string' && typeof login.cookie !== 'string') {
            const token = pointerValue(body, login.token);
            if (token.found && typeof token.value === 'string' && token.value) credential = token.value;
        } else if (typeof login.cookie === 'string' && typeof login.token !== 'string') {
            credential = issuedCookie(setCookies, login.cookie);  // 쿠키 값은 지문으로만 쓰고 버린다
        }
        if (credential !== null && userId !== null) {
            const credentialPrint = print(credential);
            const userPrint = pseudonym(userId);
            if (credentialPrint && userPrint) evidence.login = {token: credentialPrint, user: userPrint};
        }
    }
    const selfRule = findRule(config.selves, method, path);
    if (selfRule && typeof selfRule.user === 'string'
            && (selfRule.query_absent === undefined || typeof selfRule.query_absent === 'boolean')
            && success && body !== null && !Array.isArray(body)
            && credential !== null && (selfRule.query_absent !== true || hasQuery === false)) {
        const user = pointerValue(body, selfRule.user);
        const userId = user.found ? scalar(user.value) : null;
        const userPrint = userId === null ? null : pseudonym(userId);
        if (userPrint) evidence.self = {credential: credential, user: userPrint};
    }
    return evidence;
}

// js_body_filter: 응답을 그대로 넘기면서 JSON 응답의 앞부분을 $ap_eye_res_body(일시 변수)에 모은다. 크기는 본 만큼 센다
function capture(r, data, flags) {
    const seen = Number(r.variables.ap_eye_res_seen || 0) + data.length;
    r.variables.ap_eye_res_seen = String(seen);
    const type = r.headersOut['Content-Type'] || '';
    const maskable = JSON_TYPE.test(type) || (process.env.AP_EYE_PREFIX_PREVIEWS === '1' && /x-www-form-urlencoded/i.test(type));
    if (maskable && seen <= BODY_LIMIT) {
        r.variables.ap_eye_res_body = (r.variables.ap_eye_res_body || '') + data.toString();
    }
    r.sendBuffer(data, flags);
}

// 실제 nginx 응답 헤더(r.rawHeadersOut)의 Set-Cookie 줄들. 헤더가 여러 개여도 각각 따로 본다
function setCookies(r) {
    const raw = r.rawHeadersOut;
    if (!Array.isArray(raw)) return [];
    return raw.filter(function (pair) { return String(pair[0]).toLowerCase() === 'set-cookie'; })
        .map(function (pair) { return pair[1]; });
}

// js_set $ap_eye_log: access_log에 쓸 한 줄(안전 증거만)
function line(r) {
    const v = r.variables;
    const uri = v.request_uri || '';
    const cut = uri.indexOf('?');
    const path = cut < 0 ? uri : uri.slice(0, cut);
    const status = Number(v.status);
    const sentBytes = Number(v.body_bytes_sent);
    const responseBytes = Number.isFinite(sentBytes) && sentBytes >= 0 ? sentBytes : null;
    const seen = Number(v.ap_eye_res_seen || 0);
    const complete = JSON_TYPE.test(r.headersOut['Content-Type'] || '') && responseBytes !== null
        && seen === responseBytes && seen <= BODY_LIMIT && seen > 0;
    const headers = {};
    const authorization = authorizationFingerprint(r.headersIn.Authorization);
    if (authorization) headers.authorization = authorization;
    if (r.headersIn.Cookie) headers.cookie = cookieFingerprints(r.headersIn.Cookie);
    const config = loadOwnership();
    const evidence = derive(r.method, path, status, v.ap_eye_res_body || '', complete, config, setCookies(r),
                            requestCredential(headers), queryPresent(uri));
    const mark = configMark(config);
    const requestBytes = requestBodyBytes(r);
    const record = {
        time: v.time_iso8601,
        client: origin.client(r, print),
        connection: {id: print(v.remote_addr + ' ' + v.remote_port + ' ' + v.connection) || '', seq: Number(v.connection_requests)},
        method: r.method,
        host: v.host,
        path: path,
        status: status,
        duration_ms: Math.round(Number(v.request_time) * 1000),
        request: {headers: headers, body: {bytes: requestBytes, logged: 'derived'}},
        response: {body: {bytes: responseBytes, logged: 'derived'}},
        evidence: {
            schema: EVIDENCE_SCHEMA,
            request: {query_params: queryParamCount(uri), query_present: queryPresent(uri)},
            response: {objects: evidence.objects},
            owners: {status: evidence.status, ids: evidence.owners},
            login: evidence.login,
            self: evidence.self,
        },
    };
    if (mark !== null) record.evidence.config = mark;  // 표시 없는 줄은 이전과 같은 모양
    const correlation = requestId(r);
    if (correlation) record.request_id = correlation;
    if (process.env.AP_EYE_PREFIX_PREVIEWS === '1') {
        const previews = log.previews(r);
        Object.assign(record.request, previews.request);
        Object.assign(record.response, previews.response);
    }
    return JSON.stringify(record);
}

export default {capture: capture, line: line, requestId: requestId, derive: derive, queryParamCount: queryParamCount,
                queryPresent: queryPresent, requestBodyBytes: requestBodyBytes,
                authorizationFingerprint: authorizationFingerprint, requestCredential: requestCredential};  // 뒤쪽은 단위 테스트용
