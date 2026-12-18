"""Fresh profiles and explicit repairs use the same discovery contract."""
from copy import deepcopy
from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from beacon_config import configure
from stack_config import load

SWARM=Path(__file__).resolve().parents[2]


class BeaconConfigTest(unittest.TestCase):
    def test_clients_use_rotated_container_logs_in_both_profiles(self):
        for network in ('localnet', 'lark'):
            for component, roles in (('l1', ('execution', 'beacon', 'validator')),
                                     ('builder', ('builder', 'builder-beacon')),
                                     ('l2', ('beacon',))):
                services = load(SWARM/network/'network.yml', component)['services']
                for role in roles:
                    with self.subTest(network=network, role=role):
                        service = services[role]
                        self.assertEqual(service['logging'], {
                            'driver': 'json-file', 'options': {'max-size': '20m', 'max-file': '3'}})
                        if component == 'l2':
                            continue  # The launcher's final arguments are tested in test_rollup_beacon.
                        flag = ('--log.file.max-files' if role in ('execution', 'builder')
                                else '--logfile-max-number')
                        self.assertEqual([arg for arg in service['command'] if arg.startswith(flag)],
                                         [flag+'=0'])

    def test_rollup_and_canonical_beacons_have_distinct_overlay_names(self):
        for network in ('localnet', 'lark'):
            profile = SWARM/network/'network.yml'
            l1, l2, signers = (load(profile, component) for component in ('l1', 'l2', 'signers'))
            for spec, alias in ((l1, 'l1-beacon'), (l2, 'hydrationx-beacon')):
                self.assertEqual(spec['services']['beacon']['networks']['l1']['aliases'], [alias])
            self.assertEqual(set(l2['services']), {'composer', 'beacon'})
            self.assertEqual(set(signers['services']), {'signer-1'})
            self.assertEqual(signers['networks'], l2['networks'])
            self.assertEqual(l2['networks']['l1']['name'], f'eez-{network}-l1_l1')
            env = l2['services']['composer']['environment']
            self.assertEqual(env['EEZ_L1_BEACON_URL'], 'http://l1-beacon:5052')
            self.assertEqual(env['EEZ_PROVER_URL'], 'https://signer-1:50061')

    def test_fresh_profiles_mount_shared_launchers_and_enable_udp_discovery(self):
        for network in ('localnet','lark'):
            for component,role in (('l1','beacon'),('builder','builder-beacon')):
                with self.subTest(network=network,role=role):
                    spec=load(SWARM/network/'network.yml',component)
                    service=spec['services'][role]
                    self.assertEqual(service['entrypoint'],['bash','/lighthouse-start.sh'])
                    mount=next(m for m in service['configs'] if m['target']=='/lighthouse-start.sh')
                    self.assertEqual(Path(spec['configs'][mount['source']]['file']),SWARM/'common/rollup/lighthouse-start.sh')
                    for flag in ('--discovery-port=9000','--enr-udp-port=9000','--disable-enr-auto-update'):
                        self.assertEqual(service['command'].count(flag),1)
                    self.assertNotIn('--disable-discovery',service['command'])
                    self.assertFalse(any(arg.startswith('--enr-address=') for arg in service['command']))
            spec=load(SWARM/network/'network.yml','l2')
            service=spec['services']['beacon']
            mount=next(m for m in service['configs'] if m['target']=='/l2-beacon-start.sh')
            self.assertEqual(Path(spec['configs'][mount['source']]['file']),SWARM/'common/rollup/beacon-start.sh')
            self.assertTrue(service['environment']['EEZ_BEACON_FEE_RECIPIENT'])

    def test_repair_is_idempotent_preserves_other_roles_and_binds_direct_peers(self):
        spec=load(SWARM/'localnet/network.yml','l1')
        untouched=deepcopy(spec['services']['execution'])
        spec['services']['beacon']['command']+=['--enr-address=old-vip','--disable-discovery','--libp2p-addresses=old']
        peers={'beacon':'canonical','builder-beacon':'builder','hydrationx-beacon':'rollup'}
        configure(spec,'beacon','content-addressed-launcher',peers)
        once=deepcopy(spec)
        configure(spec,'beacon','content-addressed-launcher',peers)
        self.assertEqual(spec,once)
        self.assertEqual(spec['services']['execution'],untouched)
        command=spec['services']['beacon']['command']
        self.assertIn('--libp2p-addresses=/dns4/builder-beacon/tcp/9000/p2p/builder,/dns4/hydrationx-beacon/tcp/9000/p2p/rollup',command)
        self.assertFalse(any(arg.startswith('--enr-address=') for arg in command))
