"""Public transaction planning for the Swarm 2-of-3 attestation profile.

The transport signs and journals each transaction before submitting it. Planning
never mutates the chain or reads a private key. The existing manager is retained.
"""
from copy import deepcopy
from datetime import datetime
import json
import re


def address(value):
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-f]{40}', value) or int(value, 16) == 0:
        raise ValueError('expected a nonzero lowercase Ethereum address')
    return value


def word(value):
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-f]{64}', value) or int(value, 16) == 0:
        raise ValueError('expected a nonzero bytes32 value')
    return value


def agreement(line, not_before):
    try:
        event = json.loads(line)
        fields = event.get('fields', {})
        timestamp = datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00')).timestamp()
        return timestamp >= not_before and fields.get('event_name') == 'eez.node.prover.ready' and fields.get('attesters') == 3
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def plan(context, attesters, cast):
    """Five owner transactions, with activation deliberately last and separate."""
    if context.get('threshold') != 1 or context.get('owner') != context.get('sender'):
        raise ValueError('quorum migration requires the current owner and threshold one')
    sender = address(context['sender'])
    manager = address(context['manager'])
    registry = address(context['registry'])
    primary = {key: context[key] for key in ('attester', 'proof_system', 'vkey')}
    address(primary['attester']); address(primary['proof_system']); word(primary['vkey'])
    profile = word(context['network_profile'])
    if len(attesters) != 2 or len({primary['attester'], *attesters}) != 3:
        raise ValueError('three distinct signing keys are required')
    for attester in attesters:
        address(attester)
    nonce = int(context['nonce'], 16)
    if not 0 <= nonce < 2**64 - 5 or context['nonce'] != context['pending_nonce']:
        raise ValueError('owner nonce is invalid or transactions are pending')
    bytecode = context['bytecode']
    if not re.fullmatch(r'0x(?:[0-9a-f]{2})+', bytecode):
        raise ValueError('invalid verifier creation bytecode')
    members = [primary]
    transactions = []
    tag = cast('keccak', 'EEZ_ROLLUPX_VERIFICATION_KEY_V1')
    for index, attester in enumerate(attesters):
        computed = cast('compute-address', sender, '--nonce', str(nonce + index))
        match = re.fullmatch(r'Computed Address: (0x[0-9a-fA-F]{40})', computed)
        if not match:
            raise ValueError('unexpected pinned Foundry compute-address output')
        system = address(match[1].lower())
        constructor = cast('abi-encode', 'f(address)', attester)
        preimage = cast('abi-encode', 'f(bytes32,bytes32,address,address,address)',
                        tag, profile, registry, system, attester)
        vkey = word(cast('keccak', preimage))
        members.append({'attester': attester, 'proof_system': system, 'vkey': vkey})
        transactions.append({'step': 'deploy-' + str(index + 2), 'recipient': None,
                             'created_address': system, 'data': bytecode + constructor[2:], 'gas': 600000})
    if len({member['proof_system'] for member in members}) != 3:
        raise ValueError('verifier addresses must be distinct')
    for index, member in enumerate(members[1:], 2):
        transactions.append({'step': 'register-' + str(index), 'recipient': manager,
                             'data': cast('calldata', 'addProofSystem(address,bytes32)',
                                          member['proof_system'], member['vkey']), 'gas': 150000})
    transactions.append({'step': 'activate', 'recipient': manager,
                         'data': cast('calldata', 'setThreshold(uint256)', '2'), 'gas': 100000})
    price = 2 * int(context['base_fee'], 16) + 2_000_000_000
    if int(context['balance'], 16) < price * sum(tx['gas'] for tx in transactions):
        raise ValueError('owner cannot cover the complete quorum rollout')
    for offset, tx in enumerate(transactions):
        tx.update(sender=sender, target='l1', nonce=hex(nonce + offset), value='0x0', gas_price=price)
    return {'schema': 1, 'context': deepcopy(context), 'members': members, 'transactions': transactions}


