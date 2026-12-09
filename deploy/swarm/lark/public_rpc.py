"""Canonical observations and submission of recorded signed bytes on public EEZ fronts."""
import json
import re
import time
import urllib.request

from lifecycle import require


def rpc(operator, layer, method, params):
    host=operator.data['access']['hosts'][layer.upper()+'_RPC_HOST']
    require(bool(re.fullmatch(r'rpc(?:-l1)?\.eez\.lark\.hydration\.cloud',host)), 'unexpected public EEZ RPC host')
    request=urllib.request.Request('https://'+host,data=json.dumps(
        {'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=20) as response:
        data=response.read(1024*1024+1)
    require(len(data)<=1024*1024,'public RPC response exceeds preflight bound')
    result=json.loads(data)
    require('error' not in result and 'result' in result,'public RPC rejected the observation')
    return result['result']


def bind(operator):
    require(int(rpc(operator,'l1','eth_chainId',[]),16)==686868 and
            rpc(operator,'l1','eth_getBlockByNumber',['0x0',False])['hash']==operator.data['receipt']['genesis_hash'],
            'public L1 RPC does not match the saved network')
    require(int(rpc(operator,'l2','eth_chainId',[]),16)==696969,'wrong public L2 chain')


def snapshot(operator, layer, sender):
    block=rpc(operator,layer,'eth_getBlockByNumber',['latest',False])
    nonce=rpc(operator,layer,'eth_getTransactionCount',[sender,'pending'])
    require(nonce==rpc(operator,layer,'eth_getTransactionCount',[sender,'latest']), 'sender has unsettled transactions')
    result={'schema':1,'target':layer,'sender':sender,'nonce':nonce,'base_fee':block['baseFeePerGas'],
            'balance':rpc(operator,layer,'eth_getBalance',[sender,'latest'])}
    if layer=='l2':
        result['counter']=rpc(operator,layer,'eth_call',[{'to':'0x0000000000000000000000000000000000000800','data':'0x6d4ce63c'},'latest'])
        result['l1_start']=rpc(operator,'l1','eth_blockNumber',[])
    return result


def receipt(operator, transaction):
    layer=transaction['target'];hash_value=transaction['hash']
    value=rpc(operator,layer,'eth_getTransactionReceipt',[hash_value])
    if value is None:return None
    tx=rpc(operator,layer,'eth_getTransactionByHash',[hash_value])
    require(tx is not None and tx['from'].lower()==transaction['sender'] and
            (tx['to'].lower() if tx['to'] else None)==transaction['recipient'] and
            all(tx[key]==transaction[key] for key in ('hash','nonce','value')) and tx['input']==transaction['data'],
            'canonical transaction does not match its saved bytes')
    require(value['status']=='0x1' and value['transactionHash']==hash_value,'saved transaction failed')
    if transaction['recipient'] is None:
        require(value['contractAddress'].lower()==transaction['created_address'],'wrong deployed verifier address')
    block=rpc(operator,layer,'eth_getBlockByNumber',[value['blockNumber'],False])
    require(block['hash']==value['blockHash'],'saved transaction receipt is not canonical')
    return {'schema':1,'hash':hash_value,'target':layer,'block_hash':block['hash'],'block_number':value['blockNumber']}


def send_recorded(operator, transaction):
    bind(operator)
    proof=receipt(operator,transaction)
    layer=transaction['target']
    if proof is None and rpc(operator,layer,'eth_getTransactionByHash',[transaction['hash']]) is None:
        require(rpc(operator,layer,'eth_getTransactionCount',[transaction['sender'],'pending'])==transaction['nonce'],
                'recorded transaction nonce changed; refusing replacement')
        require(rpc(operator,layer,'eth_sendRawTransaction',[transaction['raw']])==transaction['hash'],
                'wrong recorded transaction submission hash')
    deadline=time.monotonic()+180
    while proof is None and time.monotonic()<deadline:
        time.sleep(2);proof=receipt(operator,transaction)
    require(proof is not None,'receipt inconclusive; retain the exact signed journal')
    return proof
