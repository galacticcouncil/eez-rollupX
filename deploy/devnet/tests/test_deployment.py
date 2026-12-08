"""Interrupted deployment recovery binds exact inputs and canonical receipts."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import deploy

SENDER='0x'+'11'*20
GENESIS='0x'+'aa'*32
BLOCK='0x'+'bb'*32
VALUES={'DEPLOYER_ADDRESS':SENDER,'L1_GENESIS_HASH':GENESIS,
        'EEZ_REGISTRY_ADDRESS':'0x'+'22'*20,'EEZ_ROLLUP_MANAGER_ADDRESS':'0x'+'33'*20}
STEPS=[{'name':'create','nonce':0,'to':None,'created':'0x'+'44'*20,'data':'0x1234'},
       {'name':'register','nonce':1,'to':VALUES['EEZ_REGISTRY_ADDRESS'],'created':None,'data':'0x5678'}]


class Chain:
    def __init__(self,count=0):
        self.txs={};self.receipts={};self.sent=[];self.signed=[];self.lose=False
        for index in range(count):self.include(index)

    def include(self,index):
        step=STEPS[index];hash_value='0x'+str(index+1)*64
        tx={'hash':hash_value,'from':SENDER,'nonce':hex(index),'to':step['to'],'input':step['data'],
            'value':'0x0','blockHash':BLOCK,'blockNumber':'0x1'}
        receipt={'status':'0x1','transactionHash':hash_value,'blockNumber':'0x1','blockHash':BLOCK,'contractAddress':step['created']}
        self.txs[hash_value]=tx;self.receipts[hash_value]=receipt
        return hash_value

    def sign(self,*args):
        if args[0]=='wallet':return SENDER
        if args[0]=='call':return '1'
        if args[0]=='mktx':
            index=int(args[args.index('--nonce')+1]);self.signed.append(index);return '0xraw'+str(index)
        if args[0]=='keccak':return '0x'+str(int(args[1][-1])+1)*64
        raise AssertionError(args)

    def rpc(self,method,params):
        if method=='eth_chainId':return '0x539'
        if method=='eth_blockNumber':return '0x1'
        if method=='eth_getTransactionCount':return hex(len(self.txs))
        if method=='eth_estimateGas':return '0x10000'
        if method=='eth_gasPrice':return '0x1'
        if method=='eth_getBlockByNumber':
            if params[0]=='0x0':return {'hash':GENESIS,'transactions':[]}
            return {'hash':BLOCK,'baseFeePerGas':'0x1','transactions':list(self.txs.values()) if params[1] else list(self.txs)}
        if method=='eth_getTransactionReceipt':return self.receipts.get(params[0])
        if method=='eth_getTransactionByHash':return self.txs.get(params[0])
        if method=='eth_sendRawTransaction':
            self.sent.append(params[0]);hash_value=self.include(int(params[0][-1]))
            if self.lose:self.lose=False;raise OSError('response lost')
            return hash_value
        raise AssertionError((method,params))


class DeploymentTest(unittest.TestCase):
    def run_deploy(self,state,chain):
        with patch.object(deploy,'plan',return_value=deepcopy(STEPS)),patch.dict(os.environ,{'EEZ_DEVNET_L1_RPC':'http://fixture'}):
            deploy.deploy(state,VALUES,state,'public fixture',chain.rpc,chain.sign)

    def test_partial_legacy_deployment_checks_existing_step_and_sends_only_missing_nonce(self):
        with tempfile.TemporaryDirectory() as directory:
            chain=Chain(1);state=Path(directory);self.run_deploy(state,chain)
            self.assertEqual(chain.signed,[1]);self.assertEqual(chain.sent,['0xraw1'])
            self.assertTrue((state/'deployed.json').exists())
            self.run_deploy(state,chain)
            self.assertEqual(chain.sent,['0xraw1'])

    def test_completed_legacy_deployment_recovers_without_sending(self):
        with tempfile.TemporaryDirectory() as directory:
            chain=Chain(2);self.run_deploy(Path(directory),chain)
            self.assertEqual(chain.sent,[]);self.assertEqual(chain.signed,[])

    def test_fresh_deployment_journals_signed_bytes_before_each_broadcast(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);chain=Chain();rpc=chain.rpc
            def call(method,params):
                if method=='eth_sendRawTransaction':
                    journal=json.loads((state/'deployment-journal.json').read_text())
                    self.assertTrue(any(record.get('raw')==params[0] for record in journal['steps'].values()))
                return rpc(method,params)
            chain.rpc=call;self.run_deploy(state,chain)
            self.assertEqual(chain.signed,[0,1]);self.assertEqual(chain.sent,['0xraw0','0xraw1'])

    def test_lost_broadcast_response_reconciles_without_resigning_or_duplicate_send(self):
        with tempfile.TemporaryDirectory() as directory:
            chain=Chain();chain.lose=True;state=Path(directory)
            with self.assertRaisesRegex(OSError,'response lost'):self.run_deploy(state,chain)
            self.run_deploy(state,chain)
            self.assertEqual(chain.signed,[0,1]);self.assertEqual(chain.sent,['0xraw0','0xraw1'])

    def test_existing_transactions_with_wrong_input_failed_receipt_or_reorg_cannot_resume(self):
        for problem in ('input','failed','reorg','sender','created'):
            with self.subTest(problem=problem),tempfile.TemporaryDirectory() as directory:
                chain=Chain(1);hash_value=next(iter(chain.txs))
                if problem=='input':chain.txs[hash_value]['input']='0x9999'
                elif problem=='failed':chain.receipts[hash_value]['status']='0x0'
                elif problem=='reorg':chain.receipts[hash_value]['blockHash']=GENESIS
                elif problem=='sender':chain.txs[hash_value]['from']='0x'+'55'*20
                else:chain.receipts[hash_value]['contractAddress']='0x'+'66'*20
                with self.assertRaises(RuntimeError):self.run_deploy(Path(directory),chain)
                self.assertEqual(chain.sent,[])

    def test_changed_deployment_plan_cannot_reuse_old_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);chain=Chain(2);self.run_deploy(state,chain)
            changed=deepcopy(STEPS);changed[0]['data']='0x9999'
            with patch.object(deploy,'plan',return_value=changed),self.assertRaisesRegex(RuntimeError,'inputs changed'):
                deploy.deploy(state,VALUES,state,'fixture',chain.rpc,chain.sign)
            self.assertEqual(chain.sent,[])

    def test_saved_canonical_step_disappearing_cannot_authorize_a_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);chain=Chain(2);self.run_deploy(state,chain)
            chain.receipts.clear();chain.txs.clear()
            with self.assertRaisesRegex(RuntimeError,'disappeared'):self.run_deploy(state,chain)
            self.assertEqual(chain.sent,[])

    def test_unknown_pending_nonce_cannot_authorize_new_signing(self):
        with tempfile.TemporaryDirectory() as directory:
            chain=Chain();rpc=chain.rpc
            def call(method,params):
                if method=='eth_getTransactionCount' and params[1]=='pending':return '0x1'
                return rpc(method,params)
            chain.rpc=call
            with self.assertRaisesRegex(RuntimeError,'unknown/pending'):
                self.run_deploy(Path(directory),chain)
            self.assertEqual(chain.sent,[]);self.assertEqual(chain.signed,[])

    def test_unknown_recorded_hash_rebroadcasts_only_its_original_signed_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory);chain=Chain();rpc=chain.rpc
            def lose_before_accept(method,params):
                if method=='eth_sendRawTransaction':raise OSError('request lost before acceptance')
                return rpc(method,params)
            chain.rpc=lose_before_accept
            with self.assertRaisesRegex(OSError,'request lost'):
                self.run_deploy(state,chain)
            self.assertEqual(chain.signed,[0]);self.assertEqual(chain.sent,[])
            chain.rpc=rpc;self.run_deploy(state,chain)
            self.assertEqual(chain.signed,[0,1]);self.assertEqual(chain.sent,['0xraw0','0xraw1'])
