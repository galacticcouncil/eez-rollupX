"""Execute the public-binding job against controlled genesis and RPC observations."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

LOCAL=Path(__file__).resolve().parents[1]


class BindingJobTest(unittest.TestCase):
    def execute(self, case):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            genesis=root/'genesis'
            (genesis/'parsed').mkdir(parents=True)
            (genesis/'metadata').mkdir()
            (genesis/'parsed/parsedConsensusGenesis.json').write_text(json.dumps({
                'latest_execution_payload_header':{'block_hash':'0x'+'33'*32},'genesis_validators_root':'0x'+'44'*32,'genesis_time':'1'}))
            (genesis/'metadata/genesis.json').write_text(json.dumps({'config':{'chainId':414141}}))
            (genesis/'metadata/genesis_validators_root.txt').write_text('0x'+'44'*32+'\n')
            pbs=root/'pbs';pbs.mkdir()
            (pbs/'builder.toml').write_text('public fixture')
            (pbs/'relay-url.txt').write_text('public fixture')
            (root/'getent').write_text('#!/bin/sh\necho "10.0.0.2 STREAM execution"\n')
            (root/'getent').chmod(0o755)
            (root/'curl').write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:]; case=os.environ['CASE']
if '--data' in args:
 method=json.loads(args[args.index('--data')+1])['method']
 with Path(os.environ['CALLS']).open('a') as stream:stream.write(method+'\\n')
 if method=='eth_getBlockByNumber':result={'hash':'0x'+('55' if case=='wrong-genesis' else '33')*32}
 elif method=='eth_chainId':result='0xa7b14' if case=='wrong-chain' else '0x651bd'
 elif method=='admin_nodeInfo':result={'enode':'enode://'+('bad' if case=='bad-peer' else '11'*64)+'@127.0.0.1:30303'}
 else:raise AssertionError(method)
 print(json.dumps({'result':result}))
elif args[-1].endswith('/identity'):
 data={'peer_id':'16Uiu2fixture','enr':'bad' if case=='bad-enr' else 'enr:'+'a'*100}
 if case=='missing-enr':data.pop('enr')
 print(json.dumps({'data':data}))
elif args[-1].endswith('/genesis'):print(json.dumps({'data':{'genesis_validators_root':'0x'+('55' if case=='wrong-consensus' else '44')*32,'genesis_time':'1'}}))
else:raise AssertionError(args)
''')
            (root/'curl').chmod(0o755)
            for name,source in (('health',LOCAL.parent/'common/checks/lib/pbs.sh'),
                                ('peers',LOCAL.parent/'common/checks/lib/peers.sh'),
                                ('genesis',LOCAL.parent/'common/checks/lib/genesis.sh'),
                                ('rpc',LOCAL.parent/'common/checks/lib/runtime.sh')):
                (root/(name+'.sh')).write_text(source.read_text().replace('/pbs-health.sh',str(root/'health.sh')).replace('/genesis.sh',str(root/'genesis.sh')))
            script=(LOCAL.parent/'common/checks/builder-bindings.sh').read_text()
            script=script.replace('/rpc.sh',str(root/'rpc.sh'))
            script=script.replace('/pbs-health.sh',str(root/'health.sh')).replace('/pbs-peers.sh',str(root/'peers.sh'))
            script=script.replace('/genesis/',str(genesis)+'/').replace('/pbs/',str(pbs)+'/')
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**os.environ,'PATH':str(root)+':'+os.environ['PATH'],'CASE':case,'CALLS':str(root/'calls'),'EEZ_L1_CHAIN_ID':'414141','EEZ_GENESIS_SOURCE':'fixture','EEZ_GENESIS_ROOT':str(genesis)},timeout=10)
            calls=(root/'calls').read_text().splitlines()
            return result,calls

    def test_observed_peers_are_published_only_for_the_bound_local_genesis(self):
        result,calls=self.execute('good')
        self.assertEqual(result.returncode,0,result.stderr)
        proof=json.loads(result.stdout.split('EEZ_BUILDER_BINDINGS ')[1])
        self.assertEqual(proof['execution_peer'],'enode://'+'11'*64+'@10.0.0.2:30303')
        self.assertEqual(proof['beacon_peer'],'/dns4/l1-beacon/tcp/9000/p2p/16Uiu2fixture')
        self.assertEqual(set(calls),{'eth_getBlockByNumber','eth_chainId','admin_nodeInfo'})
        for case in ('wrong-genesis','wrong-consensus','wrong-chain','bad-peer','bad-enr','missing-enr'):
            with self.subTest(case=case):
                result,calls=self.execute(case)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('EEZ_BUILDER_BINDINGS',result.stdout)
                if case in ('wrong-genesis','wrong-consensus'):
                    self.assertNotIn('admin_nodeInfo',calls)
