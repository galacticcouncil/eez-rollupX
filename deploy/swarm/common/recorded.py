"""Reconcile exact signed transactions before sending on either Swarm network."""
import time


def receipt(rpc, transaction, require):
    layer=transaction['target'];hash_value=transaction['hash']
    value=rpc(layer,'eth_getTransactionReceipt',[hash_value])
    if value is None:return None
    tx=rpc(layer,'eth_getTransactionByHash',[hash_value])
    require(tx is not None and tx['from'].lower()==transaction['sender'] and
            (tx['to'].lower() if tx['to'] else None)==transaction['recipient'] and
            all(tx[key]==transaction[key] for key in ('hash','nonce','value')) and tx['input']==transaction['data'],
            'canonical transaction does not match its saved bytes')
    require(value['status']=='0x1' and value['transactionHash']==hash_value,'saved transaction failed')
    if transaction['recipient'] is None:
        require(value['contractAddress'].lower()==transaction['created_address'],'wrong deployed contract address')
    block=rpc(layer,'eth_getBlockByNumber',[value['blockNumber'],False])
    require(block['hash']==value['blockHash'],'saved transaction receipt is not canonical')
    return {'schema':1,'hash':hash_value,'target':layer,'block_hash':block['hash'],'block_number':value['blockNumber']}


def send_recorded(rpc, transaction, require):
    proof=receipt(rpc, transaction, require)
    layer=transaction['target']
    if proof is None and rpc(layer,'eth_getTransactionByHash',[transaction['hash']]) is None:
        require(rpc(layer,'eth_getTransactionCount',[transaction['sender'],'pending'])==transaction['nonce'],
                'recorded transaction nonce changed; refusing replacement')
        require(rpc(layer,'eth_sendRawTransaction',[transaction['raw']])==transaction['hash'],
                'wrong recorded transaction submission hash')
    deadline=time.monotonic()+180
    while proof is None and time.monotonic()<deadline:
        time.sleep(2);proof=receipt(rpc, transaction, require)
    require(proof is not None,'receipt inconclusive; retain the exact signed journal')
    return proof
