"""Public checks preserve TLS verification and require both Composer fronts."""
import io
import json
from pathlib import Path
import ssl
import time
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import access


class Response(io.BytesIO):
    status=200


class AccessCheckTest(unittest.TestCase):
    def check(self, failure=None):
        hosts=access.prepare('a'*25)['hosts']
        def open_url(request, **kwargs):
            self.assertTrue(request.full_url.startswith('https://'))
            self.assertNotIn('context',kwargs)
            self.assertIsNone(request.get_header('Authorization'))
            if failure=='tls':raise ssl.SSLError('untrusted certificate')
            if request.data:
                method=json.loads(request.data)['method']
                if method=='eth_chainId':
                    chain=686868 if 'rpc-l1.' in request.full_url else 696969
                    data={'result':hex(1 if failure=='chain' else chain)}
                elif method=='eez_composerInfo':data={} if failure=='discovery' else {'result':{'version':9}}
                elif method=='eth_getBlockByNumber':data={'result':{'timestamp':hex(0 if failure=='stale' else int(time.time()))}}
                elif method=='debug_traceTransaction':data={'error':{'code':-32602 if failure=='debug' else -32601}}
                elif method=='eez_executionWitnessByBlockHash':
                    layer='l1' if 'rpc-l1.' in request.full_url else 'l2'
                    data={'error':{'code':-32602 if failure==layer+'-witness' else -32601,
                                   'message':'Method not found' if failure=='unfiltered' else 'Method disabled on public RPC'}}
                else:self.fail('unexpected RPC method')
                return Response(json.dumps(data).encode())
            if request.full_url.endswith('/api/v2/stats'):
                return Response(json.dumps({'total_blocks':0 if failure=='index' else 7}).encode())
            if request.full_url.endswith('/assets/envs.js'):
                return Response(b'localhost' if failure=='origin' else b'window.location.protocol; wss')
            return Response(b'<html>explorer</html>')
        with patch.object(access.urllib.request,'urlopen',side_effect=open_url):
            return access.verify(hosts,timeout=0)

    def test_four_https_endpoints_require_correct_chains_fronts_and_indexing(self):
        result=self.check()
        self.assertEqual(len(result),4)
        self.assertEqual(result['rpc.eez.lark.hydration.cloud']['chain_id'],696969)
        self.assertEqual(result['rpc-l1.eez.lark.hydration.cloud']['chain_id'],686868)

    def test_invalid_public_readiness_cannot_be_accepted(self):
        for failure in ('tls','chain','discovery','debug','l1-witness','l2-witness','unfiltered','index','origin','stale'):
            with self.subTest(failure=failure),self.assertRaisesRegex(access.DeploymentError,'readiness did not pass'):
                self.check(failure)
