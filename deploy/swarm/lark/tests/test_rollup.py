"""Lark bundles bind private roles/genesis and keep preparation free of side effects."""
import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[2]
sys.path.insert(0, str(ROOT))
from rollup import ACCOUNTS, IMAGES, prepare, read_inputs
from lifecycle import DeploymentError


def inputs():
    accounts = {key: '0x' + format(i, '040x') for i, key in enumerate(sorted(ACCOUNTS), 101)}
    return {'schema': 1, 'node_id': 'a' * 25, 'receipt': {
        'schema': 1, 'l1_chain_id': 686868, 'l2_chain_id': 696969, 'validators': 64,
        'treasury': '0x' + '99' * 20, 'genesis_sha256': 'a' * 64,
        'genesis_hash': '0x' + 'b' * 64, 'genesis_time': 1,
        'genesis_validators_root': '0x' + 'c' * 64},
        'images': {key: 'ghcr.io/example/' + key + '@sha256:' + 'd' * 64 for key in IMAGES},
        'accounts': accounts, 'l2_prefunds': {address: '1000000000000000000' for address in accounts.values()}}


class RollupBundleTest(unittest.TestCase):
    def test_bundle_binds_ids_genesis_roles_and_stack_isolation(self):
        value = inputs()
        snapshot = deepcopy(value)
        result = prepare(value)
        self.assertEqual(value, snapshot)
        self.assertEqual(result, prepare(value))
        self.assertEqual(result['status'], 'prepared-only')
        self.assertFalse(any(result['qualification'].values()))
        base = result['genesis_base']
        self.assertEqual(base['config']['chainId'], 696969)
        self.assertEqual(base['config']['hydration']['oracleUpdater'], value['accounts']['oracle_updater'])
        self.assertEqual(base['alloc']['0x0000000000000000000000000000000000000800'], {'nonce': '0x1', 'balance': '0x0'})
        for address in value['l2_prefunds']:
            self.assertEqual(base['alloc'][address]['balance'], hex(10**18))
        runtime = result['stacks']['eez-lark-hydrationx']
        self.assertEqual(runtime['services']['composer']['environment']['EEZ_L1_CHAIN_ID'], '686868')
        self.assertEqual(runtime['services']['composer']['environment']['EEZ_L1_CHAIN'], 'devnet')
        self.assertEqual(runtime['services']['composer']['environment']['EEZ_L2_HTTP_API'], 'eth,net,web3,debug,trace')
        for spec in result['stacks'].values():
            for service in spec['services'].values():
                self.assertNotIn('ports', service)
                self.assertEqual(service['deploy']['placement']['constraints'], ['node.id == ' + value['node_id']])
            for definition in spec['configs'].values():
                self.assertTrue(definition['external'])
                self.assertIn(definition['name'], result['configs'])
        for config in result['configs'].values():
            content = base64.b64decode(config['data'])
            self.assertEqual(hashlib.sha256(content).hexdigest(), config['sha256'])
        self.assertEqual(runtime['services']['composer']['entrypoint'][-1], '/run/secrets/node-env')
        self.assertEqual(result['stacks']['eez-lark-hydrationx-signers']['services']['signer-1']['entrypoint'][-1], '/run/secrets/signer-env')
        self.assertEqual(result['stacks']['eez-lark-hydrationx-signers']['services']['signer-1']['secrets'], [
            {'source': 'tls_signer_1', 'target': 'prover-tls'}, {'source': 'signer_env', 'target': 'signer-env'}])
        self.assertNotIn('signer_env', {item['source'] for item in runtime['services']['composer']['secrets']})
        explorers = result['stacks']['eez-lark-explorers']
        self.assertEqual(explorers['services']['hydrationx-web']['environment']['NEXT_PUBLIC_NETWORK_ID'], '696969')
        self.assertEqual(explorers['services']['l1-blockscout']['environment']['CHAIN_ID'], '686868')
        text = json.dumps(result)
        for forbidden in ('414141', '424242', 'eez-localnet', 'l2-fixtures.env', '${'):
            self.assertNotIn(forbidden, text)
        fixtures = json.loads((REPO/'genesis.dev.json').read_text())['alloc']
        funded = {k.lower().removeprefix('0x') for k, v in fixtures.items() if int(v.get('balance', '0'), 0) > 0}
        self.assertFalse(funded & {k.lower().removeprefix('0x') for k in base['alloc']})

    def test_invalid_public_inputs_reject_without_exposing_unknown_fields(self):
        examples = []
        for key, val in [('schema', True), ('node_id', '../node'), ('images', {}), ('accounts', []), ('l2_prefunds', {})]:
            value = inputs(); value[key] = val; examples.append(value)
        value = inputs(); value['private_key'] = 'PRIVATE_SENTINEL'; examples.append(value)
        for image in ('node:latest', '', 'https://example/image@sha256:' + 'a'*64):
            value = inputs(); value['images']['node'] = image; examples.append(value)
        for chain in (414141, 10200):
            value = inputs(); value['receipt']['l1_chain_id'] = chain; examples.append(value)
        value = inputs(); value['accounts']['poster'] = value['accounts']['deployer']; examples.append(value)
        value = inputs(); value['accounts']['deployer'] = value['receipt']['treasury']; examples.append(value)
        fixture = next(k for k, v in json.loads((REPO/'genesis.dev.json').read_text())['alloc'].items() if int(v.get('balance','0'),0)>0)
        value = inputs(); value['accounts']['oracle_updater'] = '0x' + fixture.removeprefix('0x'); examples.append(value)
        for amount in ('0', '-1', str(2**256), 'not-a-number'):
            value = inputs(); address = next(iter(value['l2_prefunds'])); value['l2_prefunds'][address] = amount; examples.append(value)
        for value in examples:
            with self.subTest(value_type=type(value).__name__), self.assertRaises(DeploymentError) as error:
                prepare(value)
            self.assertNotIn('PRIVATE_SENTINEL', str(error.exception))

    def test_cli_is_offline_deterministic_and_ignores_ambient_image_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'inputs.json'; path.write_text(json.dumps(inputs()))
            command = [sys.executable, str(REPO/'scripts/lark-swarmpit.py'), 'prepare-rollup', '--inputs', str(path)]
            result = subprocess.run(command, capture_output=True, text=True, env={**os.environ,
                'HOME': directory, 'EEZ_LARK_NODE_IMAGE': 'UNTRUSTED_OVERRIDE',
                'HTTPS_PROXY': 'http://127.0.0.1:1'}, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('UNTRUSTED_OVERRIDE', result.stdout)
            self.assertEqual(json.loads(result.stdout), prepare(inputs()))
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()), ['inputs.json'])
            path.write_text('{"schema":1,"schema":2,"private_key":"PRIVATE_SENTINEL"}')
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')
            self.assertNotIn('PRIVATE_SENTINEL', result.stderr)
            path.write_text(' ' * 65537)
            with self.assertRaises(DeploymentError):read_inputs(path)


