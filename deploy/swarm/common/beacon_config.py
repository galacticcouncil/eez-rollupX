"""Consensus discovery policy shared by bootstrap and explicit repair paths."""
import re
from check_jobs import environment
from stack_config import load


def mesh_addresses(role, peers):
    if (set(peers) != {'beacon', 'builder-beacon', 'hydrationx-beacon'} or role not in peers
            or len(set(peers.values())) != 3
            or any(not isinstance(peer, str) or not re.fullmatch(r'[a-zA-Z0-9]{6,128}', peer) for peer in peers.values())):
        raise ValueError('expected three distinct consensus peer identities')
    return ','.join('/dns4/'+('l1-beacon' if host == 'beacon' else host)+'/tcp/9000/p2p/'+peer for host, peer in sorted(peers.items()) if host != role)


def peer_stack(profile, identity_config):
    spec = load(profile, 'beacon-peers')
    spec['services']['beacon-peers']['environment'] = environment(profile)
    spec['configs']['identities'] = {'external': True, 'name': identity_config}
    return spec

def configure(spec, role, launcher, peers=None):
    service=spec['services'][role]
    command=service['command']
    prefixes=('--enr-address=','--enr-udp-port=','--discovery-port=')
    if peers is not None:prefixes+=('--libp2p-addresses=',)
    command[:]=[arg for arg in command if arg not in ('--disable-discovery','--disable-enr-auto-update')
                and not arg.startswith(prefixes)]
    command+=['--discovery-port=9000','--enr-udp-port=9000','--disable-enr-auto-update']
    if peers is not None:
        command+=['--libp2p-addresses='+mesh_addresses(role, peers)]
    service['entrypoint']=['bash','/lighthouse-start.sh']
    spec.setdefault('configs',{})['discovery_start_v1']={'external':True,'name':launcher}
    mounts=service.setdefault('configs',[])
    if not any(mount.get('target')=='/lighthouse-start.sh' for mount in mounts):
        mounts.append({'source':'discovery_start_v1','target':'/lighthouse-start.sh'})
