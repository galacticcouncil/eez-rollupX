#!/usr/bin/env python3
"""Foreground native EEZ development network. All keys are public fixtures."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent
DEFAULT_STATE = ROOT / 'artifacts/devnet'
# Public Anvil/Hardhat fixture accounts, distinct poster/deployer/user/signer.
KEY_INDICES = {'POSTER_KEY':0,'DEPLOYER_KEY':1,'APP_DEPLOYER_KEY':3,'USER_KEY':9,
               'SIGNER_1_KEY':5,'ORACLE_KEY':7,'KEEPER_KEY':8}



def require(value, message):
    if not value:
        raise RuntimeError(message)


def rpc(url, method, params=()):
    request = urllib.request.Request(url, data=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode(),
                                     headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        result = json.load(response)
    require('error' not in result, f'{method}: {result.get("error")}')
    return result['result']


def read_env(path):
    # Generated files contain only public addresses, hashes and integer values.
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if line and not line.startswith('#'))


def settings(state, base=None):
    path = state/'settings.json'
    if path.exists():
        value = json.loads(path.read_text())
        require(value.get('schema') == 1 and value.get('kind') == 'eez-native-devnet', 'unrecognized devnet state')
        require(type(value.get('base_port')) is int and 1024 <= value['base_port'] <= 65520
                and value.get('l1_chain_id') == 1337 and value.get('l2_chain_id') == 1338,
                'devnet identity or ports changed; use a fresh state directory')
        require(base is None or value['base_port'] == base, 'port selection differs from existing state; use another state directory')
        return value
    base = 19400 if base is None else base
    require(1024 <= base <= 65520, 'base port must be between 1024 and 65520')
    return {'schema':1,'kind':'eez-native-devnet','base_port':base,'l1_chain_id':1337,'l2_chain_id':1338}


def urls(config):
    base = config['base_port']
    return {name:'http://127.0.0.1:'+str(base+offset) for name,offset in
            [('l1',3),('l2',5),('l1_front',8),('l2_front',9)]}


def check_ports(base):
    held = []
    try:
        for port in range(base, base+14):
            sock = socket.socket();held.append(sock)
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            try:
                sock.bind(('127.0.0.1',port))
            except OSError:
                raise RuntimeError(f'port {port} is occupied; choose --base-port with another --state-dir') from None
    finally:
        for sock in held:sock.close()


@contextmanager
def lock(state, name='.lock'):
    state.mkdir(parents=True, exist_ok=True)
    with (state/name).open('a') as stream:
        try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('this devnet is already running or this operation is busy') from None
        yield


class Processes:
    """Only signal process groups created by this invocation, never saved PIDs."""
    def __init__(self,state,env):
        self.state,self.env,self.children,self.logs = state,env,[],[]
        self.readers={}

    def start(self,name,args):
        directory=self.state/'logs';directory.mkdir(exist_ok=True)
        path=directory/(name+'.log')
        if path.exists():path.replace(directory/(name+'.previous.log'))
        stream=path.open('w');self.logs.append(stream)
        print(f'[devnet] Starting {name}; log: {path}',flush=True)
        child=subprocess.Popen([str(a) for a in args],cwd=self.state,env=self.env,
                               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,
                               start_new_session=True)
        def drain():
            try:
                for line in child.stdout:
                    stream.write(line);stream.flush()
                    try:print(f'[{name}] {line}',end='',flush=True)
                    except (BrokenPipeError,OSError):pass
            finally:child.stdout.close()
        reader=threading.Thread(target=drain,name='devnet-log-'+name,daemon=True)
        self.readers[child]=reader;reader.start()
        self.children.append((name,child));return child

    def healthy(self):
        for name,child in self.children:
            require(child.poll() is None, f'{name} exited with {child.returncode}; see {self.state}/logs/{name}.log')

    def command(self,name,args,timeout=300):
        child=self.start(name,args)
        deadline=time.monotonic()+timeout
        report=time.monotonic()+10
        while child.poll() is None:
            for other,process in self.children:
                if process is not child:require(process.poll() is None,f'{other} exited; see devnet logs')
            require(time.monotonic()<deadline,f'{name} timed out; see devnet logs')
            if time.monotonic()>=report:
                print(f'[devnet] Waiting for {name}...',flush=True);report=time.monotonic()+10
            time.sleep(.2)
        self.readers[child].join(timeout=5)
        require(child.returncode==0,f'{name} failed; see {self.state}/logs/{name}.log')
        self.children.remove((name,child))
        print(f'[devnet] {name} complete',flush=True)

    def close(self):
        if self.children:print('[devnet] Stopping owned processes...',flush=True)
        # A shell can exit with children still alive; its owned group must still receive SIGTERM.
        for _,child in reversed(self.children):
            try:os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        deadline=time.monotonic()+15
        for _,child in self.children:
            try:child.wait(timeout=max(.01,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                child.wait()
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        for reader in self.readers.values():reader.join(timeout=5)
        for stream in self.logs:stream.close()


def tool(name):
    result=shutil.which(name);require(result,f'{name} is missing from PATH');return result


def environment(state,config,bin_dir):
    # dotenvy walks parent directories. Stop it here instead of inheriting this
    # checkout's Chiado/operator .env or deployments.env during native startup.
    for name in ('.env','deployments.env'):
        path=state/name
        if path.exists():require(not path.read_text().strip(),f'{path} must stay empty for isolated devnet startup')
        else:path.write_text('')
    env={k:v for k,v in os.environ.items() if not k.startswith(('EEZ_','ETH_','FOUNDRY_','DAPP_'))
         and k not in ('PRIVATE_KEY','CHAIN')}
    for name in ('cast','forge'):
        version=subprocess.check_output([tool(name),'--version'],text=True)
        require('Version: 1.7.1' in version, f'{name} must be Foundry 1.7.1')
    node=tool('node');version=subprocess.check_output([node,'--version'],text=True)
    require(int(version.lstrip('v').split('.')[0])>=22,'Node.js 22 or newer is required')
    for name in ('bash','jq'):tool(name)
    binaries={}
    for name,target in [('composer','eez-composer'),('signer','eez-proof-signer'),
                        ('genesis','eez-genesis-block-hash')]:
        candidates=[bin_dir/target]
        if name=='genesis':candidates.append(bin_dir/'examples/genesis_block_hash')
        binary=next((p.resolve() for p in candidates if p.is_file() and os.access(p,os.X_OK)),None)
        require(binary,f'{target} missing in {bin_dir}; run scripts/devnet.sh build or set EEZ_DEVNET_BIN_DIR')
        binaries[name]=binary
    # init uses the published helper name even for a normal Cargo examples build.
    tools=state/'tools';tools.mkdir(exist_ok=True)
    link=tools/'eez-genesis-block-hash'
    if link.is_symlink():link.unlink()
    require(not link.exists(),'unexpected genesis tool file in devnet state')
    link.symlink_to(binaries['genesis'])
    fixture=json.loads((ROOT/'deploy/swarm/common/fixtures/ethereum-wallets.json').read_text())
    for name,index in KEY_INDICES.items():
        env[name]=subprocess.check_output(['cast','wallet','private-key',fixture['mnemonic'],
                         fixture['derivation_path']+str(index)],text=True,env=env).strip()
    env.update(PATH=str(tools)+os.pathsep+env['PATH'],EEZ_DEVNET_STATE=str(state),EEZ_DEVNET_ROOT=str(ROOT),
               EEZ_DEVNET_OUT=str(state/'contracts-out'),L1_CHAIN_ID='1337',L2_CHAIN_ID='1338',
               L1_BLOCK_TIME_MS='5000',L2_BLOCK_TIME_MS='1000')
    endpoints=urls(config)
    env.update(EEZ_DEVNET_L1_RPC=endpoints['l1'],EEZ_DEVNET_L2_RPC=endpoints['l2'],
               EEZ_DEVNET_L2_FRONT=endpoints['l2_front'])
    return env,binaries,node


def wait_rpc(processes,url,chain,timeout=120):
    print(f'[devnet] Waiting for RPC {url} (chain {chain})...',flush=True)
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        processes.healthy()
        try:
            require(int(rpc(url,'eth_chainId'),16)==chain,'RPC chain ID differs')
            print(f'[devnet] RPC ready: {url}',flush=True)
            return
        except (OSError,ValueError,RuntimeError,urllib.error.URLError):time.sleep(.5)
    raise RuntimeError(f'RPC did not become ready: {url}; see devnet logs')


def wait_signer(processes,port):
    print(f'[devnet] Waiting for signer on 127.0.0.1:{port}...',flush=True)
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        processes.healthy()
        try:
            with socket.create_connection(('127.0.0.1',port),timeout=.5):return
        except OSError:time.sleep(.1)
    raise RuntimeError('signer did not start; see devnet logs')


def run(state,config,bin_dir):
    print(f'[devnet] State: {state}',flush=True)
    print(f'[devnet] Checking tools and ports {config["base_port"]}–{config["base_port"]+13}...',flush=True)
    check_ports(config['base_port'])
    env,binaries,node=environment(state,config,bin_dir)
    process=Processes(state,env)
    try:
        # Compile before sampling genesis time, so first-use Solidity compilation
        # does not create an avoidable catch-up backlog on the one-second L2.
        process.command('compile',['forge','build','--root',ROOT/'contracts','--out',state/'contracts-out',
                                   '--cache-path',state/'forge-cache'],timeout=600)
        process.command('init',['bash',ASSETS/'init.sh'])
        values=read_env(state/'network.env');env.update(values)
        signer=read_env(state/'signer-1.env')
        base=config['base_port'];address=lambda offset:f'http://127.0.0.1:{base+offset}'
        env.update(EEZ_L1_CHAIN='testing',EEZ_L1_CHAIN_ID='1337',EEZ_L1_CHAIN_PATH=str(state/'l1-genesis.json'),
                   EEZ_L1_CHAIN_CONFIG=str(state/'l1-genesis.json'),EEZ_L1_DATADIR=str(state/'l1'),
                   EEZ_L1_HTTP_PORT=str(base),EEZ_L1_AUTH_PORT=str(base+2),EEZ_L1_P2P_PORT=str(base+11),
                   EEZ_L1_DISCV5_PORT=str(base+12),EEZ_L1_RPC_URL=address(0),EEZ_L1_TARGET_RPC_URL=address(0),
                   EEZ_L1_BUILDER_RPC_URL=address(3),EEZ_L1_BEACON_URL=address(4),EEZ_L1_BLOB_SIDECAR_ENCODING='eip7594',
                   EEZ_L1_POSTER_KEY=env['POSTER_KEY'],EEZ_PROOF_SIGNER_KEY=env['SIGNER_1_KEY'],
                   EEZ_VKEY=signer['SIGNER_VKEY'],EEZ_PROVER_URL=address(10),EEZ_L2_DATADIR=str(state/'l2'),
                   EEZ_L2_RPC_URL=address(5),EEZ_L1_XCHAIN_PORT=str(base+8),EEZ_L2_XCHAIN_PORT=str(base+9),
                   EEZ_XCHAIN_BIND_ADDR='127.0.0.1',
                   EEZL2_ADDRESS='0x4b2760f84b83d6b3829e30a7573b0172b6d6402c',EEZ_REGISTRY_DEPLOY_BLOCK='0',
                   EEZ_COMPOSER_EXPECT_EXTERNAL_BATCHES='false',EEZ_WITNESS_DB_PATH=str(state/'witnesses'),
                   EEZ_L1_BLOCK_TIME_MS='5000',EEZ_L2_BLOCK_TIME_MS='1000',EEZ_SETTLEMENT_START_AFTER_BLOCK='3',
                   EEZ_PROOF_TIME_MS='1000',EEZ_SUBMISSION_SLACK_MS='100',EEZ_SETTLEMENT_PURE_L2_MODE='interval',
                   EEZ_SETTLEMENT_PURE_L2_INTERVAL_MS='30000',EEZ_SETTLEMENT_MAX_UNSETTLED_L2_BLOCKS='1000000',
                   EEZ_MAX_SPECULATIVE_DEPTH='0',EEZ_L1_POSTBATCH_MAX_FEE_PER_GAS='500000000000',
                   EEZ_L1_POSTBATCH_MAX_FEE_PER_BLOB_GAS='500000000000',EEZ_L1_POSTBATCH_MAX_PRIORITY_FEE='100000000000',
                   RUST_LOG=os.environ.get('RUST_LOG','warn,eez_node=info,eez_composer=info'))
        process.start('signer',[binaries['signer'],'--listen-addr',f'127.0.0.1:{base+10}',
            '--chain-config',state/'l2-genesis.json','--l1-chain-config',state/'l1-genesis.json',
            '--registry-address',values['EEZ_REGISTRY_ADDRESS'],'--manager-address',values['EEZ_ROLLUP_MANAGER_ADDRESS'],
            '--rollup-id','1','--vkey',signer['SIGNER_VKEY'],'--attester-address',signer['SIGNER_ADDRESS'],
            '--proof-system',signer['SIGNER_PROOF_SYSTEM'],'--l2-system-address','0xfffffffffffffffffffffffffffffffffffffffe'])
        process.start('bundle',[sys.executable,ROOT/'scripts/builder-stub.py','--listen',f'127.0.0.1:{base+3}',
                               '--upstream',address(0),'--capture-dir',state/'captures','--passthrough-bundles'])
        process.start('beacon',[node,ASSETS/'beacon-stub.mjs','--listen',f'127.0.0.1:{base+4}',
                               '--l1-rpc',address(0),'--capture-dir',state/'captures'])
        wait_signer(process,base+10)
        process.start('composer',[binaries['composer'],'node','--chain',state/'l2-genesis.json','--datadir',state/'l2',
            '--http','--http.addr','127.0.0.1','--http.port',str(base+5),'--http.api','eth,net,web3,txpool,debug,trace',
            '--authrpc.addr','127.0.0.1','--authrpc.port',str(base+7),'--port',str(base+13),'--disable-discovery','--ipcdisable'])
        wait_rpc(process,address(0),1337)
        process.command('deploy',['bash',ASSETS/'deploy.sh'],timeout=300)
        wait_rpc(process,address(5),1338)
        wait_rpc(process,address(9),1338)
        print(json.dumps({'status':'ready','endpoints':urls(config),'state':str(state),'signers':1},indent=2),flush=True)
        print('Ctrl+C stops all devnet processes. Run scripts/devnet.sh test in another terminal.',flush=True)
        while True:
            process.healthy();time.sleep(.5)
    finally:process.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('up','test','status','reset','build'))
    parser.add_argument('--state-dir',type=Path,default=DEFAULT_STATE)
    parser.add_argument('--base-port',type=int)
    parser.add_argument('--yes',action='store_true',help='confirm reset of this devnet only')
    args=parser.parse_args();state=args.state_dir.expanduser().resolve()
    require(state!=ROOT and state not in ROOT.parents,'state directory cannot contain the checkout')
    config=settings(state,args.base_port)
    bin_dir=Path(os.environ.get('EEZ_DEVNET_BIN_DIR',ROOT/'target/debug')).expanduser().resolve()
    if args.command=='build':
        subprocess.run(['cargo','+1.96.0','build','--locked','-p','eez-node','-p','eez-proof-signer',
                        '--bin','eez-composer','--bin','eez-proof-signer','--example','genesis_block_hash'],cwd=ROOT,check=True)
        return
    if args.command=='status':
        result={key:{'url':url,'chain_id':rpc(url,'eth_chainId'),'head':rpc(url,'eth_blockNumber')} for key,url in urls(config).items()}
        print(json.dumps(result,indent=2));return
    if args.command=='test':
        require((state/'deployed.json').is_file(),'start this devnet before testing')
        with lock(state,'.test.lock'):
            env,_,_=environment(state,config,bin_dir);process=Processes(state,env)
            try:process.command('test',['bash',ASSETS/'test.sh'],timeout=420)
            finally:process.close()
            return
    with lock(state):
        if args.command=='reset':
            require((state/'settings.json').is_file(),'refusing to reset an unrecognized state directory')
            if not args.yes:
                print(f'Would erase devnet data at {state}. Repeat with --yes.');return
            for child in state.iterdir():
                if child.name=='.lock':continue
                if child.is_dir() and not child.is_symlink():shutil.rmtree(child)
                else:child.unlink()
            print('Devnet reset.');return
        marker=state/'settings.json'
        if not marker.exists():
            require(not any(p.name!='.lock' for p in state.iterdir()),'state directory is not empty or recognized')
            marker.write_text(json.dumps(config,indent=2)+'\n')
        run(state,config,bin_dir)


if __name__=='__main__':
    def interrupt(_signal,_frame):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupt)
    try:main()
    except KeyboardInterrupt:print('Devnet stopped.',file=sys.stderr)
    except (RuntimeError,OSError,ValueError,subprocess.CalledProcessError) as error:
        print('devnet: '+str(error),file=sys.stderr);sys.exit(1)
