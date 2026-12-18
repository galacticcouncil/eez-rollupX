"""Full rollup activation against a scoped API, with deterministic private test wallets."""
from contextlib import redirect_stdout
from copy import deepcopy
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import shutil
import subprocess
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from unittest.mock import patch

import lifecycle as life
import rollup_lifecycle as roll
import lark_governance as governance
import test_pbs as pbs_tests
from test_pbs import PbsApi, RELAY, BUILDER
from test_lifecycle import runtime, RECEIPT
from test_rollup import inputs


class RollupApi(PbsApi):
    def __init__(self,state):
        super().__init__(state)
        self.items['configs']=[]
        self.fail_deployment=False
        self.fail_secret=False

    def post(self,path,body):
        if self.fail_secret and path=='secrets' and body.get('secretName','').endswith('deployer-env'):
            raise life.DeploymentError('lost resource response')
        return super().post(path,body)

    def get(self,path):
        if path.startswith('services/') and path.endswith('/tasks'):
            service=next(s for s in self.items['services'] if s['id']==path.split('/')[1])
            if service['stack']==life.L2+'-deploy':
                return [{'state':'failed' if self.fail_deployment else 'complete'}]
        if path.startswith('services/') and '/logs' in path:
            service=next(s for s in self.items['services'] if s['id']==path.split('/')[1])
            stack=service['stack']
            if stack==life.L2+'-deploy':
                # Swarmpit may retain transport padding on Docker log lines.
                return [{'line':' LARK_ROLLUP_DEPLOYED l1=686868 l2=696969\r'}]
            prefix=life.L2+'-'
            if stack.startswith(prefix):
                step=stack[len(prefix):]
                if step.startswith('peers-'):
                    evidence={'schema':1,'canonical_l1':{'number':'0x200'},'embedded_l1':{'number':'0x200'},
                        'nodes':{name:{'identity':{'peer_id':peer},'sync':{'sync_distance':'0','el_offline':False},
                            'peers':[{'connection_status':{'status':'connected'}}]}
                            for name,peer in [('beacon','16Uiu2'),('builder-beacon','16Uiu3'),('hydrationx-beacon','16Uiu4')]}}
                    return [{'line':'LARK_ROLLUP_PEERS '+json.dumps(evidence)}]
                if step.endswith('-snapshot'):
                    target='l2' if step.startswith(('counter','test-l2-')) else 'l1'
                    funded=len(self.state.data['rollup'].get('receipts',{}))
                    result={'schema':1,'target':target,
                        'sender':RECEIPT['treasury'] if target=='l1' else self.state.data['rollup']['accounts']['poster'],
                        'nonce':hex(3+funded) if target=='l1' else '0x0',
                        'balance':hex(10**25),'base_fee':'0x7','counter':'0x0'}
                    return [{'line':'LARK_ROLLUP_SNAPSHOT '+json.dumps(result)}]
                if step in ('fund-deployer','fund-poster','counter') or step.startswith(('test-l1-','test-l2-')):
                    tx=self.state.data['rollup']['transactions'][step]
                    return [{'line':'LARK_ROLLUP_TRANSFER '+json.dumps({'schema':1,'target':tx['target'],
                        'hash':tx['hash'],'block_hash':'0x'+'ab'*32,'block_number':'0x100'})}]
                return [{'line':'LARK_ROLLUP_SETTLED'}]
        return super().get(path)


