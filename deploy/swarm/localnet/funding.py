"""Fund owned fixtures while the treasury/poster nonce is idle."""
from datetime import datetime,timezone
import json
from pathlib import Path
import secrets
import sys
import time
from runtime import DockerRuntime,docker,operation_lock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'common'))
from check_jobs import LIBRARIES,environment
from runtime_lifecycle import job_complete

LOCAL=Path(__file__).resolve().parent
COMMON=LOCAL.parent/'common'


def fund(timeout=240):
    owner=DockerRuntime(timeout);owner.preflight()
    replicas=owner.inspect(('l2-node',))['l2-node']['Spec']['Mode']['Replicated']['Replicas']
    builder_replicas=owner.inspect(('builder',))['builder']['Spec']['Mode']['Replicated']['Replicas']
    image=json.loads(docker('service','inspect','eez-localnet-hydrationx-deploy_deploy'))[0]['Spec']['TaskTemplate']['ContainerSpec']['Image']
    name='eez-localnet-fund-reserves-'+datetime.now(timezone.utc).strftime('%y%m%d%H%M')+'-'+secrets.token_hex(4)
    files={**LIBRARIES,'job':(LOCAL/'scripts/fund-reserves.py','/fund-reserves.py'),
           'policy':(COMMON/'funding.json','/funding.json'),'fixtures':(LOCAL/'fixtures/l2-fixtures.env','/l2-fixtures.env')}
    args=[]
    for role,(path,target) in files.items():
        config=name+'-'+role
        docker('config','create','--label','com.docker.stack.namespace=eez-localnet-l1',config,str(path))
        args+=['--config','source='+config+',target='+target]
    for key,value in environment(LOCAL/'network.yml').items():args+=['--env',key+'='+value]
    # The fixture treasury is also the poster. Pause only its Composer so a
    # background batch cannot race this funding nonce; always restore its target.
    try:
        docker('service','scale','--detach=true',owner.roles['l2-node']+'=0');owner.wait(('l2-node',),0)
        # A live builder can auction a coinbase top-up as block revenue and pay
        # it straight to the proposer. Fund through canonical fallback instead.
        docker('service','scale','--detach=true',owner.roles['builder']+'=0');owner.wait(('builder',),0)
        docker('service','create','--detach=true','--name',name,'--label','com.docker.stack.namespace=eez-localnet-l1',
            '--restart-condition','none','--constraint','node.labels.platform.data==true','--network','eez-localnet-l1_l1',
            '--limit-cpu','0.5','--limit-memory','256M','--log-driver','json-file','--log-opt','max-size=5m','--log-opt','max-file=2',
            '--mount','type=volume,source=eez-localnet-414141-genesis,target=/public,readonly',
            '--mount','type=volume,source=eez-localnet-414141-pbs,target=/pbs',*args,
            '--entrypoint','bash',image,'-c','source /rpc.sh; check_l1 && python3 /fund-reserves.py')
        print('Retained reserve funding job: '+name,flush=True)
        deadline=time.monotonic()+timeout
        while True:
            ids=docker('service','ps','--no-trunc','-q',name).split()
            tasks=json.loads(docker('inspect','--type','task',*ids)) if ids else []
            if job_complete([{'state':task['Status']['State']} for task in tasks]):
                if tasks[0]['Status'].get('ContainerStatus',{}).get('ExitCode')!=0:raise RuntimeError('funding job has no successful exit proof')
                print(docker('service','logs','--raw',name),flush=True);break
            if time.monotonic()>=deadline:raise RuntimeError('funding inconclusive; inspect retained journal, never resign blindly')
            time.sleep(2)
        fee=json.loads((COMMON/'funding.json').read_text())['fee_cap_wei']
        docker('service','update','--detach=true','--env-add','EEZ_L1_POSTBATCH_MAX_FEE_PER_GAS='+fee,
            '--env-add','EEZ_L1_POSTBATCH_MAX_FEE_PER_BLOB_GAS='+fee,
            '--env-add','EEZ_L1_POSTBATCH_MAX_PRIORITY_FEE=1000000000',owner.roles['l2-node'])
    finally:
        docker('service','scale','--detach=true',owner.roles['builder']+'='+str(builder_replicas));owner.wait(('builder',),builder_replicas)
        docker('service','scale','--detach=true',owner.roles['l2-node']+'='+str(replicas));owner.wait(('l2-node',),replicas)


if __name__=='__main__':
    with operation_lock():fund()
