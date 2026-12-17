"""Run from the localnet operation lock. Join only the existing private RPC network."""
import ipaddress
import json
import os
from pathlib import Path
import sys
import urllib.request

from runtime import docker, operation_lock, ROLES, SIGNERS
from governance import Deployment, ROOT, require, sha


class ExecutionReverted(RuntimeError):
    """Preserve revert bytes for the runtime boundary check."""


def task(role):
    name = SIGNERS[role] if role in SIGNERS else ROLES[role]
    ids = docker('ps','-q','--filter','label=com.docker.swarm.service.name='+name).split()
    require(len(ids)==1,'require exactly one localnet '+role+' task')
    return ids[0]


def run(mode, *, upgrade=None):
    require(mode in ('check-governance','stage-governance','enable-governance'), 'unknown governance operation')
    require(hasattr(os, 'setns'), 'localnet governance requires Linux and Python 3.12+')
    node = task('l2-node')
    def read(path):
        return docker('exec',node,'cat','/out/'+path)
    plan = json.loads(read('quorum/plan.json'))
    genesis = read('l2-genesis.json')
    directory = ROOT/'artifacts/localnet/governance'/sha(genesis.encode())
    if mode != 'check-governance':
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not (directory/'genesis.json').exists():
            (directory/'genesis.json').write_text(genesis)
    require((directory/'genesis.json').read_text()==genesis,'governance genesis changed')
    tool = ROOT/'artifacts/localnet/tools/cast'
    pid = int(docker('inspect','--format','{{.State.Pid}}',node))
    ip = docker('inspect','--format','{{(index .NetworkSettings.Networks "eez-localnet-l1_l1").IPAddress}}',
                task('execution')).strip()
    require(ip and ipaddress.IPv4Address(ip).is_private,'missing private localnet execution endpoint')
    urls = dict(l1=f'http://{ip}:8545',l2='http://127.0.0.1:18688')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def rpc(layer,method,params):
        req = urllib.request.Request(urls[layer],data=json.dumps(
            dict(jsonrpc='2.0',id=1,method=method,params=params)).encode(),headers={'Content-Type':'application/json'})
        with opener.open(req,timeout=20) as response:
            result = json.load(response)
        if method == 'eth_call' and result.get('error', {}).get('code') == 3:
            raise ExecutionReverted(result['error'].get('data'))
        require('result' in result, 'localnet RPC failed: '+method)
        return result['result']

    manifest = dict(genesis_sha256=sha(genesis.encode()))
    if mode != 'check-governance':
        for role, name in [('l2-node','composer'),('proof-signer','proof-signer')]:
            key = 'composer_sha256' if name=='composer' else 'signer_sha256'
            manifest[key] = docker('exec',task(role),'sha256sum','/usr/local/bin/eez-'+name).split()[0]

    with open('/proc/self/ns/net','rb') as current, open(f'/proc/{pid}/ns/net','rb') as overlay:
        os.setns(overlay.fileno(),os.CLONE_NEWNET)
        try:
            deploy = Deployment(directory,414141,rpc,tool,plan,directory/'genesis.json')
            if mode=='check-governance':
                status = deploy.check()
                if upgrade is None:
                    return status
            fixture = json.loads((ROOT/'deploy/swarm/common/fixtures/ethereum-wallets.json').read_text())
            wallets = [['--mnemonic',fixture['mnemonic'],'--mnemonic-index',str(i)] for i in (0,11,12,13,14)]
            roles = [deploy.cast('wallet','address',*wallet).lower() for wallet in wallets]
            deploy.wallet = dict(zip(roles,wallets))
            if upgrade is not None:
                require(mode == 'check-governance' and roles[1] == status['authority'],
                        'runtime upgrade requires the installed fixture authority')
                return upgrade(deploy, urls['l1'])
            return deploy.run(manifest,roles[0],roles[1],roles[2:],stage=mode=='stage-governance')
        finally:
            os.setns(current.fileno(),os.CLONE_NEWNET)


if __name__ == '__main__':
    with operation_lock():
        print(json.dumps(run(sys.argv[1]),indent=2))