class DeploymentJobTest(unittest.TestCase):
    def execute(self, case):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            value = inputs(); bundle = prepare(value)
            for label, filename in [('rollup-profile', 'rollup.json'), ('rollup-genesis', 'genesis.base.json')]:
                matches = [entry for name, entry in bundle['configs'].items() if name.startswith('eez-lark-hydrationx-' + label + '-')]
                self.assertEqual(len(matches), 1)
                (root/filename).write_bytes(base64.b64decode(matches[0]['data']))
            (root/'public/metadata').mkdir(parents=True)
            (root/'public/prepared.json').write_text(json.dumps(value['receipt']))
            (root/'public/metadata/genesis.json').write_text('{"config":{"chainId":686868}}')
            (root/'out').mkdir(); (root/'repo/scripts').mkdir(parents=True)
            (root/'rpc.sh').write_text('check_l1() { return ' + ('2' if case == 'wrong-l1' else '0') + '; }\n')
            keys = ['EEZ_DEPLOY_KEY', 'EEZ_L1_POSTER_KEY', 'EEZ_PROOF_SIGNER_KEY']
            credentials = '\n'.join(key + '=0x' + str(i) * 64 for i, key in enumerate(keys, 1)) + '\n'
            if case == 'bad-credentials':credentials += 'echo PRIVATE_SENTINEL\n'
            if case == 'duplicate-credentials':credentials += credentials.splitlines()[0] + '\n'
            (root/'deployer.env').write_text(credentials)
            if case == 'wrong-receipt':
                receipt = deepcopy(value['receipt']); receipt['genesis_hash'] = '0x' + '00'*32
                (root/'public/prepared.json').write_text(json.dumps(receipt))
            if case == 'mutated-base':(root/'genesis.base.json').write_bytes((root/'genesis.base.json').read_bytes() + b' ')
            if case == 'partial':(root/'out/existing').touch()
            (root/'cast').write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
