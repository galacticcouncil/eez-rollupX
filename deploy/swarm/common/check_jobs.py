"""Shared check payloads and public context; transport/signing stay with the target."""
from pathlib import Path
from stack_config import profile

CHECKS=Path(__file__).resolve().parent/'checks'
LIBRARIES={
    'health':(CHECKS/'lib/pbs.sh','/pbs-health.sh'),
    'rpc':(CHECKS/'lib/runtime.sh','/rpc.sh'),
    'genesis':(CHECKS/'lib/genesis.sh','/genesis.sh'),
    'peers':(CHECKS/'lib/peers.sh','/pbs-peers.sh'),
}
ROLLUP=Path(__file__).resolve().parent/'rollup'
DEPENDENCIES={
    'quorum-posts.sh':{'decoder':(ROLLUP/'quorum-evidence.py','/quorum-evidence.py')},
    'quorum-capabilities.sh':{'capabilities':(ROLLUP/'quorum-capabilities.py','/quorum-capabilities.py')},
}


def environment(network):
    configuration=profile(network)
    values=configuration.get('checks')
    if not isinstance(values,dict) or any(not isinstance(k,str) or not k.startswith('EEZ_') for k in values):
        raise ValueError('invalid public check context')
    result={k:str(v) for k,v in values.items()}
    for layer in ('L1','L2'):
        key='EEZ_'+layer+'_CHAIN_ID'
        chain=str(configuration['values'][layer+'_CHAIN_ID'])
        if key in result and result[key]!=chain:
            raise ValueError('check chain ID differs from network profile')
        result[key]=chain
    return result

# Payload requirements are transport-neutral. Scheduling, retry ownership and
# signed submission remain with each network's controller.
ACTIONS={
    'check':('l1.sh',), 'check-pbs':('pbs.sh',),
    'check-all':('l1.sh','pbs.sh','l2.sh'), 'check-explorers':('explorers.sh',),
    'probe-pbs':('canary.sh',),
    'check-peers':('peers.sh',),
}


def requirements(scripts):
    names=set(scripts)
    return {'pbs':bool(names & {'pbs.sh','canary.sh'}),
            'deployment':'l2.sh' in names,
            'explorers':'explorers.sh' in names}


def readonly_command(scripts):
    if not scripts or any(name not in ('l1.sh','pbs.sh','l2.sh','explorers.sh','peers.sh') for name in scripts):
        raise ValueError('only read-only readiness checks may be retried')
    return ' && '.join('bash /'+name for name in scripts)
