"""Docker transport for shared check payloads; no persistent service changes."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
import secrets
import sys

from runtime import docker,operation_lock,wait_seconds
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'common'))
from check_jobs import CHECKS,LIBRARIES,environment
from stack_config import load
LOCAL=Path(__file__).resolve().parent


def start(action):
    choices={'check':['l1.sh'],'check-pbs':['pbs.sh'],'check-all':['l1.sh','pbs.sh','l2.sh'],
             'check-explorers':['explorers.sh'],'probe-pbs':['canary.sh']}
    if action not in choices:raise ValueError('unknown check action')
    name='eez-localnet-check-'+datetime.now(timezone.utc).strftime('%y%m%d%H%M')+'-'+secrets.token_hex(4)
    args=[]
    files={**LIBRARIES,**{script:(CHECKS/script,'/'+script) for script in choices[action]}}
    env=environment(LOCAL/'network.yml')
    mounts=['type=volume,source=eez-localnet-414141-genesis,target=/public,readonly']
    network='eez-localnet_l1'
    image=load(LOCAL/'network.yml','prepare')['services']['prepare']['image']
    if action in ('check-pbs','check-all','probe-pbs'):
        mounts.append('type=volume,source=eez-localnet-414141-pbs,target=/pbs'+('' if action=='probe-pbs' else ',readonly'))
    if action=='check-all':mounts.append('type=volume,source=eez-localnet-424242-deployment,target=/out,readonly')
    if action=='check-explorers':network='eez-localnet-explorers_explorers'
    if action=='probe-pbs':
        image=os.environ.get('EEZ_LOCALNET_DEPLOY_IMAGE','')
        if not image:raise ValueError('select EEZ_LOCALNET_DEPLOY_IMAGE for fixture signing')
        files['signer']=(LOCAL/'sign-fixture.sh','/sign-fixture.sh')
        files['fixtures']=(LOCAL/'fixtures/l2-fixtures.env','/l2-fixtures.env')
        env['EEZ_CANARY_ID']=name
    for role,(path,target) in files.items():
        config=name+'-'+role.replace('.','-')
        docker('config','create','--label','com.docker.stack.namespace=eez-localnet',config,str(path))
        args+=['--config','source='+config+',target='+target]
    for key,value in env.items():args+=['--env',key+'='+value]
    for mount in mounts:args+=['--mount',mount]
    commands=' && '.join('bash /'+script for script in choices[action])
    if action=='probe-pbs':commands='bash /sign-fixture.sh'
    # The controller owns retries for read-only checks; a signed bundle is submitted once.
    command=commands if action=='probe-pbs' else 'for ((attempt=1; attempt<=80; attempt++)); do '+commands+' && exit 0; sleep 12; done; exit 1'
    docker('service','create','--detach=true','--name',name,'--restart-condition','none',
        '--constraint','node.labels.platform.data==true','--limit-cpu','1','--limit-memory','256M',
        '--log-driver','json-file','--log-opt','max-size=20m','--log-opt','max-file=3',
        '--network',network,*args,'--entrypoint','bash',image,'-c',command)
    print('Check task exit: docker service ps '+name+' --no-trunc',flush=True)


if __name__=='__main__':
    try:
        if len(sys.argv)!=2:raise ValueError('select a check action')
        if sys.argv[1]=='probe-pbs':
            with operation_lock():start(sys.argv[1])
        else:start(sys.argv[1])
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
        print('local checks: '+str(error),file=sys.stderr);sys.exit(1)
