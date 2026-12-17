"""Exercise durable fixture signing independently of the shared bundle submission."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

LOCAL = Path(__file__).resolve().parents[1]


class FixtureSigningTest(unittest.TestCase):
    def test_input_is_signed_once_and_partial_journal_never_resigns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'pbs').mkdir()
            (root/'rpc.sh').write_text('''check_l1() { return 0; }
wait_builder() { return 0; }
rpc() { printf '{"result":"0x1"}'; }
''')
            (root/'fixture.env').write_text('EEZ_L1_POSTER_KEY=public-fixture\n')
            (root/'cast').write_text('''#!/bin/sh
printf '%s\\n' "$1" >> "$CALLS"
case "$1" in
 wallet) echo 0x1111111111111111111111111111111111111111 ;;
 mktx) echo 0xdeadbeef ;;
 keccak) echo 0x2222222222222222222222222222222222222222222222222222222222222222 ;;
 *) exit 77 ;;
esac
''')
            (root/'cast').chmod(0o755)
            (root/'canary.sh').write_text('cat "$1"\n')
            script = (LOCAL/'sign-fixture.sh').read_text()
            for old, new in (('/rpc.sh',root/'rpc.sh'),('/l2-fixtures.env',root/'fixture.env'),
                             ('/pbs/',str(root/'pbs')+'/'),('/canary.sh',root/'canary.sh')):
                script = script.replace(old,str(new))
            env = {**os.environ,'PATH':str(root)+':'+os.environ['PATH'],
                   'CALLS':str(root/'calls'),'EEZ_CANARY_ID':'one',
                   'EEZ_L1_CHAIN_ID':'414141','EEZ_EXPECTED_BUILDER':'0x'+'33'*20}
            first = subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env)
            self.assertEqual(first.returncode,0,first.stderr)
            calls = (root/'calls').read_text()
            self.assertEqual(calls.count('mktx'),1)
            second = subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env)
            self.assertEqual(second.returncode,0,second.stderr)
            self.assertEqual(json.loads(first.stdout),json.loads(second.stdout))
            self.assertEqual((root/'calls').read_text(),calls)
            # A crash after reserving an attempt cannot authorize a fresh nonce/signature.
            (root/'pbs/probes/partial').mkdir()
            env['EEZ_CANARY_ID'] = 'partial'
            partial = subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env)
            self.assertNotEqual(partial.returncode,0)
            self.assertEqual((root/'calls').read_text(),calls)
            self.assertEqual(partial.stdout,'')
