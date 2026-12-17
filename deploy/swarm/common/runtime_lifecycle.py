"""One dependency order for installed EEZ runtimes; transports retain ownership checks."""

UP = (
    ('postgres', 'redis', 'explorer-db', 'execution'),
    ('beacon',),
    ('relay-housekeeper',),
    ('relay-api',),
    ('builder',),
    ('builder-beacon', 'mev-boost', 'proof-signer', 'proof-signer-2', 'proof-signer-3'),
    ('validator',),
    ('l2-beacon',),
    ('beacon-peers',),
    ('l2-node',),
    ('l1-blockscout', 'hydrationx-blockscout', 'l1-web', 'hydrationx-web',
     'l1-gateway', 'hydrationx-gateway', 'verifier'),
    ('access',),
)
DOWN = tuple(tuple(reversed(group)) for group in reversed(UP))
TERMINAL = frozenset(('shutdown', 'complete', 'failed', 'rejected', 'remove'))


class JobFailure(RuntimeError):
    pass


def job_complete(tasks):
    if len(tasks) > 1:
        raise JobFailure('one-shot job has multiple attempts; inspect retained evidence')
    if tasks and tasks[0].get('state') in ('failed','rejected','shutdown','orphaned','remove'):
        raise JobFailure('one-shot job failed; inspect retained evidence')
    return bool(tasks and tasks[0].get('state') == 'complete')


def settled(tasks, replicas):
    """Desired shutdown is not actual writer termination; orphaned is inconclusive."""
    active = [task for task in tasks if task.get('state') not in TERMINAL]
    if replicas == 0:
        return not active
    return (len(active) == 1 and active[0].get('state') == 'running'
            and active[0].get('desiredState', 'running') == 'running')


def change(adapter, replicas):
    if type(replicas) is not int or replicas not in (0, 1):
        raise ValueError('runtime replicas must be zero or one')
    adapter.preflight()
    roles = set(adapter.roles)
    known = {role for group in UP for role in group}
    if not roles or not roles <= known:
        raise ValueError('runtime contains unknown or no roles')
    changed = False
    for group in (UP if replicas else DOWN):
        selected = tuple(role for role in group if role in roles)
        if selected:
            changed = adapter.apply(selected, replicas) or changed
    return changed