def roster(members):
    if len(members) != 3:
        raise ValueError('expected three members')
    for key in ('attester', 'proof_system', 'vkey'):
        if len({member[key] for member in members}) != 3:
            raise ValueError('duplicate quorum identity')
    entries = []
    for index, member in enumerate(members, 1):
        address(member['attester']); address(member['proof_system']); word(member['vkey'])
        service = 'eez-proof-signer' if index == 1 else 'eez-proof-signer-' + str(index)
        entries.append(f"http://{service}:50061={member['attester']}={member['proof_system']}")
    return ','.join(entries)


def signer_stack(l2, secrets):
    """Reuse the primary signer's image, limits, launcher and placement exactly."""
    spec = deepcopy(l2)
    primary = spec['services']['eez-proof-signer']
    services = {}
    for index in (2, 3):
        service = deepcopy(primary)
        service['entrypoint'] = ['sh', '/l2-start.sh', 'signer', '/run/secrets/signer-env']
        # Extra signers receive their own key, never the primary's fixture/secret.
        service['configs'] = [mount for mount in service['configs'] if mount['target'] == '/l2-start.sh']
        service['environment'] = {**service.get('environment', {}), 'EEZ_SIGNER_INDEX': str(index)}
        service['secrets'] = [{'source': 'signer_' + str(index), 'target': 'signer-env'}]
        services['eez-proof-signer-' + str(index)] = service
    spec['services'] = services
    spec['volumes'] = {'deployment': spec['volumes']['deployment']}
    used = {mount['source'] for service in services.values() for mount in service['configs']}
    spec['configs'] = {key: value for key, value in spec['configs'].items() if key in used}
    spec['secrets'] = {'signer_' + str(index): {'external': True, 'name': secrets[index]} for index in (2, 3)}
    return spec


def sign_transaction(transaction, chain_id, cast, wallet):
    """Sign offline; private wallets use a mnemonic file, public fixtures may pass a phrase."""
    if cast('wallet', 'address', *wallet).lower() != transaction['sender']:
        raise ValueError('quorum owner wallet does not match the recorded sender')
    tx = deepcopy(transaction)
    arguments = ['mktx', '--legacy', '--chain', str(chain_id), '--nonce', str(int(tx['nonce'], 16)),
                 '--gas-limit', str(tx['gas']), '--gas-price', str(tx['gas_price']), '--value', '0',
                 '--rpc-url', 'http://127.0.0.1:1', '--rpc-timeout', '1', *wallet]
    if tx['recipient'] is None:
        arguments += ['--create', tx['data']]
    else:
        arguments += [tx['recipient'], tx['data']]
    tx['raw'] = cast(*arguments)
    if not re.fullmatch(r'0x(?:[0-9a-f]{2})+', tx['raw']) or len(tx['raw']) < 130:
        raise ValueError('invalid signed quorum transaction')
    tx['hash'] = word(cast('keccak', tx['raw']))
    return tx


def rollout(state, save, attesters, cast, wallet, chain_id, context, submit, publish, start, agree, verify):
    """Resume the same journal; activation follows three successful handshakes."""
    if 'plan' not in state:
        state['plan'] = plan(context(), attesters, cast)
        save()
    saved = state['plan']
    if [member['attester'] for member in saved['members'][1:]] != attesters:
        raise ValueError('quorum keys changed; refusing identity replacement')
    for index in range(4):
        transaction = saved['transactions'][index]
        if 'raw' not in transaction:
            saved['transactions'][index] = sign_transaction(transaction, chain_id, cast, wallet)
            save()  # Exact bytes/hash/nonce are durable before the first broadcast.
        submit(saved['transactions'][index])
    bindings = {key: saved['context'][key] for key in ('manager', 'registry')}
    bindings.update(schema=1, members=saved['members'], roster=roster(saved['members']))
    publish(bindings)
    start()
    if not state.get('activated'):
        agree()  # All three identities must be admitted, rather than merely listening.
        transaction = saved['transactions'][4]
        if 'raw' not in transaction:
            saved['transactions'][4] = sign_transaction(transaction, chain_id, cast, wallet)
            save()
        submit(saved['transactions'][4])
        state['activated'] = True
        save()
    verify(bindings)
