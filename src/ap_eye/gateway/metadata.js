// Real-app gateway: metadata only. Never serialize request/response bodies or query values.
// IP and User-Agent are kept only as fingerprints and kinds (#188, origin.js).
import origin from 'origin.js';

const crypto = require('crypto');
function fingerprint(value) {
    const key = process.env.AP_EYE_LOG_KEY;
    return key && value ? 'hmac:' + crypto.createHmac('sha256', key).update(value).digest('hex').slice(0, 24) : null;
}
function line(r) {
    const headers = {};
    const authorization = fingerprint(r.headersIn.Authorization);
    const cookie = fingerprint(r.headersIn.Cookie);
    if (authorization) headers.authorization = authorization;
    if (cookie) headers.cookie = cookie;
    return JSON.stringify({
        time: r.variables.time_iso8601,
        client: origin.client(r, fingerprint),
        method: r.method,
        path: r.uri,
        host: r.variables.host,
        status: Number(r.variables.status),
        duration_ms: Math.round(Number(r.variables.request_time) * 1000),
        request: {headers: headers},
    });
}
export default {line: line};
