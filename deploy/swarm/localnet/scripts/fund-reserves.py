"""One-shot public-fixture reserve funding; exact signed bytes survive retries."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request


def cast(*args):
    result=subprocess.run(['cast',*args],capture_output=True,text=True,timeout=30)
    if result.returncode:raise RuntimeError('fixture signing failed')
    return result.stdout.strip()


def rpc(method,params):
    request=urllib.request.Request('http://execution:8545',json.dumps(
        {'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode(),{'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=15) as response:reply=json.load(response)
    if 'error' in reply:raise RuntimeError('canonical L1 RPC rejected funding observation')
    return reply['result']


def main():
    if int(rpc('eth_chainId',[]),16)!=414141:raise RuntimeError('wrong fixture chain')
    policy=json.loads(Path('/funding.json').read_text())
    key=re.search(r'^EEZ_L1_POSTER_KEY=(\S+)$',Path('/l2-fixtures.env').read_text(),re.M)[1]
    sender=cast('wallet','address','--private-key',key).lower()
    if sender!='0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266':raise RuntimeError('wrong fixture sender')
    genesis=rpc('eth_getBlockByNumber',['0x0',False])['hash']
    policy_hash=hashlib.sha256(json.dumps(policy,sort_keys=True).encode()).hexdigest()
    path=Path('/pbs')/('operational-funding-'+genesis[2:]+policy_hash[:12]+'.json')
    journal=json.loads(path.read_text()) if path.exists() else {'genesis':genesis,'policy':policy_hash,'roles':{}}
    if journal['genesis']!=genesis or journal['policy']!=policy_hash:raise RuntimeError('funding journal binding changed')
    def save():
        temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(journal,indent=2)+'\n');os.replace(temporary,path)
    def confirmed(item):
        receipt=rpc('eth_getTransactionReceipt',[item['hash']])
        if not receipt or receipt['status']!='0x1':raise RuntimeError('previous funding outcome inconclusive')
        if rpc('eth_getBlockByNumber',[receipt['blockNumber'],False])['hash']!=receipt['blockHash']:raise RuntimeError('previous funding receipt is not canonical')
    for role,recipient in (('builder',os.environ['EEZ_EXPECTED_BUILDER'].lower()),('poster',sender)):
        target=int(policy[role+'_target_wei']);item=journal['roles'].get(role)
        if item and item.get('complete') and 'hash' not in item:continue
        if item and item.get('complete'):
            confirmed(item)
            if item.get('reserve_verified'):continue
            # Reconcile the earlier transfer before a deliberate second funding
            # attempt. Preserve the receipt even if its value was auctioned away.
            balance=int(rpc('eth_getBalance',[recipient,'latest']),16)
            if balance>=target:item['reserve_verified']=True;save();continue
            journal.setdefault('previous',[]).append({'role':role,**item})
            del journal['roles'][role];item=None;save()
        if not item:
            balance=int(rpc('eth_getBalance',[recipient,'latest']),16)
            item={'recipient':recipient,'target_wei':str(target),'before_wei':str(balance)};journal['roles'][role]=item
            if balance>=target:item['complete']=True;save();continue
            if recipient==sender:raise RuntimeError('fixture treasury cannot replenish itself')
            nonce=rpc('eth_getTransactionCount',[sender,'latest'])
            if nonce!=rpc('eth_getTransactionCount',[sender,'pending']):raise RuntimeError('pending treasury nonce')
            amount=target-balance
            fee=2*int(rpc('eth_getBlockByNumber',['latest',False])['baseFeePerGas'],16)+1000000000
            remaining=int(rpc('eth_getBalance',[sender,'latest']),16)-amount-21000*fee
            if remaining<int(policy['poster_target_wei']):raise RuntimeError('funding would consume the poster reserve')
            raw=cast('mktx',recipient,'--legacy','--chain-id','414141','--nonce',str(int(nonce,16)),
                '--gas-limit','21000','--gas-price',str(fee),'--value',str(amount),'--private-key',key)
            item.update(raw=raw,hash=cast('keccak',raw),nonce=nonce,value=hex(amount));save()
        txhash=item['hash'];receipt=rpc('eth_getTransactionReceipt',[txhash])
        if receipt is None and rpc('eth_getTransactionByHash',[txhash]) is None:
            if rpc('eth_getTransactionCount',[sender,'pending'])!=item['nonce']:raise RuntimeError('recorded nonce changed; inspect without resigning')
            if rpc('eth_sendRawTransaction',[item['raw']])!=txhash:raise RuntimeError('wrong funding hash')
        deadline=time.monotonic()+120
        while receipt is None and time.monotonic()<deadline:time.sleep(2);receipt=rpc('eth_getTransactionReceipt',[txhash])
        if not receipt or receipt['status']!='0x1':raise RuntimeError('funding receipt inconclusive; retain journal')
        tx=rpc('eth_getTransactionByHash',[txhash])
        if (tx['from'].lower()!=sender or tx['to'].lower()!=recipient or tx['nonce']!=item['nonce']
                or tx['value']!=item['value'] or tx['input']!='0x'):raise RuntimeError('wrong canonical funding transaction')
        if rpc('eth_getBlockByNumber',[receipt['blockNumber'],False])['hash']!=receipt['blockHash']:raise RuntimeError('funding receipt is not canonical')
        if int(rpc('eth_getBalance',[recipient,'latest']),16)<target:raise RuntimeError('reserve not retained; keep builder stopped while funding')
        item.update(complete=True,reserve_verified=True,block_hash=receipt['blockHash']);save()
    print('EEZ_OPERATIONAL_RESERVES '+json.dumps({'schema':1,'years':policy['years'],
        'balances':{role:rpc('eth_getBalance',[address,'latest']) for role,address in
            (('builder',os.environ['EEZ_EXPECTED_BUILDER']),('poster',sender))}}))


if __name__=='__main__':main()
