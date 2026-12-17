"""The shared beacon launcher passes explicit network inputs to Lighthouse."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

COMMON = Path(__file__).resolve().parents[1]


class BeaconLauncherTest(unittest.TestCase):
    def test_fee_recipient_and_saved_peer_reach_lighthouse_and_invalid_inputs_cannot_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            peer='/dns4/l1-beacon/tcp/9000/p2p/16Uiu2PublicFixture'
            (root/'peer').write_text(peer+'\n')
            binary = root/'lighthouse'
            binary.write_text('#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n')
            binary.chmod(0o755)
            script = (COMMON/'rollup/beacon-start.sh').read_text().replace('/pbs/beacon-peer.txt',str(root/'peer')).replace('/pbs/beacon-enr.txt',str(root/'enr'))
            clean = {k:v for k,v in os.environ.items() if k not in ('EEZ_BEACON_FEE_RECIPIENT','EEZ_BEACON_BOOTSTRAP_ENR')}
            clean['HOSTNAME']='eez-fixture-task'
            clean['PATH'] = str(root)+':'+os.environ['PATH']
            address = '0x'+'12'*20
            result = subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address})
            self.assertEqual(result.returncode,0,result.stderr)
            args = json.loads(result.stdout)
            self.assertEqual([arg for arg in args if arg.startswith('--logfile-max-number')],
                             ['--logfile-max-number=0'])
            self.assertIn('--suggested-fee-recipient='+address,args)
            self.assertIn('--boot-nodes='+peer,args)
            self.assertIn('--libp2p-addresses='+peer,args)
            self.assertIn('--enr-address=eez-fixture-task',args)
            self.assertIn('--enr-udp-port=9000',args)
            enr='enr:'+'a'*100
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address,'EEZ_BEACON_BOOTSTRAP_ENR':enr})
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('--boot-nodes='+enr,json.loads(result.stdout))
            for invalid in ('','enr:bad','/ip4/unrecorded'):
                result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                    env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address,'EEZ_BEACON_BOOTSTRAP_ENR':invalid})
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(result.stdout,'')
            (root/'enr').write_text(enr)
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address})
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('--boot-nodes='+enr,json.loads(result.stdout))
            override='enr:'+'b'*100
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address,'EEZ_BEACON_BOOTSTRAP_ENR':override})
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('--boot-nodes='+override,json.loads(result.stdout))
            (root/'enr').write_text('')
            result=subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address})
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,'')
            for value in (None,'','invalid'):
                env = dict(clean)
                if value is not None:env['EEZ_BEACON_FEE_RECIPIENT']=value
                result = subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(result.stdout,'')

    def test_consensus_launcher_uses_docker_task_hostname_and_preserves_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            binary=root/'lighthouse'
            binary.write_text('#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n')
            binary.chmod(0o755)
            env={**os.environ,'PATH':str(root)+':'+os.environ['PATH'],'HOSTNAME':'docker-task-fixture'}
            script=COMMON/'rollup/lighthouse-start.sh'
            result=subprocess.run(['bash',str(script),'bn','--discovery-port=9000'],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout),['bn','--discovery-port=9000','--enr-address=docker-task-fixture'])
            result=subprocess.run(['bash',str(script),'lighthouse','bn'],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout),['bn','--enr-address=docker-task-fixture'])
            env['HOSTNAME']=''
            result=subprocess.run(['bash',str(script),'bn'],env=env,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,'')