with Path(os.environ['CALLS']).open('a') as stream:stream.write('wallet\\n')
accounts=json.loads(os.environ['ACCOUNTS'])
key=sys.argv[-1][2]
print('0x'+'00'*20 if os.environ['CASE']=='wrong-key' else accounts[{'1':'deployer','2':'poster','3':'attester'}[key]])
''')
            (root/'cast').chmod(0o755)
            (root/'repo/scripts/deploy.sh').write_text('''echo deploy >> "$CALLS"
[[ "$CASE" != deploy-failure ]] || exit 73
cp "$EEZ_GENESIS_BASE" "$EEZ_GENESIS_OUT"
printf '{}\\n' > "${EEZ_GENESIS_OUT%.json}.profile.json"
printf 'EEZ_ROLLUP_ID=1\\n' > "$EEZ_DEPLOYMENTS_FILE"
''')
            script = (ROOT/'scripts/deploy-rollup.sh').read_text()
            for old, new in [('/rpc.sh',root/'rpc.sh'),('/rollup.json',root/'rollup.json'),
                             ('/genesis.base.json',root/'genesis.base.json'),
                             ('/run/secrets/deployer-env',root/'deployer.env')]:
                script = script.replace(old, str(new))
            import re
            script = re.sub(r'(?<![a-zA-Z0-9_/])/(public|out|repo)\b', lambda match: str(root/match[1]), script)
            env = {**os.environ, 'PATH':str(root)+':'+os.environ['PATH'], 'CALLS':str(root/'calls'),
                   'ACCOUNTS':json.dumps(value['accounts']), 'CASE':case}
            result = subprocess.run(['bash','-c',script], env=env, text=True, capture_output=True, timeout=10)
            complete = (root/'out/deployment-complete').exists()
            claimed = (root/'out/deployment-started').exists()
            calls = (root/'calls').read_text().splitlines() if (root/'calls').exists() else []
            if case in ('success','deploy-failure'):
                repeated = subprocess.run(['bash','-c',script], env=env, text=True, capture_output=True, timeout=10)
                self.assertNotEqual(repeated.returncode,0)
                self.assertIn('Refusing a second broadcast',repeated.stderr)
                self.assertEqual((root/'calls').read_text().splitlines().count('deploy'),1)
            return result, complete, claimed, calls

    def test_success_and_partial_broadcast_failure_keep_one_deployment_owner(self):
        result, complete, claimed, calls = self.execute('success')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('LARK_ROLLUP_DEPLOYED',result.stdout)
        self.assertTrue(complete and claimed)
        self.assertEqual(calls.count('deploy'),1)
        result, complete, claimed, calls = self.execute('deploy-failure')
        self.assertEqual(result.returncode,73,result.stderr)
        self.assertTrue(claimed)
        self.assertFalse(complete)
        self.assertEqual(calls.count('deploy'),1)

    def test_wrong_identity_credentials_and_partial_state_cannot_broadcast(self):
        for case in ('wrong-l1','wrong-receipt','mutated-base','wrong-key','bad-credentials','duplicate-credentials','partial'):
            with self.subTest(case=case):
                result, complete, claimed, calls = self.execute(case)
                self.assertNotEqual(result.returncode,0)
                self.assertFalse(complete or claimed)
                self.assertNotIn('deploy',calls)
                self.assertNotIn('PRIVATE_SENTINEL',result.stdout+result.stderr)
