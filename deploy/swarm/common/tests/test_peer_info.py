"""Private peer discovery waits through startup but rejects a different genesis."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

COMMON=Path(__file__).resolve().parents[1]


class PeerInfoTest(unittest.TestCase):
    def test_transient_startup_retries_and_identity_mismatch_fails_closed(self):
        for fatal in (False,True):
            with self.subTest(fatal=fatal),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                count=root/'count'
                rpc=root/'rpc.sh'
                rpc.write_text('check_l1() {\n'
                    f'  local n=0; [[ ! -f {count} ]] || read -r n < {count}\n'
                    f'  echo $((n+1)) > {count}\n'
                    +('  return 2\n' if fatal else '  (( n > 0 ))\n')+'}\n')
                curl=root/'curl'
                curl.write_text('#!/usr/bin/env bash\necho '+"'"+json.dumps({'data':{'p2p_addresses':['/ip4/192.0.2.1/tcp/9000'],
                    'enr':'enr:fixture','peer_id':'fixture'}})+"'\n")
                curl.chmod(0o755)
                sleep=root/'sleep';sleep.write_text('#!/usr/bin/env bash\nexit 0\n');sleep.chmod(0o755)
                script=(COMMON/'checks/peer-info.sh').read_text().replace('/rpc.sh',str(rpc))
                result=subprocess.run(['bash','-c',script],capture_output=True,text=True,timeout=5,
                    env={**os.environ,'PATH':str(root)+':'+os.environ['PATH']})
                self.assertEqual(result.returncode,2 if fatal else 0,result.stderr)
                self.assertEqual(int(count.read_text()),1 if fatal else 2)
                if fatal:self.assertEqual(result.stdout,'')
                else:self.assertIn('LARK_BEACON_PEER ',result.stdout)
