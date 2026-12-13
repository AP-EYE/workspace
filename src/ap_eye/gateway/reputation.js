// Raw IP is sent only to the internal lookup service. It never goes into the access log.
async function lookup(r) {
    let result = {provider: 'Spamhaus DROP', status: 'unavailable', listed: -1};
    try {
        const reply = await r.subrequest('/_ap_eye_reputation', {method: 'POST', body: r.variables.remote_addr});
        if (reply.status === 200) result = JSON.parse(reply.responseText);
    } catch (_) {}
    // Country lookup rides on the same subrequest; it is logged as its own field.
    const geo = result.geo;
    delete result.geo;
    r.variables.ap_eye_reputation = JSON.stringify(result);
    if (geo) r.variables.ap_eye_geo = JSON.stringify(geo);
    // A reputation outage must not block the target request.
}
export default {lookup};
