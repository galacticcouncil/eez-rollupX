"""Known-peer refresh is repeatable and rejects mismatched genesis/identities."""
import json
import os
from pathlib import Path
import subprocess
import signal
import tempfile
import time
import unittest

COMMON = Path(__file__).resolve().parents[1]


class ConnectPeersTest(unittest.TestCase):
    def run_case(self, case='good'):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ids = {node: 'peer'+str(index)*8 for index, node in enumerate(('beacon','builder-beacon','hydrationx-beacon'),1)}
            (root/'input.json').write_text(json.dumps({'peer_ids':ids}))
            (root/'rpc.sh').write_text('check_l1() { return 0; }\nexpected_genesis() { echo \'{"genesis_validators_root":"root","genesis_time":1}\'; }\n')
            (root/'curl').write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
from urllib.parse import urlsplit
r=Path(os.environ['CASE_ROOT']); args=sys.argv[1:]; url=urlsplit(args[-1]); node='beacon' if url.hostname == 'l1-beacon' else url.hostname
ids=json.loads((r/'input.json').read_text())['peer_ids']
old_enrs={n:'enr:'+chr(97+i)*64 for i,n in enumerate(ids)}
enrs={n:'enr:'+chr((100 if os.environ.get('ROTATED') else 97)+i)*64 for i,n in enumerate(ids)}
state=json.loads((r/'state.json').read_text()) if (r/'state.json').exists() else {}
if '--data' in args:
 data=json.loads(args[args.index('--data')+1]); target=next(n for n in ids if data['enr'] in (enrs[n],old_enrs[n]))
 with (r/'posts').open('a') as f:f.write(node+' '+target+' '+url.path+'\\n')
 if url.path.endswith('/remove_peer'):state.setdefault(node,{}).pop(target,None)
 else:state.setdefault(node,{})[target]=True
 (r/'state.json').write_text(json.dumps(state)); print('null');sys.exit(0)
if url.path.endswith('/genesis'):
 result={'genesis_validators_root':'wrong' if os.environ['CASE']=='genesis' and node=='hydrationx-beacon' else 'root','genesis_time':'1'}
elif url.path.endswith('/identity'):
 result={'peer_id':'wrong' if os.environ['CASE']=='identity' and node=='hydrationx-beacon' else ids[node],'enr':enrs[node],
 'p2p_addresses':['/ip4/'+('127.0.0.2' if os.environ.get('ROTATED') and os.environ['CASE']=='address' else '127.0.0.1')+'/tcp/9000/p2p/'+ids[node]]}
elif url.path.endswith('/peers'):
 result=[{'peer_id':ids[n],'peer_info':{'is_trusted':True,'connection_status':{'status':'connected'}}} for n in state.get(node,{})]
else:raise AssertionError(url.path)
print(json.dumps({'data':result}))
''')
            (root/'curl').chmod(0o755)
            script=(COMMON/'checks/connect-peers.sh').read_text().replace('/rpc.sh',str(root/'rpc.sh')).replace('/input.json',str(root/'input.json')).replace('/tmp/beacon-peers',str(root/'cache'))
            env={**os.environ,'CASE':case,'CASE_ROOT':str(root),'PATH':str(root)+':'+os.environ['PATH']}
            first=subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env,timeout=10)
            if case in ('rotate','address'):env['ROTATED']='1'
            second=subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env,timeout=10)
            posts=(root/'posts').read_text().splitlines() if (root/'posts').exists() else []
            return first,second,posts

    def test_all_six_directed_connections_are_registered_once(self):
        first,second,posts=self.run_case()
        self.assertEqual(first.returncode,0,first.stderr)
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertEqual(len(posts),6)
        self.assertEqual(len(set(posts)),6)
        self.assertNotIn('refreshed',second.stdout)

    def test_identity_or_genesis_mismatch_cannot_register_any_peer(self):
        for case in ('identity','genesis'):
            with self.subTest(case=case):
                first,second,posts=self.run_case(case)
                self.assertNotEqual(first.returncode,0)
                self.assertNotEqual(second.returncode,0)
                self.assertEqual(posts,[])

    def test_enr_metadata_changes_do_not_flap_links_but_address_changes_replace_registrations(self):
        first,second,posts=self.run_case('rotate')
        self.assertEqual(first.returncode,0,first.stderr)
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertEqual(len(posts),6)
        first,second,posts=self.run_case('address')
        self.assertEqual(first.returncode,0,first.stderr)
        self.assertEqual(second.returncode,0,second.stderr)
        self.assertEqual(len(posts),18)
        self.assertEqual(sum(line.endswith('/remove_peer') for line in posts),6)

    def test_peer_manager_shutdown_cancels_its_current_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            worker=root/'worker.sh'
            worker.write_text('''#!/usr/bin/env bash
set -eu
printf '%s %s\\n' "$$" "$PPID" > "$CASE_ROOT/worker-pids"
trap 'touch "$CASE_ROOT/stopped"; exit 0' TERM
while true; do sleep 0.1; done
''')
            script=(COMMON/'checks/peer-manager.sh').read_text().replace('/connect-peers.sh',str(worker))
            process=subprocess.Popen(['bash','-c',script],env={**os.environ,'CASE_ROOT':str(root)},
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            pids=[]
            try:
                deadline=time.monotonic()+5
                while not (root/'worker-pids').exists() and time.monotonic()<deadline:time.sleep(0.01)
                self.assertTrue((root/'worker-pids').exists(),'refresh worker did not start')
                pids=[int(value) for value in (root/'worker-pids').read_text().split()]
                time.sleep(0.05)  # Let the worker install its TERM trap.
                process.terminate()
                self.assertEqual(process.wait(timeout=2),0)
                self.assertTrue((root/'stopped').exists(),'refresh worker was left running')
            finally:
                if process.poll() is None:process.kill();process.wait()
                for pid in pids:
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass
