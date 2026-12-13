// 게이트웨이 로그(#69): 요청·응답 하나를 JSON 한 줄로 만든다.
// 토큰·비밀번호·IP·User-Agent는 파일에 쓰기 전에 여기서 가린다. 설정은 nginx.conf.

import origin from 'origin.js';  // IP·UA 지문과 종류(#188)

const crypto = require('crypto');

const BODY_LIMIT = 65536;  // 본문을 읽는 최대 길이(약 64KiB). 넘으면 잘려서 내용을 남기지 않는다(withheld)
const FORM_TYPE = /x-www-form-urlencoded/i;
// 키를 확실히 찾아 가릴 수 있는 형식만 내용을 남긴다. XML·텍스트·HTML은 가리지 못한 값이 남을 수 있어 남기지 않는다
const MASKABLE = /json|x-www-form-urlencoded/i;
// 이름(소문자, -·_ 제거)이 이렇게 끝나는 헤더·키·쿼리의 값을 가린다
// ponytail: 이름만 본다. "data" 같은 이름에 든 토큰은 못 가린다. 값 모양 검사는 필요해지면 추가
const SECRET = /(password|passwd|pwd|secret|token|apikey|session|sessionid|cookie|authorization)$/;
// #295 비밀번호류는 앞 3글자를 남긴다. 인증 토큰·쿠키의 세션 연결 지문은 별도다.
const PREFIX_MASK = /(password|passwd|pwd|secret)$/;
// 요청 출처 헤더(#188). IP·UA 원문이 담겨 값을 지문으로 바꾼다. 이름은 소문자, -·_ 제거
const ORIGIN = /^(useragent|xforwardedfor|xrealip|forwarded|trueclientip|cfconnectingip)$/;

function secretName(name) {
    return SECRET.test(String(name).toLowerCase().replace(/[-_]/g, ''));
}

// 지문. 같은 값이면 같은 지문이 나와서 원문 없이 요청자를 묶을 수 있다. 키가 없으면 null
function print(text) {
    const key = process.env.AP_EYE_LOG_KEY;
    return key ? 'hmac:' + crypto.createHmac('sha256', key).update(text).digest('hex').slice(0, 16) : null;
}

// Unicode 코드 포인트 기준 앞 3글자 + 고정 ***. 짧거나 손상된 값은 ***, 빈 값은 빈 문자열.
function maskPrefix(value) {
    if (typeof value !== 'string') {
        return '***';
    }
    if (!value) {
        return '';
    }
    const chars = value.match(/[\uD800-\uDBFF][\uDC00-\uDFFF]|[\s\S]/g) || [];
    const invalid = chars.some(function (char) { return char.length === 1 && /[\uD800-\uDFFF\uFFFD]/.test(char); });
    return chars.length > 3 && !invalid ? chars.slice(0, 3).join('') + '***' : '***';
}

