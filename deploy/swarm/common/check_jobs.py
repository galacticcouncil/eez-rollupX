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


def environment(network):
    values=profile(network).get('checks')
    if not isinstance(values,dict) or any(not isinstance(k,str) or not k.startswith('EEZ_') for k in values):
        raise ValueError('invalid public check context')
    return {k:str(v) for k,v in values.items()}
