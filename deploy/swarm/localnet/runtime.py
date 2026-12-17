"""Docker CLI transport for the common installed-runtime lifecycle."""
from copy import deepcopy
from contextlib import contextmanager
import fcntl
import json
import os
import re
from pathlib import Path
import subprocess
import stat
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'common'))
from runtime_lifecycle import change, settled

ROLES = {
    'execution':'eez-localnet-l1_execution', 'beacon':'eez-localnet-l1_beacon',
    'validator':'eez-localnet-l1_validator', 'postgres':'eez-localnet-pbs_postgres',
    'redis':'eez-localnet-pbs_redis', 'relay-housekeeper':'eez-localnet-pbs_relay-housekeeper',
    'relay-api':'eez-localnet-pbs_relay-api', 'builder':'eez-localnet-builder_builder',
    'builder-beacon':'eez-localnet-builder_builder-beacon', 'mev-boost':'eez-localnet-boost_mev-boost',
    'proof-signer':'eez-localnet-hydrationx-signers_signer-1', 'l2-beacon':'eez-localnet-hydrationx_beacon',
    'l2-node':'eez-localnet-hydrationx_composer',
}
EXPLORERS = {role:'eez-localnet-explorers_'+role for role in (
    'l1-blockscout','hydrationx-blockscout','l1-web','hydrationx-web','l1-gateway','hydrationx-gateway','verifier')}
EXPLORERS['explorer-db'] = 'eez-localnet-explorers_postgres'
SIGNERS = {'proof-signer-'+str(i):'eez-localnet-hydrationx-signers_signer-'+str(i) for i in (2,3)}
PEERS = {'beacon-peers':'eez-localnet-peers_beacon-peers'}
LOCK_DIR = Path('/tmp/eez-localnet-reset')


@contextmanager
def operation_lock():
    """Reuse the existing cross-checkout reset lock; do not add another state format."""
    LOCK_DIR.mkdir(mode=0o700,exist_ok=True)
    info = LOCK_DIR.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeError('localnet operation lock directory must be private and owned by the current user')
    descriptor = os.open(LOCK_DIR/'lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(descriptor,'r+') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another localnet lifecycle/setup operation is running') from None
        yield


def docker(*args, input=None, env=None):
    result = subprocess.run(['docker',*args],input=input,env=env,
                            capture_output=True,text=True,timeout=120)
    if result.returncode:
        # Docker error bodies can include configuration; never echo them here.
        raise RuntimeError('Docker '+ ' '.join(args[:2])+' failed; inspect the owned EEZ resources')
    return result.stdout


def stable_spec(service):
    spec = deepcopy(service['Spec'])
    if 'Replicated' not in spec.get('Mode', {}):
        raise ValueError('EEZ runtime must use replicated services')
    spec['Mode']['Replicated'].pop('Replicas',None)
    return spec


class DockerRuntime:
    def __init__(self, timeout, roles=None):
        self.timeout = timeout
        self.whole_network = roles is None
        self.roles = dict(ROLES if roles is None else roles)
        self.owned = {}

    def inspect(self, roles):
        services = json.loads(docker('service','inspect',*(self.roles[role] for role in roles)))
        by_name = {service['Spec']['Name']:service for service in services}
        if set(by_name) != {self.roles[role] for role in roles}:
            raise ValueError('incomplete EEZ service inventory')
        result = {}
        for role in roles:
            name = self.roles[role]
            service = by_name[name]
            if service['Spec'].get('Labels',{}).get('com.docker.stack.namespace') != name.split('_',1)[0]:
                raise ValueError('service does not belong to the expected EEZ stack')
            if role in self.owned:
                original = self.owned[role]
                if service['ID'] != original['ID'] or stable_spec(service) != stable_spec(original):
                    raise ValueError('EEZ service identity/configuration changed during lifecycle operation')
            result[role] = service
        return result

    def preflight(self):
        self.owned = self.inspect(tuple(self.roles))
        if 'l2-node' in self.roles:
            for stack, roles in (('hydrationx-signers', SIGNERS), ('peers', PEERS)):
                names = set(docker('service','ls','--filter',
                    'label=com.docker.stack.namespace=eez-localnet-'+stack,'--format','{{.Name}}').split())
                if roles is SIGNERS:
                    names.discard(ROLES['proof-signer'])
                if names:
                    if names != set(roles.values()):raise ValueError('partial/unrecognized '+stack+' installation')
                    self.roles.update(roles)
                    self.owned.update(self.inspect(tuple(roles)))
        if not self.whole_network:return
        names = set(docker('service','ls','--filter',
            'label=com.docker.stack.namespace=eez-localnet-explorers','--format','{{.Name}}').split())
        if names:
            if names != set(EXPLORERS.values()):
                raise ValueError('explorer installation is partial or has unrecognized roles')
            self.roles.update(EXPLORERS)
            self.owned.update(self.inspect(tuple(EXPLORERS)))

    def apply(self, roles, replicas):
        current = self.inspect(roles)
        changes = [role for role in roles
                   if current[role]['Spec']['Mode']['Replicated'].get('Replicas',1) != replicas]
        if replicas == 1:
            self.wait(tuple(role for role in changes if
                current[role]['Spec']['Mode']['Replicated'].get('Replicas',1)==0),0)
        if changes:
            self.inspect(roles)
            docker('service','scale','--detach=true',*(self.roles[role]+'='+str(replicas) for role in changes))
        self.wait(roles,replicas)
        return bool(changes)

    def wait(self, roles, replicas):
        deadline = time.monotonic()+self.timeout
        for role in roles:
            while True:
                identities = docker('service','ps','--no-trunc','-q',self.roles[role]).split()
                tasks = json.loads(docker('inspect','--type','task',*identities)) if identities else []
                normalized = [{'state':task['Status']['State'],'desiredState':task['DesiredState']} for task in tasks]
                if settled(normalized,replicas):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError('Timed out waiting for '+self.roles[role]+'; no automatic reset')
                time.sleep(0.2)
            print(self.roles[role]+': '+str(replicas)+' running task(s)',flush=True)


def wait_seconds():
    raw = os.environ.get('EEZ_LOCALNET_WAIT_SECONDS','180')
    if not re.fullmatch(r'[1-9][0-9]{0,3}',raw):
        raise ValueError('EEZ_LOCALNET_WAIT_SECONDS must be 1..9999')
    return int(raw)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('up','down','stop','l2-stop','explorer-stop'):
        raise ValueError('unknown installed-runtime action')
    seconds = wait_seconds()
    scope = None
    if sys.argv[1] == 'stop':scope = {role:ROLES[role] for role in ('execution','beacon','validator')}
    if sys.argv[1] == 'l2-stop':scope = {role:ROLES[role] for role in ('proof-signer','l2-beacon','l2-node')}
    if sys.argv[1] == 'explorer-stop':scope = EXPLORERS
    with operation_lock():
        change(DockerRuntime(seconds,scope),int(sys.argv[1]=='up'))
    print('localnet runtime '+('started; run check-all for semantic readiness.' if sys.argv[1]=='up'
                            else 'stopped; volumes, keys and configuration retained.'))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        print('localnet: '+str(error),file=sys.stderr)
        sys.exit(1)
