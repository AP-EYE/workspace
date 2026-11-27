// Real-app gateway: metadata only. Never serialize request/response bodies or query values.
// IP and User-Agent are kept only as fingerprints and kinds (#188, origin.js).
import origin from 'origin.js';

const crypto = require('crypto');
function fingerprint(value) {
    const key = process.env.AP_EYE_LOG_KEY;
    return key && value ? 'hmac:' + crypto.createHmac('sha256', key).update(value).digest('hex').slice(0, 24) : null;
}
// Measured request body length, or null when it cannot be measured. Never a guess: the number comes only
// from one explicit, well-formed Content-Length, or from HTTP/1 framing (RFC 9112 6.3: a request with
// neither Content-Length nor Transfer-Encoding has no body, so 0 is protocol-framed, not synthesized).
// Transfer-Encoding (chunked), duplicate/malformed Content-Length and HTTP/2+ without Content-Length
// are unmeasured (null) because nginx has not counted the body at log time.
function requestBodyBytes(r) {
    const raw = r.rawHeadersIn || [];
    let lengths = 0;
    let encoded = false;
    for (let i = 0; i < raw.length; i++) {
        const name = String(raw[i][0]).toLowerCase();
        if (name === 'content-length') lengths++;
        if (name === 'transfer-encoding') encoded = true;
    }
    if (encoded || lengths > 1) return null;
    if (lengths === 1) {
        const text = String(r.headersIn['Content-Length']).trim();
        return /^[0-9]{1,12}$/.test(text) ? Number(text) : null;
    }
    return /^HTTP\/1\.[01]$/.test(String(r.variables.server_protocol || '')) ? 0 : null;
}
// Opaque request-correlation id (identity metadata for joining a request to an external ledger; NEVER an ML
// feature). Only a canonical UUID or 32 hex digits is accepted, so a token, path, query or any free text placed
// in X-Request-ID is dropped, never echoed. Falls back to nginx's own $request_id (32 hex), else omitted.
const OPAQUE_ID = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/;
function requestId(r) {
    const candidates = [r.headersIn['X-Request-ID'], r.variables.request_id];
    for (let i = 0; i < candidates.length; i++) {
        const value = candidates[i];
        if (typeof value === 'string' && OPAQUE_ID.test(value.toLowerCase())) return value.toLowerCase();
    }
    return null;
}
function line(r) {
    const uri = r.variables.request_uri || '';
    const correlation = requestId(r);
    const cut = uri.indexOf('?');
    const bytes = requestBodyBytes(r);
    const headers = {};
    const authorization = fingerprint(r.headersIn.Authorization);
    const cookie = fingerprint(r.headersIn.Cookie);
    if (authorization) headers.authorization = authorization;
    if (cookie) headers.cookie = cookie;
    const request = {headers: headers};
    // Only presence and length leave this function; the query string and body themselves are never copied.
    if (bytes !== null) request.body = {bytes: bytes};
    const record = {
        time: r.variables.time_iso8601,
        client: origin.client(r, fingerprint),
        method: r.method,
        path: r.uri,
        host: r.variables.host,
        status: Number(r.variables.status),
        duration_ms: Math.round(Number(r.variables.request_time) * 1000),
        query_present: cut >= 0 && cut < uri.length - 1,
        request: request,
    };
    if (correlation) record.request_id = correlation;
    return JSON.stringify(record);
}
export default {line: line};
