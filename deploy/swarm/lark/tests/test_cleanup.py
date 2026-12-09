"""Cleanup preserves live identities, failed evidence and transaction ownership."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from cleanup import cleanup
from lifecycle import PREFIX, DeploymentError, Lifecycle, fingerprint


class Api:
    def __init__(self):
        self.runtime = PREFIX + '-l2'
        self.done = PREFIX + '-check-old'
        self.failed = PREFIX + '-check-failed'
        self.configs = [{'configName': PREFIX + '-' + name, 'id': str(i)*25}
                        for i, name in enumerate(('runtime','rollback','job','failed','unused','foreign-use'), 1)]
        def service(stack, identity, status, config):
            return {'id': identity*25, 'serviceName': stack+'_job', 'stack': stack, 'replicas': 1,
                    'configs': [deepcopy(self.configs[config])],
                    'deployment': {'restartPolicy': {'condition': status}}}
        self.services = [service(self.runtime,'r','any',0), service(self.done,'d','none',2),
                         service(self.failed,'f','none',3), service('other','o','none',5)]
        self.specs = {s['stack']: {'services': {'job': {'deploy': {'replicas': 1}}},
                                 'configs': {'script': {'external': True, 'name': s['configs'][0]['configName']}}}
                      for s in self.services}
        self.tasks = {'d'*25:[{'id':'t'*25, 'state':'complete'}], 'f'*25:[{'id':'u'*25,'state':'failed'}]}
        self.writes = []
        self.fail_delete = False

    def get(self, resource):
        if resource == 'services': return deepcopy(self.services)
        if resource == 'configs': return deepcopy(self.configs)
        kind, name, suffix = resource.split('/')
        if kind == 'services': return deepcopy(self.tasks[name])
        if suffix == 'services': return deepcopy([s for s in self.services if s['stack']==name])
        result = {'spec': {'compose': json.dumps(self.specs[name])}}
        if name == self.runtime:
            result['previousSpec'] = {'compose': json.dumps({'configs': {'old': {'name':self.configs[1]['configName']}}})}
        return result

    def delete(self, resource):
        self.writes.append(resource)
        kind, name, *suffix = resource.split('/')
        if kind == 'stacks' and not suffix:
            self.services = [s for s in self.services if s['stack']!=name]
        if kind == 'configs':
            self.configs = [c for c in self.configs if c['id']!=name]
        if self.fail_delete:
            self.fail_delete=False
            raise DeploymentError('response lost')


def operator(directory, api):
    runtime_service = api.services[0]
    data = {'node_id':'n'*25, 'rollup': {'phase':'ready'},
            'services': {s['serviceName']:s['id'] for s in api.services},
            'stacks': {name:{'status':'submitted','compose':deepcopy(spec)} for name,spec in api.specs.items() if name!='other'},
            'resources': {'configs': {c['configName']:c['id'] for c in api.configs}}}
    data['stacks'][api.runtime]['fingerprints'] = {runtime_service['serviceName']:fingerprint(runtime_service)}
    state = SimpleNamespace(data=data, directory=Path(directory), save=Mock())
    return SimpleNamespace(api=api, state=state, runtime_roles=lambda:{'l2-node':(api.runtime,'job')},
                           validate_node=Mock(), timeout=30)


class CleanupTest(unittest.TestCase):
    def test_preview_has_no_remote_or_state_mutations(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Api();op=operator(directory,api);before=deepcopy(op.state.data)
            result=cleanup(op)
            self.assertEqual(result['completed_jobs'],[api.done])
            self.assertEqual(result['unused_configs'],[PREFIX+'-job',PREFIX+'-unused'])
            self.assertEqual(op.state.data,before);op.state.save.assert_not_called()
            self.assertEqual(api.writes,[])

    def test_cleanup_keeps_runtime_failed_jobs_rollback_and_foreign_references(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Api();op=operator(directory,api);before=deepcopy(api.services[0])
            cleanup(op,apply=True)
            self.assertEqual(api.services[0],before)
            self.assertEqual({s['stack'] for s in api.services},{api.runtime,api.failed,'other'})
            self.assertEqual({c['configName'] for c in api.configs},
                             {PREFIX+'-'+name for name in ('runtime','rollback','failed','foreign-use')})
            self.assertEqual(op.state.data['stacks'][api.done]['cleanup']['status'],'removed')
            self.assertTrue(list(Path(directory).glob('state-before-cleanup-*.json')))
            writes=list(api.writes);cleanup(op,apply=True);self.assertEqual(writes,api.writes)
            lifecycle=Lifecycle(api,op.state,None)
            with self.assertRaisesRegex(DeploymentError,'archived'):lifecycle.submit(api.done,api.specs[api.done])
            with self.assertRaisesRegex(DeploymentError,'archived'):lifecycle.wait_job(api.done)

    def test_lost_stack_delete_response_reconciles_without_resubmission(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Api();op=operator(directory,api);api.fail_delete=True
            with self.assertRaisesRegex(DeploymentError,'response lost'):cleanup(op,apply=True)
            self.assertEqual(op.state.data['stacks'][api.done]['cleanup']['status'],'pending')
            cleanup(op,apply=True)
            self.assertEqual(api.writes.count('stacks/'+api.done),1)
            self.assertEqual(op.state.data['stacks'][api.done]['cleanup']['status'],'removed')

    def test_unknown_running_or_replaced_jobs_are_retained(self):
        for condition in ('running','replaced','unknown','restarting'):
            with self.subTest(condition=condition),tempfile.TemporaryDirectory() as directory:
                api=Api();op=operator(directory,api)
                if condition=='running':api.tasks['d'*25][0]['state']='running'
                elif condition=='replaced':api.services[1]['id']='x'*25
                elif condition=='unknown':del op.state.data['services'][api.services[1]['serviceName']]
                else:api.services[1]['deployment']['restartPolicy']['condition']='on-failure'
                self.assertEqual(cleanup(op)['completed_jobs'],[])

    def test_runtime_drift_blocks_all_deletes(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Api();op=operator(directory,api);api.services[0]['replicas']=0
            with self.assertRaisesRegex(DeploymentError,'replicas'):cleanup(op,apply=True)
            self.assertEqual(api.writes,[])

    def test_lost_config_delete_response_clears_stale_resource_identity_on_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            api=Api();op=operator(directory,api);delete=api.delete
            lost=PREFIX+'-job';identity=op.state.data['resources']['configs'][lost]
            def lose(resource):
                delete(resource)
                if resource=='configs/'+identity:
                    raise DeploymentError('config response lost')
            api.delete=lose
            with self.assertRaisesRegex(DeploymentError,'config response lost'):cleanup(op,apply=True)
            self.assertIn(lost,op.state.data['resources']['configs'])
            api.delete=delete;cleanup(op,apply=True)
            self.assertNotIn(lost,op.state.data['resources']['configs'])
            self.assertEqual(api.writes.count('configs/'+identity),1)
