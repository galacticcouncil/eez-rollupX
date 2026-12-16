"""Remove completed one-shot jobs without forgetting their submission history."""
from datetime import datetime, timezone
import json
import re
import time
import yaml

from lifecycle import CONFIG_NAME, L1, digest, fingerprint, private_write, require


def owned(name):
    return bool(re.fullmatch(CONFIG_NAME, name))


def one_shot(service):
    return service.get('deployment', {}).get('restartPolicy', {}).get('condition') == 'none'


def references(value, names):
    """Include previous runtime stack specs so manual rollback configs survive."""
    if isinstance(value, dict):
        return set().union(*(references(item, names) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(references(item, names) for item in value))
    return {value} if isinstance(value, str) and value in names else set()


def cleanup(operator, *, apply=False):
    api, state = operator.api, operator.state
    data = state.data
    require(data.get('rollup', {}).get('phase') in ('ready', 'started'),
            'finish and qualify rollup bootstrap before cleanup')
    runtime = {stack for stack, _ in operator.runtime_roles().values()}
    services = api.get('services')
    before = {item['serviceName']: (item['id'], fingerprint(item)) for item in services}
    by_stack = {}
    for item in services:
        by_stack.setdefault(item.get('stack'), []).append(item)
    operator.validate_node(data['node_id'])
    for name in runtime:
        entry = data['stacks'][name]
        saved = api.get('stacks/' + name + '/file')
        expected = data.get('fingerprints') if name == L1 else entry.get('fingerprints')
        require(entry['status'] == 'submitted' and digest(yaml.safe_load(saved['spec']['compose'])) == digest(entry['compose'])
                and expected == {s['serviceName']: fingerprint(s) for s in by_stack.get(name, [])},
                'runtime changed; reconcile before cleanup')
        require(all(data['services'].get(s['serviceName']) == s['id']
                    and s['replicas'] == entry['compose']['services'][s['serviceName'].split('_', 1)[1]]['deploy']['replicas']
                    for s in by_stack.get(name, [])), 'runtime identity or replicas changed before cleanup')
    candidates = []
    kept = []
    for name, entry in sorted(data['stacks'].items()):
        if name in runtime or not owned(name):
            continue
        archive = entry.get('cleanup')
        if archive and archive['status'] == 'removed':
            require(not by_stack.get(name), 'archived job unexpectedly reappeared')
            continue
        items = by_stack.get(name, [])
        if archive and archive['status'] == 'pending' and not items:
            candidates.append(name)
            continue
        if len(items) != 1 or entry['status'] != 'submitted' or len(entry['compose']['services']) != 1:
            kept.append(name)
            continue
        service = items[0]
        if (service['serviceName'] not in {name + '_' + role for role in entry['compose']['services']}
                or data['services'].get(service['serviceName']) != service['id'] or not one_shot(service)):
            kept.append(name)
            continue
        tasks = api.get('services/' + service['id'] + '/tasks')
        if len(tasks) == 1 and tasks[0].get('state') == 'complete':
            candidates.append(name)
        else:
            kept.append(name)
    if apply:
        stamp = datetime.now(timezone.utc).strftime('%y%m%d%H%M')
        backup = state.directory / ('state-before-cleanup-' + stamp + '.json')
        if not backup.exists():
            private_write(backup, json.dumps(data, indent=2) + '\n')
    for name in candidates if apply else ():
        entry = data['stacks'][name]
        current = api.get('stacks/' + name + '/services')
        if current:
            require(len(current) == 1, 'job changed before cleanup')
            service = current[0]
            require((service['id'], fingerprint(service)) == before.get(service['serviceName'])
                    and service.get('stack') == name and one_shot(service), 'job identity changed before cleanup')
            tasks = api.get('services/' + service['id'] + '/tasks')
            require(len(tasks) == 1 and tasks[0].get('state') == 'complete', 'job is no longer complete')
            entry['cleanup'] = {'status': 'pending', 'service_id': service['id'],
                                'tasks': [{k: task.get(k) for k in ('id', 'state', 'desiredState', 'exitCode')}
                                          for task in tasks],
                                'at': datetime.now(timezone.utc).isoformat()}
            state.save()
            api.delete('stacks/' + name)
            deadline = time.monotonic() + min(operator.timeout, 60)
            while api.get('stacks/' + name + '/services'):
                require(time.monotonic() < deadline, 'job deletion is pending; rerun cleanup to reconcile')
                time.sleep(1)
        require(entry.get('cleanup', {}).get('status') == 'pending', 'job vanished without a cleanup journal')
        # Stack removal and saved stackfile deletion are separate Swarmpit APIs.
        api.delete('stacks/' + name + '/file')
        entry['cleanup']['status'] = 'removed'
        state.save()
        print('Archived completed EEZ job ' + name, flush=True)
    configs = api.get('configs')
    names = {item['configName'] for item in configs}
    # Also reserve configs still referenced by failed/pending jobs and rollback specs.
    protected = set()
    for name, entry in data['stacks'].items():
        if entry.get('cleanup', {}).get('status') == 'removed' or (not apply and name in candidates):
            continue
        protected |= references(entry, names)
        if name in runtime:
            saved = api.get('stacks/' + name + '/file')
            for key in ('spec', 'previousSpec'):
                if saved.get(key, {}).get('compose'):
                    protected |= references(yaml.safe_load(saved[key]['compose']), names)
    current = api.get('services')
    for service in current:
        # Preview models removal of candidates; all other namespaces protect configs too.
        if not apply and service.get('stack') in candidates:
            continue
        protected |= references(service.get('configs', []), names)
    recorded = data.get('resources', {}).get('configs', {})
    if apply:
        identities = {item['id'] for item in configs}
        for name, identity in data.get('cleaned_configs', {}).items():
            if identity not in identities and recorded.get(name) == identity:
                del recorded[name]
                state.save()
    unused = [item for item in configs if owned(item['configName']) and item['configName'] not in protected
              and recorded.get(item['configName']) == item['id']]
    for item in unused if apply else ():
        name, identity = item['configName'], item['id']
        # Recheck cluster-wide use immediately before each config deletion.
        require(not any(identity == c.get('id') for service in api.get('services')
                        for c in service.get('configs', [])), 'config became referenced during cleanup')
        data.setdefault('cleaned_configs', {})[name] = identity
        state.save()
        api.delete('configs/' + identity)
        require(not any(c['id'] == identity for c in api.get('configs')), 'config deletion is inconclusive')
        del recorded[name]
        state.save()
        print('Removed unused EEZ config ' + name, flush=True)
    after = {item['serviceName']: (item['id'], fingerprint(item)) for item in api.get('services')}
    removed = {item['serviceName'] for item in services if item.get('stack') in candidates} if apply else set()
    require(after == {name: value for name, value in before.items() if name not in removed},
            'service inventory changed during cleanup; inspect before continuing')
    return {'applied': apply, 'completed_jobs': candidates, 'unused_configs': [item['configName'] for item in unused],
            'retained_jobs': kept, 'runtime_stacks_preserved': sorted(runtime)}
