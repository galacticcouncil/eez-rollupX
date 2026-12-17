"""Deploy the local builder using the same upstream runtime/arguments as Lark."""
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

from runtime import DockerRuntime, docker, operation_lock, wait_seconds

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'common'))
from stack_config import load, render
from runtime_lifecycle import job_complete
from check_jobs import LIBRARIES,CHECKS,environment

LOCAL = Path(__file__).resolve().parent


def start(env=None, timeout=180):
    owner = DockerRuntime(timeout)
    required = ('execution','beacon','validator','postgres','redis','relay-housekeeper','relay-api')
    owner.owned = owner.inspect(required)
    existing = set(docker('service','ls','--filter','name=eez-localnet-builder_','--format','{{.Name}}').split())
    expected = {owner.roles[role] for role in ('builder','builder-beacon')}
    if existing:
        if existing != expected:
            raise ValueError('builder installation is partial or unrecognized')
        owner.owned.update(owner.inspect(('builder','builder-beacon')))
    # A new readonly job allows existing fixture networks to use the new runtime
    # without rerunning preparation or depending on historical bootstrap logs.
    name = 'eez-localnet-builder-bindings-'+datetime.now(timezone.utc).strftime('%y%m%d%H%M')+'-'+secrets.token_hex(4)
    files={**LIBRARIES,'bindings':(CHECKS/'builder-bindings.sh','/bindings.sh')}
    args=[]
    for role,(path,target) in files.items():
        docker('config','create','--label','com.docker.stack.namespace=eez-localnet-builder',name+'-'+role,str(path))
        args += ['--config','source='+name+'-'+role+',target='+target]
    for key,value in environment(LOCAL/'network.yml').items():args += ['--env',key+'='+value]
    image = load(LOCAL/'network.yml','pbs-bootstrap')['services']['bootstrap']['image']
    print('Public bindings job: '+name,flush=True)
    docker('service','create','--detach=true','--name',name,'--restart-condition','none',
           '--constraint','node.labels.platform.data==true','--network','eez-localnet-l1_l1',
           '--limit-cpu','1','--limit-memory','256M','--log-driver','json-file',
           '--log-opt','max-size=20m','--log-opt','max-file=3',
           '--mount','type=volume,source=eez-localnet-414141-genesis,target=/public,readonly',
           '--mount','type=volume,source=eez-localnet-414141-pbs,target=/pbs,readonly',
           *args,'--entrypoint','bash',image,'/bindings.sh')
    deadline = time.monotonic()+timeout
    while True:
        identities = docker('service','ps','--no-trunc','-q',name).split()
        tasks = json.loads(docker('inspect','--type','task',*identities)) if identities else []
        if job_complete([{'state':t['Status']['State']} for t in tasks]):
            if tasks[0]['Status'].get('ContainerStatus',{}).get('ExitCode') != 0:
                raise RuntimeError('bindings job has no successful exit proof')
            break
        if time.monotonic() >= deadline:
            raise RuntimeError('bindings job timed out; retained as '+name)
        time.sleep(1)
    logs = docker('service','logs','--raw',name)
    records = [line.split('EEZ_BUILDER_BINDINGS ',1)[1] for line in logs.splitlines() if 'EEZ_BUILDER_BINDINGS ' in line]
    if len(records)!=1:
        raise ValueError('bindings job has no unique public result; inspect '+name)
    bindings = json.loads(records[0])
    match = re.fullmatch(r'enode://[0-9a-f]{128}@([0-9.]+):30303',bindings.get('execution_peer',''))
    if bindings.get('schema')!=1 or match is None:
        raise ValueError('invalid execution binding')
    ipaddress.IPv4Address(match[1])
    if not re.fullmatch(r'/dns4/l1-beacon/tcp/9000/p2p/[a-zA-Z0-9]+',bindings.get('beacon_peer','')):
        raise ValueError('invalid beacon binding')
    enr=bindings.get('beacon_enr','')
    if not re.fullmatch(r'enr:[a-zA-Z0-9_-]{64,2048}',enr):
        raise ValueError('invalid beacon ENR binding')
    validator = load(LOCAL/'network.yml','l1')['services']['validator']['command']
    recipients = [v.split('=',1)[1] for v in validator if v.startswith('--suggested-fee-recipient=')]
    if len(recipients)!=1 or not re.fullmatch(r'0x[0-9a-fA-F]{40}',recipients[0]):
        raise ValueError('local L1 profile has no unique fee recipient')
    values = {**(os.environ if env is None else env),
        'EEZ_BUILDER_EXECUTION_PEER':bindings['execution_peer'],
        'EEZ_BUILDER_BEACON_PEER':bindings['beacon_peer'],
        'EEZ_BUILDER_BEACON_BOOTSTRAP':enr,
        'EEZ_BUILDER_FEE_RECIPIENT':recipients[0],
        'EEZ_BUILDER_CONFIG_PATH':'/pbs/builder.toml'}
    owner.inspect(tuple(owner.owned))  # Fence concurrent replacement/config changes before deploy.
    docker('stack','deploy','--detach=true','--resolve-image','never','-c','-',
           'eez-localnet-builder',input=json.dumps(render(LOCAL/'network.yml','builder')),env=values)


if __name__ == '__main__':
    try:
        seconds = wait_seconds()
        with operation_lock():
            start(timeout=seconds)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        print('builder-start stopped: '+str(error)+'; inspect the owned EEZ resources before retrying',file=sys.stderr)
        sys.exit(1)