class RollupLifecycleTest(unittest.TestCase):
    def setUp(self):
        # Quorum's guarded phases are exercised separately from initial bootstrap.
        quorum = patch.object(roll.RollupLifecycle, 'enable_quorum')
        self.quorum = quorum.start()
        self.addCleanup(quorum.stop)
        peers = patch.object(roll.RollupLifecycle, 'ensure_beacon_peers')
        peers.start()
        self.addCleanup(peers.stop)
    def base(self,state,api):
        helper=pbs_tests.PbsTest()
        helper.base(state,api)
        helper.bootstrap(state,api)
        self.sequence=100
        self.cast_calls=[]
        tool=state.directory/'cast'
        operator=roll.RollupLifecycle(api,state,runtime,30)
        return operator,tool

    def cast(self,tool,*args):
        self.cast_calls.append(args)
        if args[:2]==('wallet','new-mnemonic'):
            self.sequence+=1
            return json.dumps({'mnemonic':' '.join(['seed'+chr(97+self.sequence-101)]*24)})
        if args[0]=='wallet' and args[1] in ('address','private-key'):
            filename=Path(args[args.index('--mnemonic')+1])
            if filename.name=='validator-mnemonic':return RECEIPT['treasury']
            number=101+ord(filename.read_text().split()[0][-1])-ord('a')
            return '0x'+format(number,'064x') if args[1]=='private-key' else '0x'+format(4096+number,'040x')
        if args[0]=='mktx':return '0x'+'ab'*100+format(len(self.cast_calls),'04x')
        if args[0]=='keccak':return '0x'+hashlib.sha256(args[1].encode()).hexdigest()
        raise AssertionError('unexpected cast command')

    def activate(self,operator,tool):
        with patch.object(roll,'CAST_SHA256',hashlib.sha256(tool.read_bytes()).hexdigest()), \
             patch.object(roll,'verify_images',return_value={'verified':'test'}), \
             patch.object(operator,'cast',side_effect=self.cast),redirect_stdout(io.StringIO()):
            return operator.bootstrap_rollup(inputs()['images'],{'manifest':'test'},tool)

    def test_node_upgrade_changes_only_composer_and_reuses_its_confirmed_transition(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            original=deepcopy(api.items['services'])
            previous=operator.rollup['images']['node']
            image='ghcr.io/example/node@sha256:'+'f'*64
            manifest={'root_commit':'b'*40}
            with patch.object(roll,'verify_node',return_value={'node':'verified'}):
                result=operator.upgrade_node(image,manifest)
                self.assertEqual(result['image'],image)
                changed={item['serviceName'] for before,item in zip(original,api.items['services']) if before!=item}
                self.assertEqual(changed,{life.L2+'_composer'})
                writes=len(api.writes)
                operator.upgrade_node(image,manifest)
                self.assertEqual(len(api.writes),writes)
                # Reuse of a past confirmed target must not suppress a new switch.
                for target in (previous, image, previous, image):
                    operator.upgrade_node(target, manifest)
                    self.assertEqual(len(api.writes),writes + 1)
                    writes = len(api.writes)
                    composer = next(item for item in api.items['services'] if item['serviceName']==life.L2+'_composer')
                    self.assertEqual(composer['repository']['imageDigest'],target.split('@')[1])
                    self.assertEqual(operator.rollup['images']['node'],target)
            with patch.object(roll,'verify_node',side_effect=life.DeploymentError('bad identity')):
                with self.assertRaisesRegex(life.DeploymentError,'bad identity'):operator.upgrade_node(image,manifest)
            self.assertEqual(len(api.writes),writes)

    def test_lost_node_upgrade_reply_recovers_without_second_write(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api = RollupApi(state)
            operator,tool = self.base(state,api)
            self.activate(operator,tool)
            image = 'ghcr.io/example/node@sha256:' + 'f'*64
            manifest = {'root_commit':'b'*40}
            post = api.post
            def lose_reply(path, body):
                post(path, body)
                raise life.DeploymentError('lost node response')
            with patch.object(roll, 'verify_node', return_value={'node':'verified'}):
                with patch.object(api, 'post', side_effect=lose_reply):
                    with self.assertRaisesRegex(life.DeploymentError, 'lost node response'):
                        operator.upgrade_node(image,manifest)
                self.assertNotEqual(operator.rollup['images']['node'],image)
                writes = len(api.writes)
                operator.upgrade_node(image,manifest)
                self.assertEqual(len(api.writes),writes)
                self.assertEqual(operator.rollup['images']['node'],image)

    def test_bootstrap_and_restart_reuse_keys_bytes_definitions_and_unrelated_services(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            before=deepcopy(api.items['services'])
            start=len(api.writes)
            (state.directory/'rollup-images.json').write_text('{}')
            result=self.activate(operator,tool)
            self.assertEqual(result['rollup']['phase'],'ready')
            self.assertEqual(state.data['schema'],3)
            self.assertEqual(len(result['services']),23)
            # Quorum activation is mocked. Only the primary can run before bindings are published.
            signers = {s['serviceName']: s['replicas'] for s in api.items['services'] if s['stack']==life.SIGNERS}
            self.assertEqual(signers, {life.SIGNERS+f'_signer-{i}': int(i == 1) for i in (1, 2, 3)})
            changed={life.L1+'_beacon',BUILDER+'_builder-beacon'}
            for old in before:
                if old['serviceName'] not in changed:
                    self.assertEqual(next(item for item in api.items['services'] if item['serviceName']==old['serviceName']),old)
            self.assertEqual(state.data['rollup']['l1_sync_repair']['phase'],'ready')
            self.assertEqual(sum(args[:2]==('wallet','new-mnemonic') for args in self.cast_calls),9)
            self.assertEqual(sum(args[0]=='mktx' for args in self.cast_calls),3)
            self.assertTrue(all('--private-key' not in args for args in self.cast_calls))
            self.assertTrue((state.directory/'state-before-rollup.json').exists())
            for file in state.directory.iterdir():
                if file.name != 'rollup-images.json' and file.name.startswith(('rollup-','deployer-env','node-env','signer-env','explorer-','tls-')):
                    self.assertEqual(file.stat().st_mode & 0o777,0o600)
            for name in roll.prover_tls.NAMES:
                self.assertIn(life.L2+'-'+name, state.data['resources']['secrets'])
                self.assertNotIn((state.directory/name).read_text(), json.dumps(state.data))
            private_keys=[json.loads((state.directory/('rollup-'+role.replace('_','-')+'.json')).read_text())['private_key']
                          for role in roll.ACCOUNTS]
            for path,body in api.writes[start:]:
                if path=='configs':
                    content=base64.b64decode(body['data']).decode()
                    for key in private_keys:self.assertNotIn(key,content)
                if path.startswith('stacks/'):
                    self.assertNotEqual(path,'stacks/'+RELAY)
            keys={path.name:path.read_bytes() for path in state.directory.glob('rollup-*.json')}
            transactions=deepcopy(state.data['rollup']['transactions'])
            writes=len(api.writes);calls=len(self.cast_calls)
            self.activate(operator,tool)
            self.assertEqual(len(api.writes),writes)
            self.assertEqual(len(self.cast_calls),calls)
            down=operator.all_scale(0)
            self.assertEqual(down['rollup']['phase'],'stopped')
            self.assertTrue(all(service['replicas']==0 for service in api.items['services'] if service['stack'] in (life.L1,RELAY,BUILDER,roll.L2,life.SIGNERS,roll.EXPLORERS)))
            operator.all_scale(1)
            self.assertEqual(state.data['rollup']['phase'],'started')
            self.assertEqual(transactions,state.data['rollup']['transactions'])
            self.assertEqual(keys,{path.name:path.read_bytes() for path in state.directory.glob('rollup-*.json')})
            self.assertEqual(api.items['services'][0],before[0])
            self.assertEqual(state.data['pbs']['start_count'],1)

    def test_old_state_backup_and_live_runtime_edits_cannot_authorize_partial_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            installed=deepcopy(state.data)
            state.data=json.loads((state.directory/'state-before-rollup.json').read_text())
            before=len(api.writes)
            with self.assertRaisesRegex(life.DeploymentError,'stack differs from saved state'):operator.all_scale(0)
            self.assertEqual(len(api.writes),before)
            # Even reconciling the known PBS settings cannot authorize adoption
            # of the rollup resources missing from that older state file.
            for stack in (life.L1,BUILDER):
                state.data['stacks'][stack]=deepcopy(installed['stacks'][stack])
            state.data['fingerprints']=deepcopy(installed['fingerprints'])
            with self.assertRaisesRegex(life.DeploymentError,'unknown EEZ resource'):operator.all_scale(0)
            self.assertEqual(len(api.writes),before)
            state.data=installed
            service=next(item for item in api.items['services'] if item['serviceName']==roll.L2+'_composer')
            service['command']=['operator-edit']
            with self.assertRaisesRegex(life.DeploymentError,'runtime settings changed'):operator.all_scale(0)
            self.assertEqual(len(api.writes),before)

    @unittest.skipUnless(shutil.which('docker'), 'Docker CLI required for static Swarm rendering')
    def test_readiness_jobs_pass_real_swarm_compose_interpolation(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            for step in ('l2-check-1','explorers-check-1'):
                name=state.data['rollup']['jobs'][step]
                spec=state.data['stacks'][name]['compose']
                result=subprocess.run(['docker','stack','config','--compose-file','-'],
                    input=json.dumps(spec),text=True,capture_output=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(spec['services']['job']['entrypoint'][:2],['timeout','1800'])

    def test_quorum_starts_extra_signers_before_composer_and_preserves_them_on_restart(self):
        with tempfile.TemporaryDirectory() as directory, life.State(Path(directory), 'target') as state:
            api = RollupApi(state)
            operator, tool = self.base(state, api)
            self.activate(operator, tool)
            state.data['rollup']['quorum']['plan'] = {'members': [
                {'attester': f'0x{i:040x}', 'proof_system': f'0x{i+3:040x}', 'vkey': f'0x{i:064x}'}
                for i in (1, 2, 3)]}
            def ready(*args, **kwargs):
                self.assertEqual([s['replicas'] for s in api.items['services'] if s['stack']==life.SIGNERS], [1, 1, 1])
                self.assertNotIn('EEZ_PROVERS', api.stackfiles[life.L2]['services']['composer']['environment'])
            with patch.object(operator, 'job_rollup', side_effect=ready) as check:
                operator.start_quorum_signers()
                check.assert_called_once()
            env = api.stackfiles[life.L2]['services']['composer']['environment']
            self.assertEqual([url.split('=')[0] for url in env['EEZ_PROVERS'].split(',')],
                             [f'https://signer-{i}:50061' for i in (1, 2, 3)])
            for replicas in (0, 1):
                operator.all_scale(replicas)
                self.assertEqual([s['replicas'] for s in api.items['services'] if s['stack']==life.SIGNERS], [replicas]*3)

    def test_failed_deployment_remains_owned_and_does_not_resign_or_start_readers(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api);api.fail_deployment=True
            with self.assertRaisesRegex(life.DeploymentError,'one-shot job failed'):self.activate(operator,tool)
            self.assertNotIn(roll.L2,state.data['stacks'])
            calls=len(self.cast_calls);writes=len(api.writes)
            with self.assertRaisesRegex(life.DeploymentError,'one-shot job failed'):self.activate(operator,tool)
            self.assertEqual(len(api.writes),writes)
            self.assertEqual(sum(args[0]=='mktx' for args in self.cast_calls),2)
            self.assertEqual(sum(args[:2]==('wallet','new-mnemonic') for args in self.cast_calls),7)
            self.assertGreater(len(self.cast_calls),calls)  # Existing wallet addresses are revalidated, never regenerated.
            with self.assertRaisesRegex(life.DeploymentError,'resume rollup bootstrap'):operator.all_scale(0)

    def test_access_installs_only_owned_gateway_and_joins_full_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            api.items['networks'].append({'networkName':'gateway','id':'g'*25})
            before=deepcopy(api.items['services']);writes=len(api.writes)
            with patch.object(roll,'verify_access',return_value={'https':True}):
                result=operator.expose()
            self.assertEqual(state.data['schema'],4)
            self.assertEqual(len(result['services']),24)
            changed={life.L1+'_beacon',BUILDER+'_builder-beacon'}
            for old in before:
                if old['serviceName'] not in changed:
                    self.assertEqual(next(item for item in api.items['services'] if item['serviceName']==old['serviceName']),old)
            self.assertEqual(state.data['rollup']['l1_sync_repair']['phase'],'ready')
            stack=state.data['stacks'][roll.ACCESS]['compose']
            self.assertNotIn('ports',stack['services']['gateway'])
            self.assertNotIn('secrets',stack)
            self.assertEqual(set(stack['networks']),{'gateway','l1','explorers'})
            env=stack['services']['gateway']['environment']
            self.assertEqual(env['L1_RPC_UPSTREAM'],'eez-lark-hydrationx_composer:18999')
            self.assertEqual(env['L2_RPC_UPSTREAM'],'eez-lark-hydrationx_composer:18998')
            self.assertTrue(all(path=='configs' or body.get('name')==roll.ACCESS for path,body in api.writes[writes:]))
            count = len(api.writes)
            with patch.object(roll, 'verify_access', return_value={'https':True}) as verify:
                operator.expose()
                verify.assert_called_once_with(state.data['access']['hosts'])
            self.assertEqual(len(api.writes),count)
            operator.all_scale(0)
            self.assertEqual(state.data['access']['phase'],'stopped')
            self.assertEqual(state.data['stacks'][roll.ACCESS]['compose']['services']['gateway']['deploy']['replicas'],0)
            operator.all_scale(1)
            self.assertEqual(state.data['access']['phase'],'started')
            operator.rollup['quorum'].update(phase='active', plan={'members':[], 'context':{}})
            with patch.object(governance, 'bind') as bind, patch.object(governance, 'Deployment') as deploy:
                governance.run(operator,tool,'check-governance')
                bind.assert_called_once_with(operator)
                deploy.return_value.check.assert_called_once()
                state.data['access'].pop('qualification')
                with self.assertRaisesRegex(life.DeploymentError, 'qualify Lark'):
                    governance.run(operator,tool,'check-governance')
            result=subprocess.run(['docker','stack','config','--compose-file','-'],input=json.dumps(stack),text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)

    def test_shared_dev_wallet_funding_is_separate_recorded_and_never_repeated(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            previous=deepcopy(api.items['services']);calls=len(self.cast_calls)
            fixture=json.loads((roll.ROOT.parent/'common/fixtures/ethereum-wallets.json').read_text())
            def cast(command,*args):
                if args[:2]==('wallet','address') and '--mnemonic' in args and args[args.index('--mnemonic')+1]==fixture['mnemonic']:
                    index=int(args[args.index('--mnemonic-derivation-path')+1].split('/')[-1])
                    return fixture['accounts'][index]['address']
                return self.cast(command,*args)
            with patch.object(roll,'CAST_SHA256',hashlib.sha256(tool.read_bytes()).hexdigest()),patch.object(operator,'cast',side_effect=cast),redirect_stdout(io.StringIO()):
                result=operator.fund_test_wallets(tool)
                self.assertEqual(len(result['receipts']),6)
                signed=[args for args in self.cast_calls[calls:] if args[0]=='mktx']
                self.assertEqual(len(signed),6)
                self.assertTrue(all(args[args.index('--gas-limit')+1]=='21000' and 'increment()' not in args for args in signed))
                self.assertEqual(api.items['services'][:len(previous)],previous)
                before=len(api.writes);count=len(self.cast_calls)
                self.assertEqual(operator.fund_test_wallets(tool),result)
                self.assertEqual(len(api.writes),before)
                self.assertEqual(len(self.cast_calls),count)
                tx=state.data['rollup']['transactions']['test-l2-0']
                with self.assertRaisesRegex(life.DeploymentError,'inputs changed'):
                    operator.signed_rollup_transaction('test-l2-0',tool,'l2',tx['recipient'],1)
                state.data['rollup']['test_wallets']['amount_wei']='1'
                with self.assertRaisesRegex(life.DeploymentError,'inputs changed'):
                    operator.fund_test_wallets(tool)
                self.assertEqual(len(api.writes),before)

    def test_bootstrap_resumes_peering_lost_reply_without_repeating_transactions(self):
        for accepted in (False,True):
            with self.subTest(accepted=accepted),tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
                api=RollupApi(state);operator,tool=self.base(state,api)
                original=api.post
                def lost(path,body):
                    if path=='stacks/'+life.L1:
                        if accepted:original(path,body)
                        raise life.DeploymentError('lost peering reply')
                    return original(path,body)
                with patch.object(api,'post',side_effect=lost),self.assertRaisesRegex(life.DeploymentError,'lost peering reply'):
                    self.activate(operator,tool)
                self.assertEqual(state.data['rollup']['phase'],'peering')
                transactions=deepcopy(state.data['rollup']['transactions'])
                calls=len(self.cast_calls)
                if accepted:self.activate(operator,tool)
                else:
                    with self.assertRaisesRegex(life.DeploymentError,'inconclusive'):self.activate(operator,tool)
                self.assertEqual(state.data['rollup']['transactions'],transactions)
                self.assertEqual(len(self.cast_calls),calls)
                self.assertEqual(state.data['rollup']['phase'],'ready' if accepted else 'peering')

    def legacy_beacon_journal(self,state):
        state.data['rollup'].pop('l1_sync_repair',None)
        (state.directory/'state-before-l1-sync-repair.json').unlink(missing_ok=True)
        for name in ('beacon_mesh_repair_v2','builder_beacon_mesh_repair_v2','rollup_beacon_mesh_repair_v2'):
            state.data['pbs'].pop(name,None)
        state.save()

    def test_beacon_repair_changes_only_three_consensus_services_and_reuses_intents(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api)
            self.activate(operator,tool)
            self.legacy_beacon_journal(state)
            before=deepcopy(api.items['services'])
            after={'canonical_l1':{'number':'0x200'},'embedded_l1':{'number':'0x200'},
                   'nodes':{name:{'identity':{'peer_id':peer},'sync':{'sync_distance':'0','el_offline':False},
                       'peers':[{'connection_status':{'status':'connected'}}]}
                       for name,peer in [('beacon','16Uiu2'),('builder-beacon','16Uiu3'),('hydrationx-beacon','16Uiu4')]}}
            with patch.object(operator,'rollup_check',return_value={}),patch.object(operator,'diagnose',return_value=after):
                operator.repair_l1_sync()
                self.assertEqual(state.data['rollup']['l1_sync_repair']['phase'],'ready')
                for stack,role in ((life.L1,'beacon'),(BUILDER,'builder-beacon')):
                    self.assertIn('--enr-udp-port=9000',state.data['stacks'][stack]['compose']['services'][role]['command'])
                beacon=state.data['stacks'][roll.L2]['compose']['services']['beacon']
                self.assertEqual(beacon['environment']['EEZ_BEACON_BOOTSTRAP_ENR'],pbs_tests.ENR)
                changed={life.L1+'_beacon',BUILDER+'_builder-beacon',roll.L2+'_beacon'}
                for old in before:
                    if old['serviceName'] not in changed:
                        self.assertEqual(next(item for item in api.items['services'] if item['serviceName']==old['serviceName']),old)
                writes=len(api.writes)
                operator.repair_l1_sync()
                self.assertEqual(len(api.writes),writes)

    def test_repair_cannot_report_ready_with_an_isolated_or_stale_builder(self):
        for disconnected in (False,True):
            with self.subTest(disconnected=disconnected),tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
                api=RollupApi(state);operator,tool=self.base(state,api)
                self.activate(operator,tool)
                self.legacy_beacon_journal(state)
                evidence={'canonical_l1':{'number':'0x200'},'embedded_l1':{'number':'0x200'},
                          'nodes':{name:{'identity':{'peer_id':peer},'sync':{'sync_distance':'0','el_offline':False},
                                   'peers':[{'connection_status':{'status':'connected'}}]}
                                   for name,peer in [('beacon','16Uiu2'),('builder-beacon','16Uiu3'),('hydrationx-beacon','16Uiu4')]}}
                builder=evidence['nodes']['builder-beacon']
                if disconnected:builder['peers']=[]
                else:builder['sync']['sync_distance']='10'
                with patch.object(operator,'rollup_check',return_value={}),patch.object(operator,'diagnose',return_value=evidence):
                    with self.assertRaisesRegex(life.DeploymentError,'private beacon has not reconnected'):
                        operator.repair_l1_sync()
                self.assertEqual(state.data['rollup']['l1_sync_repair']['phase'],'checking')

    def test_access_requires_gateway_and_refuses_existing_hostname_routes_before_mutation(self):
        for collision in (False,True):
            with self.subTest(collision=collision),tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
                api=RollupApi(state);operator,tool=self.base(state,api)
                self.activate(operator,tool)
                if collision:
                    api.items['networks'].append({'networkName':'gateway','id':'g'*25})
                    api.items['services'][0]['labels']={'traefik.http.routers.existing.rule':'Host(`rpc.eez.lark.hydration.cloud`)'}
                    # Model a separate existing service, avoiding owned runtime fingerprint drift.
                    api.items['services'].append({**api.items['services'][0],'serviceName':'other','stack':'other','id':'x'*25})
                    del api.items['services'][0]['labels']
                before=len(api.writes)
                with self.assertRaises(life.DeploymentError):operator.expose()
                self.assertEqual(len(api.writes),before)
                self.assertEqual(state.data['schema'],3)

    def test_beacon_repair_reconciles_a_lost_reply_without_reposting(self):
        for accepted in (False,True):
            with self.subTest(accepted=accepted),tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
                api=RollupApi(state);operator,tool=self.base(state,api)
                self.activate(operator,tool)
                self.legacy_beacon_journal(state)
                # Fresh PBS already has the corrected flags. Reproduce the
                # installed pre-fix command before testing its upgrade failure.
                def legacy(spec):
                    command=spec['services']['beacon']['command']
                    command[:]=[arg for arg in command if not arg.startswith(('--enr-udp-port=','--discovery-port='))]
                operator.transition(life.L1,'fixture_legacy_discovery',legacy)
                original=api.post
                def lost(path,body):
                    if path=='stacks/'+life.L1:
                        if accepted:original(path,body)
                        raise life.DeploymentError('lost transition reply')
                    return original(path,body)
                before=len(api.writes)
                initial={'nodes':{name:{'identity':{'peer_id':peer}} for name,peer in [('beacon','16Uiu2'),('builder-beacon','16Uiu3'),('hydrationx-beacon','16Uiu4')]}}
                with patch.object(operator,'diagnose',return_value=initial),patch.object(api,'post',side_effect=lost),self.assertRaisesRegex(life.DeploymentError,'lost transition reply'):
                    operator.repair_l1_sync()
                after={'canonical_l1':{'number':'0x200'},'embedded_l1':{'number':'0x200'},
                       'nodes':{name:{'identity':{'peer_id':peer},'sync':{'sync_distance':'0','el_offline':False},
                       'peers':[{'connection_status':{'status':'connected'}}]}
                       for name,peer in [('beacon','16Uiu2'),('builder-beacon','16Uiu3'),('hydrationx-beacon','16Uiu4')]}}
                with patch.object(operator,'rollup_check',return_value={}),patch.object(operator,'diagnose',return_value=after):
                    if accepted:operator.repair_l1_sync()
                    else:
                        with self.assertRaisesRegex(life.DeploymentError,'inconclusive'):operator.repair_l1_sync()
                canonical=[entry for entry in api.writes[before:] if entry[0]=='stacks/'+life.L1]
                self.assertEqual(len(canonical),int(accepted))

    def test_unavailable_images_or_unknown_namespace_objects_prevent_credentials_and_mutation(self):
        for failure in ('images','collision'):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
                api=RollupApi(state);operator,tool=self.base(state,api)
                if failure=='collision':api.items['secrets'].append({'secretName':life.L2+'-node-env','id':'foreign'})
                before=deepcopy(state.data);writes=len(api.writes)
                with patch.object(roll,'CAST_SHA256',hashlib.sha256(tool.read_bytes()).hexdigest()), \
                     patch.object(roll,'verify_images',side_effect=life.DeploymentError('unavailable') if failure=='images' else None):
                    with self.assertRaises(life.DeploymentError):operator.bootstrap_rollup(inputs()['images'],{},tool)
                self.assertEqual(before,state.data)
                self.assertEqual(len(api.writes),writes)
                self.assertFalse(list(state.directory.glob('rollup-*.json')))

    def test_uncertain_secret_post_and_changed_inputs_never_retry_or_adopt(self):
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            api=RollupApi(state);operator,tool=self.base(state,api);api.fail_secret=True
            with self.assertRaisesRegex(life.DeploymentError,'lost resource response'):self.activate(operator,tool)
            self.assertEqual(state.data['resources']['secrets'][life.L2+'-deployer-env'],'pending')
            with self.assertRaisesRegex(life.DeploymentError,'earlier resource POST is inconclusive'):self.activate(operator,tool)
            changed=inputs()['images'];changed['node']='ghcr.io/other/node@sha256:'+'f'*64
            with self.assertRaisesRegex(life.DeploymentError,'inputs changed'):
                operator.bootstrap_rollup(changed,{'manifest':'test'},tool)
            self.assertEqual(sum(args[0]=='mktx' for args in self.cast_calls),0)


class NativeWalletTest(unittest.TestCase):
    def test_pinned_foundry_generates_private_roles_and_signs_counter_without_rpc_or_key_arguments(self):
        import shutil,subprocess
        tool=shutil.which('cast')
        if not tool or hashlib.sha256(Path(tool).read_bytes()).hexdigest()!=roll.CAST_SHA256:
            self.skipTest('requires the pinned Foundry 1.7.1 cast on PATH')
        with tempfile.TemporaryDirectory() as directory,life.State(Path(directory),'target') as state:
            state.data.update(schema=3,node_id='a'*25,receipt=RECEIPT,
                rollup={'accounts':{},'transactions':{},'images':inputs()['images']})
            state.data['stacks'][BUILDER]={'compose':{'services':{'builder-beacon':{'command':['--boot-nodes='+pbs_tests.ENR]}}}}
            operator=roll.RollupLifecycle(None,state,runtime,30)
            original=operator.cast;arguments=[]
            def capture(tool,*args):
                arguments.append(args)
                return original(tool,*args)
            with patch.object(operator,'cast',side_effect=capture):
                bundle=operator.credentials_rollup(Path(tool))
                keys={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in state.directory.glob('rollup-*')}
                operator.credentials_rollup(Path(tool))
                self.assertEqual(keys,{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in state.directory.glob('rollup-*')})
                self.assertEqual(len(set(bundle['accounts'].values())),7)
                snapshot={'schema':1,'sender':state.data['rollup']['accounts']['poster'],'target':'l2',
                          'nonce':'0x0','balance':hex(10**24),'base_fee':'0x7','counter':'0x0'}
                with patch.object(operator,'job_rollup',return_value=[{'line':'LARK_ROLLUP_SNAPSHOT '+json.dumps(snapshot)}]) as job:
                    tx=operator.signed_rollup_transaction('counter',Path(tool),'l2',
                        '0x0000000000000000000000000000000000000800',0,'0xd09de08a')
                    self.assertEqual(tx,operator.signed_rollup_transaction('counter',Path(tool),'l2',
                        '0x0000000000000000000000000000000000000800',0,'0xd09de08a'))
                    self.assertEqual(job.call_count,1)
                    transfer=operator.signed_rollup_transaction('test-l2-0',Path(tool),'l2',
                        '0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266',10000*10**18)
                self.assertTrue(all('--private-key' not in args for args in arguments))
                self.assertEqual(sum(args[:2]==('wallet','new-mnemonic') for args in arguments),7)
            decoded=json.loads(subprocess.check_output([tool,'decode-transaction',tx['raw'],'--json'],text=True))
            if isinstance(decoded,str):decoded=json.loads(decoded)
            self.assertEqual(int(decoded['chainId'],0) if isinstance(decoded['chainId'],str) else decoded['chainId'],696969)
            self.assertEqual(decoded['to'].lower(),'0x0000000000000000000000000000000000000800')
            self.assertEqual(decoded['input'],'0xd09de08a')
            self.assertEqual(tx['expected_counter_after'],'1')
            decoded=json.loads(subprocess.check_output([tool,'decode-transaction',transfer['raw'],'--json'],text=True))
            if isinstance(decoded,str):decoded=json.loads(decoded)
            self.assertEqual(decoded['input'],'0x')
            self.assertEqual(int(decoded['value'],0) if isinstance(decoded['value'],str) else decoded['value'],10000*10**18)
            self.assertEqual(int(decoded['gas'],0) if isinstance(decoded['gas'],str) else decoded['gas'],21000)
            fixture=json.loads((roll.ROOT.parent/'common/fixtures/ethereum-wallets.json').read_text())
            for account in fixture['accounts']:
                derived=subprocess.check_output([tool,'wallet','address','--mnemonic',fixture['mnemonic'],
                    '--mnemonic-derivation-path',fixture['derivation_path']+str(account['index'])],text=True).strip().lower()
                self.assertEqual(derived,account['address'])
