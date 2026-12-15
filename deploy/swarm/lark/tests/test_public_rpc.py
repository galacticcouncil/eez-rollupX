"""Recorded transactions retain exact ownership across public-RPC retries."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import public_rpc as rpc
from lifecycle import DeploymentError


class PublicRpcTest(unittest.TestCase):
    def exercise(self,case):
        transaction={'target':'l2','hash':'0x'+'11'*32,'sender':'0x'+'22'*20,'recipient':'0x'+'33'*20,
                     'nonce':'0x1','value':'0x0','data':'0x1234','raw':'recorded-bytes'}
        snapshot=deepcopy(transaction); calls=[]; sent=False
        def request(operator,layer,method,params):
            nonlocal sent
            calls.append(method)
            if method=='eth_chainId':return hex(686868 if layer=='l1' else 696969)
            if method=='eth_getBlockByNumber':return {'hash':'genesis' if params[0]=='0x0' else 'block'}
            if method=='eth_getTransactionReceipt':
                if case in ('unknown','nonce-conflict') and not sent:return None
                return {'status':'0x0' if case=='failed' else '0x1','transactionHash':transaction['hash'],
                        'blockNumber':'0x10','blockHash':'other' if case=='reorg' else 'block'}
            if method=='eth_getTransactionByHash':
                if case in ('unknown','nonce-conflict') and not sent:return None
                return {'from':transaction['sender'],'to':transaction['recipient'],'hash':transaction['hash'],
                        'nonce':transaction['nonce'],'value':'0x0','input':'0xbeef' if case=='wrong-data' else transaction['data']}
            if method=='eth_getTransactionCount':return '0x2' if case=='nonce-conflict' else '0x1'
            if method=='eth_sendRawTransaction':
                self.assertEqual(params,['recorded-bytes']);sent=True;return transaction['hash']
            raise AssertionError(method)
        operator=SimpleNamespace(data={'receipt':{'genesis_hash':'genesis'}})
        with patch.object(rpc,'rpc',side_effect=request),patch.object(rpc.recorded.time,'sleep'):
            if case in ('reorg','failed','wrong-data','nonce-conflict'):
                with self.assertRaises(DeploymentError):rpc.send_recorded(operator,transaction)
            else:self.assertEqual(rpc.send_recorded(operator,transaction)['hash'],transaction['hash'])
        self.assertEqual(transaction,snapshot)
        return calls

    def test_known_receipt_is_not_rebroadcast_and_unknown_hash_uses_only_recorded_bytes(self):
        self.assertNotIn('eth_sendRawTransaction',self.exercise('known'))
        self.assertEqual(self.exercise('unknown').count('eth_sendRawTransaction'),1)

    def test_nonce_conflicts_failed_receipts_and_noncanonical_or_wrong_data_cannot_pass(self):
        for case in ('nonce-conflict','failed','reorg','wrong-data'):
            with self.subTest(case=case):self.assertNotIn('eth_sendRawTransaction',self.exercise(case))
