import importlib.util
from pathlib import Path
import tempfile
import unittest

repo = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location('sepolia', repo / 'scripts/sepolia-swarmpit.py')
sep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sep)
NODE = 'a' * 25


class Api:
    base = 'https://example.org/api'

    def __init__(self):
        self.items = {'nodes': [dict(id=NODE, state='ready', availability='active',
                                    os='linux', arch='x86_64')]}
        self.writes = []

    def get(self, kind):
        return self.items.get(kind, [])

    def request(self, method, kind, body):
        assert method == 'POST'
        item = dict(body, id=str(len(self.writes)))
        if kind == 'stacks':
            item['stackName'] = body['name']
        self.items.setdefault(kind, []).append(item)
        self.writes.append(kind)
        return item


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.api = Api()

    def bootstrap(self):
        sep.bootstrap(self.api, NODE, self.directory)

    def test_isolated_sync(self):
        stack = sep.render(NODE)
        self.assertEqual(set(stack['services']), {'execution', 'beacon'})
        for svc in stack['services'].values():
            self.assertNotIn('ports', svc)
            self.assertRegex(svc['image'], r'@sha256:[a-f0-9]{64}$')
            self.assertIn('node.id == ' + NODE, svc['deploy']['placement']['constraints'])
            self.assertEqual(svc['deploy']['update_config']['order'], 'stop-first')
            self.assertEqual(svc['secrets'], [{'source': 'jwt', 'target': 'engine-jwt'}])
        self.assertIn('--chain=sepolia', stack['services']['execution']['command'])
        self.assertIn('--network=sepolia', stack['services']['beacon']['command'])
        self.assertIn('--semi-supernode', stack['services']['beacon']['command'])
        for volume in stack['volumes'].values():
            self.assertTrue(volume['external'])
            self.assertTrue(volume['name'].startswith('eez-sepolia-11155111-'))

    def test_repeat_verifies_without_writes(self):
        self.bootstrap()
        self.bootstrap()
        self.assertEqual(self.api.writes, ['volumes', 'volumes', 'secrets', 'configs', 'stacks'])
        state = (self.directory / 'sync.json').read_text()
        self.assertNotIn((self.directory / 'engine-jwt').read_text(), state)
        self.assertNotIn(self.api.get('secrets')[0]['data'], state)
        self.api.items['volumes'][0]['id'] = 'another'
        with self.assertRaisesRegex(sep.PreflightError, 'identity'):
            self.bootstrap()

    def test_unknown_volume_stops_before_writes(self):
        self.api.items['volumes'] = [{'volumeName': 'eez-sepolia-11155111-execution'}]
        with self.assertRaisesRegex(sep.PreflightError, 'existing'):
            self.bootstrap()
        self.assertFalse(self.api.writes)

    def test_uncertain_write_is_not_replayed(self):
        def fail(*args):
            raise TimeoutError()
        self.api.request = fail
        with self.assertRaises(TimeoutError):
            self.bootstrap()
        with self.assertRaisesRegex(sep.PreflightError, 'inconclusive'):
            self.bootstrap()


probe_spec = importlib.util.spec_from_file_location('sepolia_probe', sep.ROOT / 'check.py')
probe = importlib.util.module_from_spec(probe_spec)
probe_spec.loader.exec_module(probe)


class CheckTest(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.beacon = dict(head_slot="10", sync_distance="0", is_syncing=False,
                           is_optimistic=False, el_offline=False)
        self.paths = {"config/spec": {"DEPOSIT_CHAIN_ID": "11155111"},
                      "node/peer_count": {"connected": "5"}, "node/syncing": self.beacon}
        self.methods = {"eth_chainId": hex(11155111), "net_peerCount": "0x1", "eth_syncing": False}
        self.blocks = {"latest": {"timestamp": hex(1000)},
                       "finalized": {"number": hex(12359707), "hash": "example"}}

        def reply(method, params=None):
            return self.blocks[params[0]] if params else self.methods[method]

        self.enterContext(patch.object(probe, 'get', self.paths.__getitem__))
        self.enterContext(patch.object(probe, 'rpc', reply))
        self.enterContext(patch.object(probe.time, 'time', return_value=1010))
        self.enterContext(patch('builtins.print'))

    def test_ready_requires_fresh_head_and_finality(self):
        self.assertEqual(probe.check(), 0)
        self.blocks['latest']['timestamp'] = '0x1'
        self.assertEqual(probe.check(), 21)
        self.blocks['latest']['timestamp'] = hex(1000)
        self.blocks['finalized']['number'] = '0x1'
        self.assertEqual(probe.check(), 22)

    def test_wrong_chain_and_disconnected_clients(self):
        self.paths["config/spec"]["DEPOSIT_CHAIN_ID"] = '1'
        self.assertEqual(probe.check(), 12)
        self.paths["config/spec"]["DEPOSIT_CHAIN_ID"] = '11155111'
        self.methods['net_peerCount'] = '0x0'
        self.assertEqual(probe.check(), 13)
        self.methods['eth_chainId'] = '0x1'
        self.assertEqual(probe.check(), 11)

    def test_progress_does_not_report_ready(self):
        self.beacon['is_optimistic'] = True
        self.assertEqual(probe.check(), 20)
        self.beacon['is_optimistic'] = False
        stages = []
        self.methods['eth_syncing'] = {'currentBlock': '0x0', 'stages': stages}
        self.assertEqual(probe.check(), 20)
        for name, code in [('Headers', 45), ('Bodies', 75), ('Execution', 105)]:
            stages.append({'name': name, 'block': hex(6_500_000)})
            self.assertEqual(probe.check(), code)
            stages[-1]['block'] = hex(12_359_707)
        self.assertEqual(probe.check(), 116)
        self.beacon['el_offline'] = True
        self.assertEqual(probe.check(), 15)
