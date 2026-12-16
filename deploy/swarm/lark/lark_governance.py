"""Private Lark signing uses the operator's locked directory. No keys go to Swarm."""
import json
import os
import re
import stat

from governance import Deployment, sha, write
from lifecycle import L2, ROOT, private_write, require
from public_rpc import bind, rpc
from stack_config import load


def runtime_hash(operator, role, binary):
    image = operator.rollup['images'][role]
    require(bool(re.search(r'@sha256:[0-9a-f]{64}$',image)), 'require a pinned runtime image')
    step = 'governance-'+role+'-'+sha(image.encode())[:10]
    def build():
        spec = load(ROOT/'network.yml','job')
        job = spec['services']['job']
        job['image'] = image
        job['entrypoint'] = ['sha256sum','/usr/local/bin/'+binary]
        job['command'] = []
        job['deploy']['placement']['constraints'] = ['node.id == '+operator.data['node_id']]
        job['deploy']['resources']['limits'] = {'cpus':'1.0','memory':'256M'}
        return spec
    logs = operator.retained_job(operator.rollup['jobs'],step,L2+'-'+step,build)
    lines = [item.get('line','').strip() for item in logs]
    matches = [line.split()[0] for line in lines if re.fullmatch(r'[0-9a-f]{64}  /usr/local/bin/'+binary,line)]
    require(len(matches)==1,'missing runtime hash from '+step)
    return matches[0]


def wallets(deploy, directory):
    result = {}
    for name in ('rollup-deployer','governance-authority','governance-tc-1','governance-tc-2','governance-tc-3'):
        path = directory/(name+'-mnemonic')
        if not path.exists():
            require(name!='rollup-deployer' and not deploy.state, 'restore missing governance credentials')
            words = json.loads(deploy.cast('wallet','new-mnemonic','--words','24','--json'))['mnemonic']
            require(bool(re.fullmatch(r'(?:[a-z]+ ){23}[a-z]+',words)), 'invalid governance wallet')
            private_write(path,words)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_mode & 0o077==0,
                'governance wallet must be owned and private')
        args = ['--mnemonic',str(path),'--mnemonic-derivation-path',"m/44'/60'/0'/0/0"]
        addr = deploy.cast('wallet','address',*args).lower()
        require(addr not in result,'duplicate governance wallet')
        result[addr] = args
    return result


def run(operator, tool, mode):
    require(mode in ('check-governance','stage-governance','enable-governance'), 'unknown governance operation')
    access = operator.data.get('access', {})
    require(operator.rollup.get('phase') in ('ready','started') and
            access.get('phase') in ('ready','started') and access.get('qualification'), 'qualify Lark and expose the EEZ RPCs first')
    quorum = operator.rollup.get('quorum',{})
    require(quorum.get('phase')=='active','complete attestation quorum first')
    bind(operator)
    directory = operator.state.directory/'governance'
    genesis = directory/'genesis.json'
    if mode!='check-governance':
        operator.runtime_preflight()
        directory.mkdir(mode=0o700,exist_ok=True)
        if not genesis.exists():
            require(not (directory/'deployment.json').exists(), 'restore governance genesis')
            operator.export_fork_config(genesis)
    plan = quorum['plan']
    deploy = Deployment(directory,686868,lambda *args: rpc(operator,*args),tool,
                        dict(plan['context'],members=plan['members']),genesis)
    if mode=='check-governance':
        return deploy.check()
    require(not operator.rollup.get('governance') or deploy.state, 'restore the governance journal')
    deploy.wallet = wallets(deploy,operator.state.directory)
    deployer,authority,*owners = deploy.wallet
    require(deployer==operator.rollup['accounts']['deployer']==plan['context']['owner'],
            'wrong Lark deployer')
    manifest = directory/'manifest.json'
    if not manifest.exists():
        composer = operator.verify_stack(L2)['compose']['services']['composer']
        require(composer['image'] == operator.rollup['images']['node'],
                'reconcile the installed Composer image before creating the release manifest')
        require(not deploy.state, 'restore the release manifest')
        write(manifest,dict(genesis_sha256=sha(genesis.read_bytes()),
                            composer_sha256=runtime_hash(operator,'node','eez-composer'),
                            signer_sha256=runtime_hash(operator,'signer','eez-proof-signer')))
    result = deploy.run(json.loads(manifest.read_text()),deployer,authority,owners,stage=mode=='stage-governance')
    operator.rollup['governance'] = result
    operator.state.save()
    return result
