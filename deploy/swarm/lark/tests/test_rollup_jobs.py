"""Execute transfer/settlement payloads against deterministic chain observations."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class RollupJobsTest(unittest.TestCase):
    def transfer(self,case,target='l1'):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            value={'target':target,'hash':'0x'+'11'*32,'sender':'0x'+'22'*20,'recipient':'0x'+'33'*20,
                   'nonce':'0x1','value':'0x0','data':'0xd09de08a' if target=='l2' else '0x','raw':'0xdeadbeef'}
            if case.startswith('create'):
                value.update(recipient=None, created_address='0x'+'66'*20)
            (root/'input.json').write_text(json.dumps(value))
            (root/'rpc.sh').write_text('check_l1() { return 0; }\nrpc() { "$FAKE_RPC" "$@"; }\n')
            (root/'rpc').write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
root=Path(os.environ['ROOT']); tx=json.loads((root/'input.json').read_text());case=os.environ['CASE']
method=sys.argv[1]
with (root/'calls').open('a') as stream:stream.write(method+'\\n')
receipt={'transactionHash':tx['hash'],'status':'0x0' if case=='failed' else '0x1','blockNumber':'0x10',
         'blockHash':'0x'+'44'*32}
if case.startswith('create'):receipt['contractAddress']='0x'+('77' if case=='create-wrong-address' else '66')*20
transaction={'from':tx['sender'],'to':tx['recipient'],'nonce':tx['nonce'],'value':tx['value'],
             'input':'0x00' if case=='wrong-data' else tx['data'],'hash':tx['hash']}
if method=='eth_chainId': result='0x1' if case=='wrong-chain' else hex(696969 if tx['target']=='l2' else 686868)
elif method=='eth_getTransactionReceipt':result=receipt if case not in ('transport-timeout','nonce-conflict') or (root/'sent').exists() else None
elif method=='eth_getTransactionByHash':result=None if case in ('transport-timeout','nonce-conflict') and not (root/'sent').exists() else transaction
elif method=='eth_getTransactionCount':result='0x2' if case=='nonce-conflict' else '0x1'
elif method=='eth_sendRawTransaction':
 (root/'sent').touch()
 if case=='transport-timeout':sys.exit(1)
 result=tx['hash']
elif method=='eth_getBlockByNumber':result={'hash':'0x'+('55' if case=='noncanonical' else '44')*32}
else:raise AssertionError(method)
print(json.dumps({'result':result}))
''')
            (root/'rpc').chmod(0o755)
            script=(ROOT.parent/'common/rollup/transfer.sh').read_text().replace('/rpc.sh',str(root/'rpc.sh')).replace('/input.json',str(root/'input.json'))
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,timeout=10,
                env={**os.environ,'ROOT':str(root),'CASE':case,'FAKE_RPC':str(root/'rpc'),
                     'EEZ_L1_CHAIN_ID':'686868','EEZ_L2_CHAIN_ID':'696969'})
            calls=(root/'calls').read_text().splitlines() if (root/'calls').exists() else []
            return result,calls

    def test_funding_and_l2_transfers_reconcile_known_hash_and_accepted_transport_timeout(self):
        for target in ('l1','l2'):
            for case in ('known','transport-timeout'):
                with self.subTest(target=target,case=case):
                    result,calls=self.transfer(case,target)
                    self.assertEqual(result.returncode,0,result.stderr)
                    proof=json.loads(result.stdout.split('LARK_ROLLUP_TRANSFER ')[1])
                    self.assertEqual(proof['target'],target)
                    self.assertEqual(calls.count('eth_sendRawTransaction'),1 if case=='transport-timeout' else 0)

    def test_wrong_chain_nonce_failed_execution_and_noncanonical_receipts_cannot_succeed(self):
        for target in ('l1','l2'):
            for case in ('wrong-chain','nonce-conflict','failed','wrong-data','noncanonical'):
                with self.subTest(target=target,case=case):
                    result,calls=self.transfer(case,target)
                    self.assertNotEqual(result.returncode,0)
                    self.assertNotIn('LARK_ROLLUP_TRANSFER',result.stdout)
                    self.assertNotIn('eth_sendRawTransaction',calls)

    def test_create_requires_the_planned_contract_address(self):
        result, calls = self.transfer('create')
        self.assertEqual(result.returncode, 0, result.stderr)
        result, calls = self.transfer('create-wrong-address')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('LARK_ROLLUP_TRANSFER', result.stdout)

    def settlement(self,case):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);out=root/'out';out.mkdir()
            (out/'deployment-complete').touch()
            env_file=out/'deployments.env'
            env_file.write_text('EEZ_REGISTRY_ADDRESS=0x'+'77'*20+'\nEEZ_ROLLUP_ID=1\nEEZ_INITIAL_BLOCK_HASH=0x'+'00'*32+'\n')
            import hashlib
            (out/'deployment.sha256').write_text(hashlib.sha256(env_file.read_bytes()).hexdigest()+'  '+str(env_file)+'\n')
            (root/'input.json').write_text(json.dumps({'hash':'0x'+'11'*32,'block_number':'0x8',
                'block_hash':'0x'+'88'*32,'expected_counter_after':'1'}))
            (root/'rpc.sh').write_text('check_l1() { return 0; }\n')
            (root/'cast').write_text('''#!/usr/bin/env python3
import json,os,sys
args=sys.argv[1:]; case=os.environ['CASE']
if args[0]=='chain-id': print(696969)
elif args[0]=='call':
 if 'get()(uint256)' in args:print(2 if case=='wrong-counter' else 1)
 else:print('0x'+'77'*20+'\\n0x'+'55'*32+'\\n1')
elif args[0]=='block':
 number=args[1]
 if number=='0x8':data={'hash':'0x'+'88'*32,'number':'0x8'}
 elif number=='0x10':data={'hash':'0x'+('66' if case=='noncanonical' else '55')*32,'number':'0x10'}
 else:data={'hash':'0x'+'55'*32,'number':'0x10'}
 print(json.dumps(data))
elif args[0]=='receipt':print(json.dumps({'blockHash':'0x'+('99' if case=='wrong-receipt' else '88')*32}))
else:raise AssertionError(args[0])
''')
            (root/'cast').chmod(0o755)
            script=(ROOT.parent/'common/rollup/settlement.sh').read_text().replace('/rpc.sh',str(root/'rpc.sh')).replace('/input.json',str(root/'input.json')).replace('/out/',str(out)+'/')
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,timeout=10,
                env={**os.environ,'CASE':case,'PATH':str(root)+':'+os.environ['PATH'],'EEZ_L2_CHAIN_ID':'696969'})
            return result

    def test_counter_requires_canonical_registry_advancement_and_the_recorded_receipt_block(self):
        result=self.settlement('good')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('LARK_ROLLUP_SETTLED',result.stdout)
        for case in ('wrong-counter','noncanonical','wrong-receipt'):
            with self.subTest(case=case):
                result=self.settlement(case)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('LARK_ROLLUP_SETTLED',result.stdout)
