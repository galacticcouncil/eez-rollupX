"""Builder cutover preserves executable arguments and never regenerates a network."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

LOCAL = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LOCAL))
spec = importlib.util.spec_from_file_location('local_builder',LOCAL/'builder.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
import runtime

PEERS = dict(schema=1,execution_peer='enode://'+'11'*64+'@10.0.0.2:30303',
             beacon_peer='/dns4/l1-beacon/tcp/9000/p2p/16Uiu2fixture',beacon_enr='enr:'+'a'*100)


class BuilderTest(unittest.TestCase):
    def exercise(self, case='good'):
        self.calls=[]
        def docker(*args,**kwargs):
            self.calls.append((args,kwargs))
            if args[:2]==('service','inspect'):
                return json.dumps([{'ID':name+'-id','Spec':{'Name':name,'Labels':{
                    'com.docker.stack.namespace':'other' if case=='foreign' else name.split('_',1)[0]},
                    'Mode':{'Replicated':{'Replicas':1}},'TaskTemplate':{'ContainerSpec':{'Image':
                    'changed' if case=='changing' and any(a[:2]==('service','logs') for a,_ in self.calls) else 'original'}}}} for name in args[2:]])
            if args[:2]==('service','ls'):
                return 'eez-localnet-builder_builder' if case=='partial' else ''
            if args[:2]==('config','create'):return args[2]
            if args[:2]==('service','create'):
                if case=='uncertain':raise RuntimeError('uncertain submission')
                return 'job-id'
            if args[:2]==('service','ps'):return 'job-task'
            if args[:3]==('inspect','--type','task'):
                task={'Status':{'State':'failed' if case=='failed' else 'complete','ContainerStatus':{'ExitCode':0}}}
                if case=='stalled':task['Status']['State']='running'
                return json.dumps([task,task] if case=='multiple' else [task])
            if args[:2]==('service','logs'):
                peers={**PEERS,'execution_peer':'enode://bad'} if case=='bad-peer' else PEERS
                if case=='bad-enr':peers={**peers,'beacon_enr':'invalid'}
                if case=='missing-enr':peers={k:v for k,v in peers.items() if k!='beacon_enr'}
                return 'EEZ_BUILDER_BINDINGS '+json.dumps(peers)
            if args[:2]==('stack','deploy'):return ''
            raise AssertionError(args)
        with patch.object(builder,'docker',side_effect=docker),patch.object(runtime,'docker',side_effect=docker), \
                patch.object(builder.time,'monotonic',side_effect=iter(range(1000))):
            builder.start(env={'EEZ_BUILDER_EXECUTION_PEER':'conflicting ambient input','EEZ_BUILDER_BEACON_BOOTSTRAP':'conflicting ambient input'},timeout=1)

    def test_image_arguments_preserve_execution_with_discovery_and_container_logs(self):
        self.exercise()
        deploy=[call for call in self.calls if call[0][:2]==('stack','deploy')]
        self.assertEqual(len(deploy),1)
        args,kwargs=deploy[0]
        self.assertEqual(args[-1],'eez-localnet-builder')
        self.assertEqual(kwargs['env']['EEZ_BUILDER_EXECUTION_PEER'],PEERS['execution_peer'])
        self.assertEqual(kwargs['env']['EEZ_BUILDER_BEACON_BOOTSTRAP'],PEERS['beacon_enr'])
        services=json.loads(kwargs['input'])['services']
        oracle=json.loads((Path(__file__).resolve().parent/'fixtures/builder-argv.json').read_text())
        for role,service in services.items():
            command=[re.sub(r'\$\{([^:}]+):\?[^}]+\}',lambda m:kwargs['env'][m[1]],arg)
                     for arg in service['command']]
            expected=[arg.replace('/dns4/beacon/', '/dns4/l1-beacon/').replace('http://beacon:', 'http://l1-beacon:') for arg in oracle[role]]
            expected.append('--logfile-max-number=0' if role=='builder-beacon' else '--log.file.max-files=0')
            if role=='builder-beacon':
                expected=['--boot-nodes='+PEERS['beacon_enr'] if arg.startswith('--boot-nodes=') else arg for arg in expected]
                position=expected.index('--enable-private-discovery')+1
                expected[position:position]=['--discovery-port=9000','--enr-udp-port=9000','--disable-enr-auto-update']
                self.assertEqual(service['configs'],[{'source':'discovery_start_v1','target':'/lighthouse-start.sh'}])
            else:self.assertNotIn('configs',service)
            self.assertEqual(command,expected)
        self.assertEqual(services['builder']['entrypoint'],['/app/rbuilder'])
        self.assertEqual(services['builder']['image'],'ethpandaops/reth-rbuilder@sha256:916ba84da2690e3e368f57da5b0c73bfd919b452de8b95f64895846e0f3a8308')
        self.assertEqual(services['builder-beacon']['entrypoint'],['bash','/lighthouse-start.sh'])
        self.assertTrue(all(call[0][0] not in ('secret','volume') for call in self.calls))

    def test_ownership_failures_never_create_a_job_or_deploy(self):
        for case in ('foreign','partial'):
            with self.subTest(case=case),self.assertRaises(ValueError):self.exercise(case)
            self.assertFalse(any(args[:2] in (('service','create'),('stack','deploy')) for args,_ in self.calls))

    def test_uncertain_failed_or_invalid_metadata_never_deploys(self):
        for case in ('uncertain','failed','multiple','bad-peer','bad-enr','missing-enr','changing','stalled'):
            with self.subTest(case=case),self.assertRaises((ValueError,RuntimeError)):self.exercise(case)
            self.assertFalse(any(args[:2]==('stack','deploy') for args,_ in self.calls))
            self.assertEqual(sum(args[:2]==('service','create') for args,_ in self.calls),1)
