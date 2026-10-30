// 게이트웨이 로그(#69): 요청·응답 하나를 JSON 한 줄로 만든다.
// 토큰·비밀번호는 파일에 쓰기 전에 여기서 가린다. 설정은 nginx.conf.

const crypto = require('crypto');

const BODY_LIMIT = 65536;  // 본문을 남기는 최대 길이(약 64KiB). 넘으면 앞부분만 남기고 truncated
const TEXT = /json|text|xml|x-www-form-urlencoded/i;  // 이 형식만 본문을 남긴다
// 이름(소문자, -·_ 제거)이 이렇게 끝나는 헤더·키·쿼리의 값을 가린다
// ponytail: 이름만 본다. "data" 같은 이름에 든 토큰은 못 가린다. 값 모양 검사는 필요해지면 추가
const SECRET = /(password|passwd|pwd|secret|token|apikey|session|sessionid|cookie|authorization)$/;
// 비밀번호류는 지문도 남기지 않는다. 짧은 값은 지문을 대입해 거꾸로 찾을 수 있다
const NO_PRINT = /(password|passwd|pwd|secret)$/;

function secretName(name) {
    return SECRET.test(String(name).toLowerCase().replace(/[-_]/g, ''));
}

// 가린 값. 토큰은 같은 값이면 같은 지문이 나와서 원문 없이 요청자를 묶을 수 있다
function mask(name, value) {
    const key = process.env.AP_EYE_LOG_KEY;
    if (!key || NO_PRINT.test(String(name).toLowerCase().replace(/[-_]/g, ''))) {
        return '***';
    }
    const text = typeof value === 'string' ? value : JSON.stringify(value);
    return 'hmac:' + crypto.createHmac('sha256', key).update(text).digest('hex').slice(0, 16);
}

function maskJson(node) {
    if (Array.isArray(node)) {
        return node.map(maskJson);
    }
    if (node !== null && typeof node === 'object') {
        const out = {};
        Object.keys(node).forEach(function (name) {
            out[name] = secretName(name) ? mask(name, node[name]) : maskJson(node[name]);
        });
        return out;
    }
    return node;
}

// JSON으로 읽지 못한 본문(잘린 JSON, 폼, XML)과 쿼리 문자열
function maskText(text) {
    return text
        .replace(/"([^"\\]+)"\s*:\s*"((?:[^"\\]|\\.)*)"/g, function (all, name, value) {
            return secretName(name) ? '"' + name + '":"' + mask(name, value) + '"' : all;
        })
        .replace(/([^&=?\s"]+)=([^&\s"]*)/g, function (all, name, value) {
            return secretName(name) ? name + '=' + mask(name, value) : all;
        });
}

// nginx는 Content-Type, Content-Length를 헤더 목록 밖에 따로 두므로 special로 받아 넣는다
function headers(raw, special) {
    const out = {};
    raw.concat(special).forEach(function (pair) {
        if (pair[1] === undefined) {
            return;
        }
        const name = pair[0].toLowerCase();
        const value = secretName(name) ? mask(name, pair[1]) : pair[1];
        out[name] = name in out ? out[name] + ', ' + value : value;
    });
    return out;
}

// logged: empty 본문 없음, skipped 텍스트가 아님, none 본문이 있었지만 메모리에 없음,
// truncated 앞부분만, full 전부. 남기지 못한 본문을 "본문 없음"으로 오해하지 않게 나눈다
function body(text, type, bytes) {
    if (bytes === null) {
        return {bytes: null, logged: 'none'};
    }
    if (!bytes) {
        return {bytes: 0, logged: 'empty'};
    }
    if (!TEXT.test(type || '')) {
        return {bytes: bytes, logged: 'skipped'};
    }
    if (!text) {
        return {bytes: bytes, logged: 'none'};
    }
    const kept = Buffer.from(text).length;
    const logged = kept < bytes ? 'truncated' : 'full';
    let content;
    if (logged === 'full' && /json/i.test(type)) {
        try {
            content = maskJson(JSON.parse(text));
        } catch (e) {
            content = maskText(text);
        }
    } else {
        content = maskText(text);
    }
    return {bytes: bytes, logged: logged, content: content};
}

// js_body_filter: 응답을 그대로 넘기면서 텍스트 응답의 앞부분을 $ap_eye_res_body에 모은다
function capture(r, data, flags) {
    if (TEXT.test(r.headersOut['Content-Type'] || '')) {
        const kept = r.variables.ap_eye_res_body || '';
        if (kept.length < BODY_LIMIT) {
            r.variables.ap_eye_res_body = kept + data.toString().slice(0, BODY_LIMIT - kept.length);
        }
    }
    r.sendBuffer(data, flags);
}

// js_set $ap_eye_log: access_log에 쓸 한 줄
function line(r) {
    const v = r.variables;
    const uri = v.request_uri || '';
    const cut = uri.indexOf('?');
    const requestText = v.request_body || '';
    // chunked 요청에는 Content-Length가 없다. 받은 본문 길이로 세고, 메모리에 없으면 크기를 모른다(null)
    const requestBytes = /chunked/i.test(r.headersIn['Transfer-Encoding'] || '')
        ? (requestText ? Buffer.from(requestText).length : null)
        : Number(r.headersIn['Content-Length'] || 0);
    return JSON.stringify({
        time: v.time_iso8601,
        request_id: v.request_id,
        client: v.remote_addr,
        method: r.method,
        host: v.host,
        path: cut < 0 ? uri : uri.slice(0, cut),
        query: cut < 0 ? '' : maskText(uri.slice(cut + 1)),
        status: Number(v.status),
        upstream_status: v.upstream_status || null,
        duration_ms: Math.round(Number(v.request_time) * 1000),
        request: {
            headers: headers(r.rawHeadersIn, []),
            body: body(requestText.slice(0, BODY_LIMIT), r.headersIn['Content-Type'], requestBytes),
        },
        response: {
            headers: headers(r.rawHeadersOut, [
                ['content-type', r.headersOut['Content-Type']],
                ['content-length', r.headersOut['Content-Length']],
            ]),
            body: body(v.ap_eye_res_body, r.headersOut['Content-Type'], Number(v.body_bytes_sent)),
        },
    });
}

export default {capture: capture, line: line};
