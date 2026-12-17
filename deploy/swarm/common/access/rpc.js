// Composer needs its private debug API for transaction routing. Block witness
// generation on both public fronts, including inside a JSON-RPC batch.
function forward(r) {
    if (r.method === 'OPTIONS') return r.internalRedirect('@composer');
    if (r.method !== 'POST') return r.return(405);

    let body;
    try {
        body = JSON.parse(r.requestText);
    } catch (e) {
        r.headersOut['Content-Type'] = 'application/json';
        r.headersOut['Access-Control-Allow-Origin'] = '*';
        return r.return(200, JSON.stringify({
            jsonrpc: '2.0', id: null, error: {code: -32700, message: 'Parse error'}
        }));
    }

    const batch = Array.isArray(body);
    const calls = batch ? body : [body];
    if (calls.some(call => call && call.method === 'eez_executionWitnessByBlockHash')) {
        // Reject the whole request before any other call is executed.
        if (!batch && body.id === undefined) return r.return(204);
        r.headersOut['Content-Type'] = 'application/json';
        r.headersOut['Access-Control-Allow-Origin'] = '*';
        return r.return(200, JSON.stringify({
            jsonrpc: '2.0', id: batch ? null : body.id,
            error: {code: -32601, message: 'Method disabled on public RPC'}
        }));
    }
    // Preserve the exact request bytes, including large integer IDs.
    return r.internalRedirect('@composer');
}

export default {forward};
