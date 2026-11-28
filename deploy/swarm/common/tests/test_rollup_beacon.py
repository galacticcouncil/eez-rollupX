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
            (root/'peer').write_text('enr:public-fixture\n')
            binary = root/'lighthouse'
            binary.write_text('#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n')
            binary.chmod(0o755)
            script = (COMMON/'rollup/beacon-start.sh').read_text().replace('/pbs/beacon-peer.txt',str(root/'peer'))
            clean = {k:v for k,v in os.environ.items() if k!='EEZ_BEACON_FEE_RECIPIENT'}
            clean['PATH'] = str(root)+':'+os.environ['PATH']
            address = '0x'+'12'*20
            result = subprocess.run(['bash','-c',script],capture_output=True,text=True,
                env={**clean,'EEZ_BEACON_FEE_RECIPIENT':address})
            self.assertEqual(result.returncode,0,result.stderr)
            args = json.loads(result.stdout)
            self.assertIn('--suggested-fee-recipient='+address,args)
            self.assertIn('--boot-nodes=enr:public-fixture',args)
            self.assertIn('--libp2p-addresses=enr:public-fixture',args)
            for value in (None,'','invalid'):
                env = dict(clean)
                if value is not None:env['EEZ_BEACON_FEE_RECIPIENT']=value
                result = subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(result.stdout,'')
