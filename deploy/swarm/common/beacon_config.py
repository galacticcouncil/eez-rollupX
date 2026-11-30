"""Consensus discovery policy shared by bootstrap and explicit repair paths."""

def configure(spec, role, launcher, peers=None):
    service=spec['services'][role]
    command=service['command']
    prefixes=('--enr-address=','--enr-udp-port=','--discovery-port=')
    if peers is not None:prefixes+=('--libp2p-addresses=',)
    command[:]=[arg for arg in command if arg not in ('--disable-discovery','--disable-enr-auto-update')
                and not arg.startswith(prefixes)]
    command+=['--discovery-port=9000','--enr-udp-port=9000','--disable-enr-auto-update']
    if peers is not None:
        command+=['--libp2p-addresses='+','.join('/dns4/'+host+'/tcp/9000/p2p/'+peer
                    for host,peer in sorted(peers.items()) if host!=role)]
    service['entrypoint']=['bash','/lighthouse-start.sh']
    spec.setdefault('configs',{})['discovery_start_v1']={'external':True,'name':launcher}
    mounts=service.setdefault('configs',[])
    if not any(mount.get('target')=='/lighthouse-start.sh' for mount in mounts):
        mounts.append({'source':'discovery_start_v1','target':'/lighthouse-start.sh'})
