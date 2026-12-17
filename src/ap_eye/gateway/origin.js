// 요청 출처(#188): IP·User-Agent 원문은 로그에 쓰지 않고 지문과 종류만 남긴다.
// 지문은 같은 값이면 같아서 원문 없이 개수를 셀 수 있다. 종류(사설/공인 IP, UA 종류)는
// 원문이 있어야 알 수 있으므로 지문으로 바꾸기 전에 여기서 뽑는다.
// 세 게이트웨이가 공유하는 요청 메타데이터. 본문 접근과 요청 ID 고정은 호출하는 모드가 결정한다.

const crypto = require('crypto');

function fingerprint(value, length) {
    const key = process.env.AP_EYE_LOG_KEY;
    return key ? 'hmac:' + crypto.createHmac('sha256', key).update(value).digest('hex').slice(0, length) : null;
}

// 자유 텍스트는 남기지 않는다. 정규 UUID 또는 32자리 16진수만 허용한다.
const OPAQUE_ID = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/;
function isRequestId(value) {
    return typeof value === 'string' && OPAQUE_ID.test(value);
}

function requestId(r) {
    const candidates = [r.headersIn['X-Request-ID'], r.variables.request_id];
    for (let i = 0; i < candidates.length; i++) {
        if (typeof candidates[i] !== 'string') continue;
        const value = candidates[i].toLowerCase();
        if (isRequestId(value)) return value;
    }
    return null;
}

// Content-Length 하나만 신뢰한다. 길이 헤더가 없는 HTTP/1 요청은 0, HTTP/2 이상은 미측정이다.
// Transfer-Encoding이 있으면 실제 바이트를 셀 수 있는 모드에서만 콜백을 넘긴다.
function requestBodyBytes(r, encodedBytes) {
    const raw = r.rawHeadersIn || [];
    let lengths = 0;
    let encoded = false;
    for (let i = 0; i < raw.length; i++) {
        const name = String(raw[i][0]).toLowerCase();
        if (name === 'content-length') lengths++;
        if (name === 'transfer-encoding') encoded = true;
    }
    if (encoded) return encodedBytes ? encodedBytes(r) : null;
    if (lengths > 1) return null;
    if (lengths === 1) {
        const text = String(r.headersIn['Content-Length']).trim();
        return /^[0-9]{1,12}$/.test(text) ? Number(text) : null;
    }
    return /^HTTP\/1\.[01]$/.test(String(r.variables.server_protocol || '')) ? 0 : null;
}

// UA 종류. 위에서부터 처음 맞는 것. UA는 클라이언트가 마음대로 바꿀 수 있어 1차 선별 보조 신호로만 쓴다
// ponytail: 대표 이름만 본다. 브라우저인 척하는 도구는 browser로 나온다. 목록은 필요할 때 늘린다
const UA_KINDS = [
    ['scanner', /sqlmap|nikto|nmap|masscan|zgrab|nuclei|ffuf|gobuster|dirbuster|wfuzz|acunetix|nessus|openvas|wpscan/i],
    ['app', /okhttp|dalvik|cfnetwork|alamofire/i],
    ['tool', /curl|wget|python|aiohttp|httpx|go-http-client|java\/|apache-httpclient|node-fetch|axios|undici|postman|insomnia|httpie|libwww-perl|ruby|php|powershell|k6\/|locust|jmeter/i],
    ['browser', /^mozilla\/5\.0 .*(chrome|firefox|safari|edg)\//i],
];

function uaKind(ua) {
    if (!ua) {
        return 'none';
    }
    for (let i = 0; i < UA_KINDS.length; i++) {
        if (UA_KINDS[i][1].test(ua)) {
            return UA_KINDS[i][0];
        }
    }
    return 'other';
}

// private: 사설·루프백·링크 로컬·통신사 공유 대역(100.64/10)·IPv6 ULA. 평판 조회는 public만 의미가 있다
function ipKind(address) {
    let text = String(address || '').toLowerCase();
    const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/.exec(text);
    if (mapped) {
        text = mapped[1];
    }
    const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(text);
    if (v4) {
        const a = Number(v4[1]), b = Number(v4[2]);
        if (a > 255 || b > 255 || Number(v4[3]) > 255 || Number(v4[4]) > 255) {
            return 'unknown';
        }
        if (a === 10 || a === 127 || a === 0 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)
                || (a === 169 && b === 254) || (a === 100 && b >= 64 && b <= 127)) {
            return 'private';
        }
        return 'public';
    }
    if (/^[0-9a-f:]+$/.test(text) && text.indexOf(':') >= 0) {
        return text === '::1' || text === '::' || /^f[cd]/.test(text) || /^fe[89ab]/.test(text) ? 'private' : 'public';
    }
    return 'unknown';  // 유닉스 소켓, 존 표시가 붙은 IPv6 등
}

// 클라이언트 IP는 nginx가 본 접속 주소(remote_addr)만 쓴다. X-Forwarded-For는 클라이언트가 위조할 수 있어 믿지 않는다.
// 운영에서 프록시 뒤에 두면 nginx realip 모듈(set_real_ip_from, real_ip_header)로 믿을 프록시를 정해 remote_addr를 바꾼다.
// print(text): 지문 문자열, 키가 없으면 null.
// null은 남기지 않는다(교수님 11/16: 키는 항상 넣고 없는 상황은 정한 값으로). 지문을 만들 수 없으면 빈 문자열이고,
// UA 헤더가 없었다는 사실은 ua_kind 'none'이 알려 준다
function client(r, print) {
    const address = r.variables.remote_addr;
    const ua = r.headersIn['User-Agent'];
    const result = {
        ip: (address && print(address)) || '',
        ip_kind: ipKind(address),
        ua: (ua && print(ua)) || '',
        ua_kind: uaKind(ua),
    };
    if (r.variables.ap_eye_reputation) {
        try { result.reputation = JSON.parse(r.variables.ap_eye_reputation); } catch (_) {}
    }
    if (r.variables.ap_eye_geo) {
        try { result.geo = JSON.parse(r.variables.ap_eye_geo); } catch (_) {}
    }
    return result;
}

export default {client: client, ipKind: ipKind, uaKind: uaKind, fingerprint: fingerprint,
                isRequestId: isRequestId, requestId: requestId, requestBodyBytes: requestBodyBytes};
