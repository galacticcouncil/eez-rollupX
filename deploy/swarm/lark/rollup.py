"""Prepare public Lark rollup stacks/configs offline; never create keys or submit jobs."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'common'))
from stack_config import load
from lifecycle import ROOT, PREFIX, L2, SIGNERS, DeploymentError, receipt_from_logs, require

REPO = ROOT.parents[2]
ACCOUNTS = {'deployer', 'poster', 'attester', 'oracle_updater', 'pepl_keeper',
            'treasury_owner', 'treasury_recipient'}
IMAGES = {'node', 'signer', 'deploy', 'explorer_backend', 'explorer_frontend'}


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode()


def read_inputs(path):
    raw = Path(path).read_bytes()
    require(len(raw) <= 65536, 'rollup input file is too large')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'duplicate rollup input field')
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def validate_images(images):
    require(isinstance(images, dict) and set(images) == IMAGES, 'expected five image references')
    for image in images.values():
        require(isinstance(image, str) and '://' not in image and bool(re.fullmatch(
            r'[a-z0-9][a-z0-9./:_-]*@sha256:[0-9a-f]{64}', image)), 'images require immutable digest references')


def validate(value):
    require(isinstance(value, dict) and set(value) == {
        'schema', 'node_id', 'receipt', 'images', 'accounts', 'l2_prefunds'}, 'invalid public rollup inputs')
    require(type(value['schema']) is int and value['schema'] == 1, 'unsupported rollup input schema')
    require(isinstance(value['node_id'], str) and bool(re.fullmatch(r'[a-z0-9]{25}', value['node_id'])),
            'invalid Lark data-node ID')
    receipt_from_logs([{'line': 'LARK_PREPARED ' + json.dumps(value['receipt'])}])
    validate_images(value['images'])
    require(isinstance(value['accounts'], dict) and set(value['accounts']) == ACCOUNTS, 'invalid public role addresses')
    fixtures = json.loads((REPO / 'genesis.dev.json').read_text())['alloc']
    forbidden = {address.lower().removeprefix('0x') for address, entry in fixtures.items()
                 if int(entry.get('balance', '0'), 0) > 0}
    for address in value['accounts'].values():
        require(isinstance(address, str) and bool(re.fullmatch(r'0x[0-9a-fA-F]{40}', address))
                and int(address, 16) != 0, 'roles require nonzero Ethereum addresses')
        require(address.lower()[2:] not in forbidden, 'Lark cannot use public funded fixture accounts')
    accounts = {key: address.lower() for key, address in value['accounts'].items()}
    actors = [accounts[key] for key in ('deployer', 'poster', 'attester', 'oracle_updater', 'pepl_keeper')]
    require(len(set(actors)) == len(actors), 'deployment, posting, signing and Hydration roles must be distinct')
    require(value['receipt']['treasury'].lower() not in set(accounts.values()),
            'keep the L1 funding treasury separate from deployed rollup roles')
    funds = value['l2_prefunds']
    require(isinstance(funds, dict) and bool(funds), 'explicit private L2 prefunds are required')
    normalized = {}
    for address, amount in funds.items():
        require(isinstance(address, str) and address.lower() in set(accounts.values()),
                'prefunds must select declared private role addresses')
        require(isinstance(amount, str) and bool(re.fullmatch(r'[1-9][0-9]{0,77}', amount))
                and int(amount) < 2**256, 'prefunds require positive uint256 decimal strings')
        require(address.lower() not in normalized, 'duplicate prefund address')
        normalized[address.lower()] = hex(int(amount))
    return accounts, normalized


def prepare(value):
    value = deepcopy(value)
    accounts, funds = validate(value)
    base = json.loads((REPO / 'genesis.json').read_text())
    require(all(int(entry.get('balance', '0'), 0) == 0 for entry in base['alloc'].values()),
            'production genesis base must not contain funded accounts')
    reserved = {address.lower().removeprefix('0x') for address in base['alloc']}
    reserved.add('0000000000000000000000000000000000000800')
    require(not (reserved & {address[2:] for address in accounts.values()}),
            'role addresses cannot select a system account or predeploy')
    base['config']['chainId'] = 696969
    base['config']['hydration'] = {'rulesVersion': 1, 'oracleUpdater': accounts['oracle_updater'],
                                   'peplKeeper': accounts['pepl_keeper']}
    for address, balance in funds.items():
        require(address not in base['alloc'], 'prefunds cannot replace a predeploy')
        base['alloc'][address] = {'balance': balance}
    base['alloc']['0x0000000000000000000000000000000000000800'] = {'nonce': '0x1', 'balance': '0x0'}
    configs = {}

    def config(label, content):
        digest = hashlib.sha256(content).hexdigest()
        name = L2 + '-' + label + '-' + digest[:12]
        configs[name] = {'sha256': digest, 'data': base64.b64encode(content).decode()}
        return name

    base_bytes = encoded(base)
    public_profile = {'schema': 1, 'receipt': value['receipt'], 'accounts': accounts,
                      'genesis_base_sha256': hashlib.sha256(base_bytes).hexdigest()}
    values = {'EEZ_LARK_DATA_NODE': value['node_id'],
              'EEZ_LARK_FEE_RECIPIENT': value['receipt']['treasury'],
              'EEZ_LARK_ROLLUP_PROFILE_CONFIG': config('rollup-profile', encoded(public_profile)),
              'EEZ_LARK_ROLLUP_GENESIS_CONFIG': config('rollup-genesis', base_bytes)}
    for role, key in [('node', 'NODE'), ('signer', 'SIGNER'), ('deploy', 'DEPLOY'),
                      ('explorer_backend', 'BLOCKSCOUT'), ('explorer_frontend', 'EXPLORER_FRONTEND')]:
        values['EEZ_LARK_' + key + '_IMAGE'] = value['images'][role]

    def render(component):
        text = json.dumps(load(ROOT / 'network.yml', component))
        def resolve(match):
            require(match[1] in values, 'unresolved rollup stack input')
            return values[match[1]]
        text = re.sub(r'\$\{([A-Z][A-Z0-9_]*):\?[^}]+\}', resolve, text)
        require('${' not in text, 'unsupported unresolved stack input')
        spec = json.loads(text)
        for key, definition in spec.get('configs', {}).items():
            if 'file' not in definition:
                continue
            path = Path(definition['file']).resolve()
            allowed = (ROOT, ROOT.parent / 'common', REPO / 'deploy/explorers')
            require(any(path.is_relative_to(root.resolve()) for root in allowed),
                    'Lark configs cannot include fixtures or private operator files')
            name = config(path.stem.replace('_', '-'), path.read_bytes())
            spec['configs'][key] = {'external': True, 'name': name}
        return spec

    stacks = {L2 + '-deploy': render('l2-deploy'), L2: render('l2'),
              SIGNERS: render('signers'), PREFIX + '-explorers': render('explorers')}
    volumes = sorted({definition['name'] for spec in stacks.values()
                      for definition in spec.get('volumes', {}).values() if definition.get('external')})
    secrets = sorted({definition['name'] for spec in stacks.values()
                      for definition in spec.get('secrets', {}).values() if definition.get('external')})
    pin = subprocess.check_output(['git', '-C', str(REPO), 'ls-tree', 'HEAD', 'eez-core-protocol'], text=True).split()[2]
    return {'schema': 1, 'status': 'prepared-only', 'inputs_sha256': hashlib.sha256(encoded(value)).hexdigest(),
            'protocol_revision': pin,
            'cargo_lock_sha256': hashlib.sha256((REPO / 'Cargo.lock').read_bytes()).hexdigest(), 'network': {'name': PREFIX,
            'l1_chain_id': 686868, 'l2_chain_id': 696969, 'node_id': value['node_id']},
            'source_revision': subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip(),
            'images': value['images'], 'accounts': accounts, 'genesis_base': base,
            'configs': configs, 'stacks': stacks, 'required_volumes': volumes, 'required_secrets': secrets,
            'qualification': {'images_verified': False, 'broadcast_submitted': False,
                              'runtime_deployed': False, 'public_access_configured': False}}
