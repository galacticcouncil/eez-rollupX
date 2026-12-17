"""Public EEZ host routing through Lark's existing Traefik gateway."""
import base64
import hashlib
from pathlib import Path
import re
import json
import time
import urllib.request

from lifecycle import PREFIX, DeploymentError, require
from pbs import load_stack

ACCESS = PREFIX+'-access'


def prepare(node):
    spec = load_stack('access.yml', node)
    environment = spec['services']['gateway']['environment']
    hosts = {key: value for key, value in environment.items() if key.endswith('_HOST')}
    require(len(hosts) == 4 and len(set(hosts.values())) == 4, 'expected four distinct access hostnames')
    require(all(isinstance(value, str) and re.fullmatch(r'[a-z0-9-]+\.eez\.lark\.hydration\.cloud', value)
                for value in hosts.values()), 'access hostnames must use the EEZ Lark zone')
    configs = {}
    for key, definition in spec['configs'].items():
        content = Path(definition['file']).read_bytes()
        name = PREFIX+'-access-'+key+'-'+hashlib.sha256(content).hexdigest()[:12]
        configs[name] = base64.b64encode(content).decode()
        spec['configs'][key] = {'external': True, 'name': name}
    router = 'traefik.http.routers.'+ACCESS
    spec['services']['gateway']['deploy']['labels'] = {
        'traefik.enable': 'true', 'traefik.docker.network': 'gateway',
        router+'.rule': ' || '.join('Host(`'+host+'`)' for host in hosts.values()),
        router+'.entrypoints': 'websecure', router+'.tls': 'true',
        router+'.tls.certresolver': 'myresolver', router+'.service': ACCESS,
        'traefik.http.services.'+ACCESS+'.loadbalancer.server.port': '8080'}
    return {'stack': spec, 'configs': configs, 'hosts': hosts}


def preflight(api, installed):
    networks = [item for item in api.get('networks') if item.get('networkName') == 'gateway']
    require(len(networks) == 1, 'expected the existing Lark gateway network')
    for service in api.get('services'):
        if service.get('stack') == ACCESS:
            continue
        labels = service.get('labels') or {}
        if isinstance(labels, list):
            labels = {item.get('name', item.get('key', '')): item.get('value') for item in labels}
        rules = [str(value) for key, value in labels.items() if key.startswith('traefik.') and key.endswith('.rule')]
        require(not any(re.search(r'(?<![a-z0-9.-])'+re.escape(host)+r'(?![a-z0-9.-])', rule)
                        for host in installed['hosts'].values() for rule in rules),
                'an existing service already routes an EEZ hostname; refusing to shadow it')
    return networks[0]['id']


def verify(hosts, timeout=180):
    """Require trusted HTTPS, correct RPC fronts and working explorer origins."""
    def fetch(host, path='/', method=None, params=None):
        body = json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params or []}).encode() if method else None
        request = urllib.request.Request('https://'+host+path,data=body,
            headers={'Content-Type':'application/json'} if body else {})
        remaining=deadline-time.monotonic()
        require(remaining > 0 or timeout == 0, 'public readiness deadline expired')
        with urllib.request.urlopen(request,timeout=min(10,max(1,remaining))) as response:
            require(response.status == 200, 'access endpoint is not ready')
            data = response.read(4*1024*1024+1)
            require(len(data) <= 4*1024*1024, 'access response exceeds readiness limit')
            return data
    deadline = time.monotonic()+timeout
    while True:
        try:
            result = {}
            for layer, chain in (('L1',686868),('L2',696969)):
                host = hosts[layer+'_RPC_HOST']
                value = json.loads(fetch(host,method='eth_chainId'))
                require(int(value['result'],16) == chain, 'wrong public RPC chain')
                head=json.loads(fetch(host,method='eth_getBlockByNumber',params=['latest',False]))['result']
                require(-2 <= time.time()-int(head['timestamp'],16) <= 60, 'public RPC head is stale')
                require(isinstance(json.loads(fetch(host,method='eez_composerInfo')).get('result'),dict),
                        'public RPC must use the Composer front')
                for method in ('debug_traceTransaction', 'eez_executionWitnessByBlockHash'):
                    error = json.loads(fetch(host,method=method)).get('error',{})
                    require(error.get('code') == -32601, 'public RPC must not expose '+method)
                    if method == 'eez_executionWitnessByBlockHash':
                        require(error.get('message') == 'Method disabled on public RPC',
                                'public RPC must enforce the gateway witness filter')
                result[host] = {'chain_id':chain,'https':True,'composer_front':True}
                host = hosts[layer+'_EXPLORER_HOST']
                require(b'<html' in fetch(host).lower(), 'explorer homepage is not ready')
                blocks = int(json.loads(fetch(host,'/api/v2/stats'))['total_blocks'])
                require(blocks > 0, 'explorer has not indexed blocks')
                config = fetch(host,'/assets/envs.js')
                require(b'window.location' in config and b'wss' in config, 'explorer browser origin configuration is missing')
                result[host] = {'indexed_blocks':blocks,'https':True}
            return result
        except (ValueError, TypeError, KeyError, OSError, DeploymentError):
            if time.monotonic() >= deadline:
                raise DeploymentError('public HTTPS/RPC/explorer readiness did not pass; services remain retained') from None
            time.sleep(min(5,max(0,deadline-time.monotonic())))