// #295 evidence.js도 같은 규칙을 쓴다. 본문 전체 대신 선택한 비밀번호류의 미리보기만 남긴다.
// 상한은 collector/masking.py와 같고, 생략을 '값 없음'으로 해석하지 않도록 표시한다.
function previews(r) {
    function side(rawHeaders, text, type, bytes, query) {
        const found = {};
        let count = 0;
        let truncated = false;
        function add(path, value) {
            if (count >= 8 || path.length > 256) { truncated = true; return; }
            if (!Object.prototype.hasOwnProperty.call(found, path)) count++;
            found[path] = maskPrefix(value);
        }
        function walk(node, path, depth) {
            if (depth > 8) { truncated = true; return; }
            if (node === null || typeof node !== 'object') return;
            Object.keys(node).forEach(function (name) {
                const child = path + '/' + name.replace(/~/g, '~0').replace(/\//g, '~1');
                if (!Array.isArray(node) && PREFIX_MASK.test(name.toLowerCase().replace(/[-_]/g, ''))) {
                    add(child, node[name]);
                } else {
                    walk(node[name], child, depth + 1);
                }
            });
        }
        function pairs(value, path) {
            value.split('&').forEach(function (pair, index) {
                const cut = pair.indexOf('=');
                const name = decode(cut < 0 ? pair : pair.slice(0, cut));
                if (name !== null && PREFIX_MASK.test(name.toLowerCase().replace(/[-_]/g, ''))) {
                    add(path + '/' + index + '/' + name.replace(/~/g, '~0').replace(/\//g, '~1'),
                        decode(cut < 0 ? '' : pair.slice(cut + 1)));
                }
            });
        }
        (rawHeaders || []).forEach(function (pair) {
            const name = String(pair[0]).toLowerCase();
            if (PREFIX_MASK.test(name.replace(/[-_]/g, ''))) {
                add('/headers/' + name.replace(/~/g, '~0').replace(/\//g, '~1'), pair[1]);
            }
        });
        const captured = body(text, type, bytes);
        if (captured.logged === 'full') {
            if (FORM_TYPE.test(type || '')) pairs(captured.content, '/body');
            else walk(captured.content, '/body', 0);
        }
        if (query) pairs(query, '/query');
        const result = {};
        if (count) result.masked = found;
        if (truncated) result.masked_truncated = true;
        return result;
    }
    const v = r.variables;
    const uri = v.request_uri || '';
    const cut = uri.indexOf('?');
    const text = v.request_body || '';
    const bytes = /chunked/i.test(r.headersIn['Transfer-Encoding'] || '')
        ? (text ? Buffer.from(text).length : null) : Number(r.headersIn['Content-Length'] || 0);
    return {
        request: side(r.rawHeadersIn, text.slice(0, BODY_LIMIT), r.headersIn['Content-Type'], bytes,
            cut < 0 ? '' : uri.slice(cut + 1)),
        response: side(r.rawHeadersOut, v.ap_eye_res_body, r.headersOut['Content-Type'], Number(v.body_bytes_sent), ''),
    };
}

// 비밀번호류는 부분 마스킹, 토큰류는 지문. 지문 키가 없으면 기존 *** 표식을 쓴다.
function mask(name, value) {
    if (PREFIX_MASK.test(String(name).toLowerCase().replace(/[-_]/g, ''))) {
        return maskPrefix(value);
    }
    const text = typeof value === 'string' ? value : JSON.stringify(value);
    return print(text) || '***';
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

function decode(text) {
    try {
        return decodeURIComponent(text.replace(/\+/g, ' '));
    } catch (e) {
        return null;  // 잘못된 인코딩
    }
}

// 폼 본문과 쿼리 문자열(a=1&b=2). 키를 디코딩한 뒤 판단해서 pass%77ord 같은 우회를 막는다.
// 디코딩하지 못한 키는 무엇인지 모르므로 비밀번호처럼 지문 없이 가린다
function maskPairs(text) {
    return text.split('&').map(function (pair) {
        const cut = pair.indexOf('=');
        if (cut < 0) {
            return pair;
        }
        const name = decode(pair.slice(0, cut));
        if (name !== null && !secretName(name)) {
            return pair;
        }
        const value = decode(pair.slice(cut + 1));
        if (name === null || value === null) {
            return pair.slice(0, cut) + '=***';
        }
        const masked = mask(name, value);
        // 앞부분의 &, +, =, %가 폼/쿼리 구분자로 다시 해석되지 않게 인코딩한다.
        return pair.slice(0, cut) + '=' + (PREFIX_MASK.test(name.toLowerCase().replace(/[-_]/g, ''))
            ? encodeURIComponent(masked) : masked);
    }).join('&');
}

// 쿠키는 이름별로 지문을 남긴다(#213). 통째로 지문을 만들면 세션 쿠키가 그대로여도
// 다른 쿠키 하나나 순서만 바뀌어도 지문이 달라져 세션이 갈린다.
// Set-Cookie는 첫 이름=값만 본다(Path·HttpOnly 등 속성 제외). 그래야 다음 요청의 Cookie 지문과 같다
function cookies(out, text, setCookie) {
    (setCookie ? [text.split(';')[0]] : text.split(';')).forEach(function (part) {
        const cut = part.indexOf('=');
        const name = cut < 0 ? '' : part.slice(0, cut).trim();
        const value = (cut < 0 ? part : part.slice(cut + 1)).trim();
        // 빈 값(로그아웃 등)은 지문이 누구나 같아 남이 한 세션으로 묶인다. 빈 문자열로 둔다 (#219 리뷰)
        out[name] = value ? (print(value) || '***') : '';
    });
    return out;
}

// nginx는 Content-Type, Content-Length를 헤더 목록 밖에 따로 두므로 special로 받아 넣는다
function headers(raw, special) {
    const out = {};
    raw.concat(special).forEach(function (pair) {
        if (pair[1] === undefined) {
            return;
        }
        const name = pair[0].toLowerCase();
        if (name === 'cookie' || name === 'set-cookie') {
            out[name] = cookies(out[name] || {}, pair[1], name === 'set-cookie');
            return;
        }
        const plain = !secretName(name) && !ORIGIN.test(name.replace(/[-_]/g, ''));
        // #222 방식 이름(Bearer, Token, JWT 등)은 떼고 토큰만 지문 낸다.
        // 로그인 응답 본문의 {"token": "xxx"} 지문과 같아야 한 세션으로 이어진다
        const secret = name === 'authorization' ? pair[1].replace(/^[A-Za-z][\w-]*\s+/, '') : pair[1];
        const value = plain ? pair[1] : mask(name, secret);
        out[name] = name in out ? out[name] + ', ' + value : value;
    });
    return out;
}

// logged: full 가린 내용을 남김, empty 본문 없음, skipped JSON·폼이 아니라 남기지 않음,
// none 본문이 메모리에 없음(요청 본문 64KiB 초과), withheld 잘렸거나 읽지 못해 가릴 수 없어 남기지 않음.
// 남기지 못한 본문을 "본문 없음"으로 오해하지 않게 나눈다
function body(text, type, bytes) {
    if (bytes === null) {
        return {bytes: null, logged: 'none'};
    }
    if (!bytes) {
        return {bytes: 0, logged: 'empty'};
    }
    if (!MASKABLE.test(type || '')) {
        return {bytes: bytes, logged: 'skipped'};
    }
    if (!text) {
        return {bytes: bytes, logged: 'none'};
    }
    if (Buffer.from(text).length < bytes) {
        return {bytes: bytes, logged: 'withheld'};  // 잘린 본문은 끝까지 읽을 수 없다
    }
    if (FORM_TYPE.test(type)) {
        return {bytes: bytes, logged: 'full', content: maskPairs(text)};
    }
    try {
        return {bytes: bytes, logged: 'full', content: maskJson(JSON.parse(text))};
    } catch (e) {
        return {bytes: bytes, logged: 'withheld'};
    }
}

// js_body_filter: 응답을 그대로 넘기면서 JSON·폼 응답의 앞부분을 $ap_eye_res_body에 모은다
function capture(r, data, flags) {
    if (MASKABLE.test(r.headersOut['Content-Type'] || '')) {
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
        client: origin.client(r, print),
        // #224 같은 TCP 연결(keep-alive)로 온 요청은 같은 클라이언트다. IP가 같아도(NAT) 갈린다.
        // 연결 번호는 nginx를 다시 켜면 1부터 다시 세서, 접속 주소·포트와 묶어 지문으로 남긴다. seq는 연결 안에서 몇 번째 요청인지
        connection: {id: print(v.remote_addr + ' ' + v.remote_port + ' ' + v.connection) || '', seq: Number(v.connection_requests)},
        method: r.method,
        host: v.host,
        path: cut < 0 ? uri : uri.slice(0, cut),
        query: cut < 0 ? '' : maskPairs(uri.slice(cut + 1)),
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

export default {capture: capture, line: line, body: body, maskPairs: maskPairs, headers: headers, previews: previews};
