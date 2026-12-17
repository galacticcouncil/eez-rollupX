import assert from 'node:assert/strict';
import test from 'node:test';
import rpc from '../../common/access/rpc.js';

function request(requestText, method = 'POST') {
    return rpc.forward({
        method, requestText, headersOut: {},
        internalRedirect: target => target,
        return: (status, data) => ({ status, body: data && JSON.parse(data) }),
    });
}

const witness = {jsonrpc: '2.0', method: 'eez_executionWitnessByBlockHash', id: 7};
const read = {jsonrpc: '2.0', method: 'eth_chainId', id: 8};

test('route ordinary requests, sends, discovery, batches and preflight to Composer', () => {
    for (const method of ['eth_chainId', 'eth_sendRawTransaction', 'eez_composerInfo']) {
        assert.equal(request(JSON.stringify({...read, method})), '@composer');
    }
    assert.equal(request(JSON.stringify([read, read])), '@composer');
    assert.equal(request('', 'OPTIONS'), '@composer');
    assert.equal(request('', 'GET').status, 405);
});

test('reject the complete request if any call asks for a witness', () => {
    for (const body of [witness, [read, witness], [witness, read]]) {
        const result = request(JSON.stringify(body));
        assert.equal(result.body.error.code, -32601);
        assert.equal(result.body.id, Array.isArray(body) ? null : 7);
    }
    assert.equal(request(JSON.stringify({...witness, id: undefined})).status, 204);
    assert.equal(request('{').body.error.code, -32700);
});
