"""Docker transport for shared check payloads; no persistent service changes."""
from datetime import datetime,timezone
import os
from pathlib import Path
import secrets
import sys

from runtime import docker,operation_lock,wait_seconds
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'common'))
from check_jobs import CHECKS,LIBRARIES,environment,ACTIONS,requirements,readonly_command
from stack_config import load
LOCAL=Path(__file__).resolve().parent


def start(action):
    if action not in ACTIONS:raise ValueError('unknown check action')
    scripts=ACTIONS[action]
    needs=requirements(scripts)
    name='eez-localnet-check-'+datetime.now(timezone.utc).strftime('%y%m%d%H%M')+'-'+secrets.token_hex(4)
    args=[]
    files={**LIBRARIES,**{script:(CHECKS/script,'/'+script) for script in scripts}}
    env=environment(LOCAL/'network.yml')
    mounts=['type=volume,source=eez-localnet-414141-genesis,target=/public,readonly']
    network='eez-localnet-l1_l1'
    image=load(LOCAL/'network.yml','prepare')['services']['prepare']['image']
    if needs['pbs']:
        mounts.append('type=volume,source=eez-localnet-414141-pbs,target=/pbs'+('' if action=='probe-pbs' else ',readonly'))
    if needs['deployment']:mounts.append('type=volume,source=eez-localnet-hydrationx-424242-deployment,target=/out,readonly')
    if needs['explorers']:network='eez-localnet-explorers_explorers'
    if action=='probe-pbs':
        image=os.environ.get('EEZ_LOCALNET_DEPLOY_IMAGE','')
        if not image:raise ValueError('select EEZ_LOCALNET_DEPLOY_IMAGE for fixture signing')
        files['signer']=(LOCAL/'sign-fixture.sh','/sign-fixture.sh')
        files['fixtures']=(LOCAL/'fixtures/l2-fixtures.env','/l2-fixtures.env')
        env['EEZ_CANARY_ID']=name
    for role,(path,target) in files.items():
        config=name+'-'+role.replace('.','-')
        docker('config','create','--label','com.docker.stack.namespace=eez-localnet-l1',config,str(path))
        args+=['--config','source='+config+',target='+target]
    for key,value in env.items():args+=['--env',key+'='+value]
    for mount in mounts:args+=['--mount',mount]
    commands=readonly_command(scripts) if action!='probe-pbs' else 'bash /sign-fixture.sh'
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
