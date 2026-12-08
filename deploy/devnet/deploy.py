#!/usr/bin/env python3
"""Resume the six native-devnet deployment transactions on their exact chain."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from devnet import read_env, require, rpc


def cast(*args):
    try:
        return subprocess.check_output(['cast',*map(str,args)],text=True,stderr=subprocess.PIPE,timeout=30).strip()
    except subprocess.CalledProcessError:
        raise RuntimeError('deployment cast command failed; inspect the deployment log') from None


def save(path,value):
    temporary=path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        json.dump(value,stream,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)


def plan(values,out):
    steps=[]
    def create(artifact,address,signature,*args):
        code=json.loads((out/artifact).read_text())['bytecode']['object']
        encoded=cast('abi-encode',signature,*args)
        steps.append({'name':artifact.split('/')[0],'to':None,'created':address.lower(),
                      'data':'0x'+code.removeprefix('0x')+encoded.removeprefix('0x')})
    sender=values['DEPLOYER_ADDRESS']
    create('EEZ.sol/EEZ.json',values['REGISTRY_IMPLEMENTATION'],'constructor(address)',sender)
    create('EEZProxy.sol/EEZProxy.json',values['EEZ_REGISTRY_ADDRESS'],'constructor(address,address)',
           values['REGISTRY_IMPLEMENTATION'],sender)
    create('ECDSAProofSystem.sol/ECDSAProofSystem.json',values['SIGNER_1_PROOF_SYSTEM'],'constructor(address)',values['SIGNER_1_ADDRESS'])
    create('Rollup.sol/Rollup.json',values['ROLLUP_IMPLEMENTATION'],'constructor(address)',values['EEZ_REGISTRY_ADDRESS'])
    initialize=cast('calldata','initialize(address,uint256,address[],bytes32[])',sender,'1',
                    '['+values['SIGNER_1_PROOF_SYSTEM']+']','['+values['SIGNER_1_VKEY']+']')
    create('TransparentUpgradeableProxy.sol/TransparentUpgradeableProxy.json',values['EEZ_ROLLUP_MANAGER_ADDRESS'],
           'constructor(address,address,bytes)',values['ROLLUP_IMPLEMENTATION'],sender,initialize)
    steps.append({'name':'registerRollup','to':values['EEZ_REGISTRY_ADDRESS'].lower(),'created':None,
                  'data':cast('calldata','registerRollup(address,bytes32)',values['EEZ_ROLLUP_MANAGER_ADDRESS'],values['L2_GENESIS_HASH'])})
    for nonce,step in enumerate(steps):step.update(nonce=nonce,data=step['data'].lower())
    return steps


def verified_receipt(call,sender,step,hash_value):
    receipt=call('eth_getTransactionReceipt',[hash_value])
    if receipt is None:return None
    transaction=call('eth_getTransactionByHash',[hash_value])
    require(transaction is not None and transaction['hash']==hash_value
            and transaction['from'].lower()==sender.lower() and int(transaction['nonce'],16)==step['nonce']
            and (transaction.get('to') or '').lower()==(step['to'] or '')
            and transaction['input'].lower()==step['data'] and int(transaction['value'],16)==0,
            'existing deployment transaction differs from the expected step; inspect or reset this devnet')
    require(receipt['status']=='0x1' and receipt['transactionHash']==hash_value,
            'existing deployment transaction failed; inspect or reset this devnet')
    require((receipt.get('contractAddress') or '').lower()==(step['created'] or ''), 'unexpected deployed contract address')
    block=call('eth_getBlockByNumber',[receipt['blockNumber'],False])
    require(block is not None and block['hash']==receipt['blockHash']==transaction['blockHash']
            and transaction['blockNumber']==receipt['blockNumber'] and hash_value in block['transactions'],
            'deployment receipt is not canonical; retaining its journal without resubmission')
    return {key:receipt[key] for key in ('transactionHash','blockNumber','blockHash','status','contractAddress')}


def historical_transactions(call,sender,count):
    """One-time recovery for old interrupted setups which did not keep a journal."""
    found={}
    if count==0:return found
    head=int(call('eth_blockNumber',[]),16)
    for number in range(head+1):
        block=call('eth_getBlockByNumber',[hex(number),True])
        require(block is not None,'deployment history is unavailable; refusing to guess')
        for transaction in block['transactions']:
            if transaction['from'].lower()==sender.lower():
                nonce=int(transaction['nonce'],16)
                if nonce<count:
                    require(nonce not in found,'ambiguous deployment nonce history')
                    found[nonce]=transaction['hash']
        if len(found)==count:break
    require(len(found)==count,'deployer nonce has no matching canonical transaction history')
    return found


def deploy(state,values,out,key,call,sign=cast):
    require(int(call('eth_chainId',[]),16)==1337 and
            call('eth_getBlockByNumber',['0x0',False])['hash']==values['L1_GENESIS_HASH'],'L1 identity differs from this devnet')
    sender=values['DEPLOYER_ADDRESS']
    require(sign('wallet','address','--private-key',key).lower()==sender.lower(),'deployer fixture does not match the saved identity')
    steps=plan(values,out)
    binding={'schema':1,'genesis':values['L1_GENESIS_HASH'],'sender':sender.lower(),
             'plan_sha256':hashlib.sha256(json.dumps(steps,sort_keys=True).encode()).hexdigest()}
    path=state/'deployment-journal.json'
    journal=json.loads(path.read_text()) if path.exists() else {**binding,'steps':{}}
    require(all(journal.get(name)==value for name,value in binding.items()),'deployment inputs changed; use a fresh devnet')
    completed=int(call('eth_getTransactionCount',[sender,'latest']),16)
    missing=[step for step in steps[:min(completed,len(steps))] if step['name'] not in journal['steps']]
    historical=historical_transactions(call,sender,min(completed,len(steps))) if missing else {}
    for step in steps:
        name=step['name'];record=journal['steps'].get(name)
        if record is None and step['nonce'] in historical:
            record={'hash':historical[step['nonce']]};journal['steps'][name]=record
        if record is not None:
            receipt=verified_receipt(call,sender,step,record['hash'])
            if receipt is not None:
                record['receipt']=receipt;save(path,journal)
                print(f'contracts: verified existing {name} (nonce {step["nonce"]})',flush=True)
                continue
            require(record.get('raw'),'previously canonical deployment disappeared; refusing replacement')
        else:
            nonce=step['nonce']
            require(int(call('eth_getTransactionCount',[sender,'latest']),16)==nonce and
                    int(call('eth_getTransactionCount',[sender,'pending']),16)==nonce,
                    'deployer has unknown/pending transactions; wait and rerun without resetting journals')
            tx={'from':sender,'data':step['data'],'value':'0x0'}
            if step['to']:tx['to']=step['to']
            gas=int(call('eth_estimateGas',[tx]),16)*12//10
            block=call('eth_getBlockByNumber',['latest',False])
            fee=max(int(call('eth_gasPrice',[]),16),int(block['baseFeePerGas'],16)*2+1_000_000_000)
            args=['mktx','--legacy','--chain-id','1337','--nonce',str(nonce),'--gas-limit',str(gas),
                  '--gas-price',str(fee),'--private-key',key]
            args+=['--create',step['data']] if step['to'] is None else [step['to'],step['data']]
            raw=sign(*args);record={'raw':raw,'hash':sign('keccak',raw)}
            journal['steps'][name]=record;save(path,journal)  # Before broadcasting, including on a lost response.
        known=call('eth_getTransactionByHash',[record['hash']])
        if known is None:
            require(call('eth_sendRawTransaction',[record['raw']])==record['hash'],'wrong deployment submission hash')
        deadline=time.monotonic()+120;receipt=None
        while time.monotonic()<deadline:
            receipt=verified_receipt(call,sender,step,record['hash'])
            if receipt is not None:break
            time.sleep(.5)
        require(receipt is not None,'deployment receipt remains pending; rerun to reconcile the saved transaction')
        record['receipt']=receipt;save(path,journal)
        print(f'contracts: completed {name} (nonce {step["nonce"]})',flush=True)
    require(sign('call',values['EEZ_REGISTRY_ADDRESS'],'rollupCounter()(uint256)','--rpc-url',os.environ['EEZ_DEVNET_L1_RPC']).split()[0]=='1',
            'rollup registration did not complete')
    require(sign('call',values['EEZ_ROLLUP_MANAGER_ADDRESS'],'threshold()(uint256)','--rpc-url',os.environ['EEZ_DEVNET_L1_RPC']).split()[0]=='1',
            'unexpected signer threshold')
    save(state/'deployed.json',{'schema':1,'registry':values['EEZ_REGISTRY_ADDRESS'],
                              'manager':values['EEZ_ROLLUP_MANAGER_ADDRESS'],'plan_sha256':binding['plan_sha256']})
    print('contracts: one signer registered, threshold 1',flush=True)


if __name__=='__main__':
    try:
        state=Path(os.environ['EEZ_DEVNET_STATE']);url=os.environ['EEZ_DEVNET_L1_RPC']
        deploy(state,read_env(state/'network.env'),Path(os.environ['EEZ_DEVNET_OUT']),os.environ['DEPLOYER_KEY'],
               lambda method,params:rpc(url,method,params))
    except (RuntimeError,OSError,ValueError,subprocess.SubprocessError) as error:
        raise SystemExit('contracts: '+str(error)) from None
