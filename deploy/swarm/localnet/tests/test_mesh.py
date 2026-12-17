"""Peer repair changes only owned consensus arguments and is repeatable."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import unittest
from unittest.mock import patch

LOCAL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LOCAL))
spec = importlib.util.spec_from_file_location('local_mesh', LOCAL/'mesh.py')
mesh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mesh)


class MeshTest(unittest.TestCase):
    def exercise(self, duplicate=False):
        peers = {'beacon':'canonical', 'builder-beacon':'builder', 'hydrationx-beacon':'rollup'}
        if duplicate: peers['hydrationx-beacon'] = peers['beacon']
        services = {role: {'Spec': {'TaskTemplate': {'ContainerSpec': {'Args':
            ['lighthouse', 'bn', '--execution-endpoint=http://'+role+':8551', '--libp2p-addresses=stale']}}}}
            for role in ('beacon', 'builder-beacon')}
        calls = []
        configs = set()
        class Owner:
            roles = {role:'eez-localnet-l1_'+role for role in services}
            def __init__(self, timeout): pass
            def preflight(self): pass
            def inspect(self, roles): return {role:deepcopy(services[role]) for role in roles}
            def wait(self, roles, replicas): calls.append(('wait', roles, replicas))
        def docker(*args, **kwargs):
            if args[:2] == ('config', 'ls'):return '\n'.join(configs)
            if args[:2] == ('config', 'create'):
                configs.add(args[-2]); return ''
            if args[:2] == ('stack', 'deploy'):
                spec = json.loads(kwargs['input'])
                self.assertEqual(spec['services']['beacon-peers']['deploy']['resources']['limits']['memory'], '128M')
                self.assertNotIn('secrets', spec)
                return ''
            if args[:2] == ('service', 'logs'):
                return 'LARK_ROLLUP_PEERS ' + json.dumps({'schema':1,'nodes':{
                    role:{'identity':{'peer_id':peer}} for role, peer in peers.items()}})
            self.assertEqual(args[:2], ('service', 'update'))
            role = args[-1].removeprefix('eez-localnet-l1_')
            command = shlex.split(args[args.index('--args')+1])
            services[role]['Spec']['TaskTemplate']['ContainerSpec']['Args'] = command
            calls.append(('update', role, command))
        with patch.object(mesh, 'DockerRuntime', Owner), patch.object(mesh, 'docker', side_effect=docker), \
             patch.object(mesh.probes, 'start', side_effect=lambda _:print('Check task exit: docker service ps owned-job --no-trunc')):
            if duplicate:
                with self.assertRaises(ValueError): mesh.install(30, lambda *_:None)
            else:
                mesh.install(30, lambda *_:None)
                mesh.install(30, lambda *_:None)
        return calls

    def test_missing_reverse_edges_are_added_once_and_existing_arguments_preserved(self):
        calls = self.exercise()
        updates = [call for call in calls if call[0] == 'update']
        self.assertEqual(len(updates), 2)
        for _, role, args in updates:
            self.assertIn('--execution-endpoint=http://'+role+':8551', args)
            self.assertNotIn('--libp2p-addresses=stale', args)
            self.assertEqual(sum(arg.startswith('--libp2p-addresses=') for arg in args), 1)
            self.assertTrue(any('/dns4/hydrationx-beacon/tcp/9000/p2p/rollup' in arg for arg in args))

    def test_duplicate_peer_identity_cannot_update_a_service(self):
        self.assertEqual(self.exercise(duplicate=True), [])
