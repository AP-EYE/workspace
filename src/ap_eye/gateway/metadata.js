// Real-app gateway: metadata only. Never serialize request/response bodies or query values.
// IP and User-Agent are kept only as fingerprints and kinds (#188, origin.js).
import origin from 'origin.js';

// Metadata mode fingerprints whole, nonempty header values and never reads a body.
function fingerprint(value) {
    return value ? origin.fingerprint(value, 24) : null;
}

function line(r) {
    const uri = r.variables.request_uri || '';
    const correlation = origin.requestId(r);
    const cut = uri.indexOf('?');
    const bytes = origin.requestBodyBytes(r);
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
