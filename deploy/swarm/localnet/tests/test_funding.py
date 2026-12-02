"""A lost funding response must reuse the exact recorded transaction."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
SENDER='0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266'
BUILDER='0xb9e79d19f651a941757b35830232e7efc77e1c79'


class FundingTest(unittest.TestCase):
    def test_lost_response_reconciles_receipt_without_resigning_or_sending_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'pbs').mkdir()
            source=(ROOT/'scripts/fund-reserves.py').read_text().replace("Path('/pbs')",f"Path({str(root/'pbs')!r})")
            source=source.replace("Path('/funding.json')",f"Path({str(ROOT.parent/'common/funding.json')!r})")
            source=source.replace("Path('/l2-fixtures.env')",f"Path({str(ROOT/'fixtures/l2-fixtures.env')!r})")
            module=importlib.util.module_from_spec(importlib.util.spec_from_loader('fixture_funding',loader=None))
            exec(compile(source,'fund-reserves.py','exec'),module.__dict__)
            balances={SENDER:10**24,BUILDER:100*10**18};sent=[];signed=[]
            def cast(*args):
                if args[:2]==('wallet','address'):return SENDER
                if args[0]=='mktx':signed.append(args);return '0xabcd'
                if args[0]=='keccak':return '0x'+'11'*32
                raise AssertionError(args)
            def rpc(method,params):
                if method=='eth_chainId':return '0x651bd'
                if method=='eth_getBlockByNumber':return {'hash':'0x'+'22'*32,'baseFeePerGas':'0x7'}
                if method=='eth_getBalance':return hex(balances[params[0]])
                if method=='eth_getTransactionCount':return '0x2' if sent else '0x1'
                if method=='eth_getTransactionReceipt':return {'status':'0x1','blockNumber':'0x10','blockHash':'0x'+'22'*32} if sent else None
                if method=='eth_getTransactionByHash':return {'from':SENDER,'to':BUILDER,'nonce':'0x1','value':hex(199900*10**18),'input':'0x'} if sent else None
                if method=='eth_sendRawTransaction':
                    sent.append(params[0]);balances[BUILDER]+=199900*10**18;balances[SENDER]-=199900*10**18
                    raise TimeoutError('response lost after inclusion')
                raise AssertionError(method)
            with patch.object(module,'cast',side_effect=cast),patch.object(module,'rpc',side_effect=rpc),patch.dict(module.os.environ,{'EEZ_EXPECTED_BUILDER':BUILDER}):
                with self.assertRaises(TimeoutError):module.main()
                module.main();module.main()
            self.assertEqual(len(signed),1);self.assertEqual(sent,['0xabcd'])
            journal=json.loads(next((root/'pbs').glob('*.json')).read_text())
            self.assertTrue(all(item['complete'] for item in journal['roles'].values()))
