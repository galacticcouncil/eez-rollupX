"""Read-only L2 checks select the explicit network and reject invalid/mismatched IDs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

COMMON=Path(__file__).resolve().parents[1]


class L2CheckTest(unittest.TestCase):
    def execute(self,expected,actual):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);out=root/'out';out.mkdir()
            (out/'deployment-complete').touch();(out/'file').write_text('public')
            (out/'deployment.sha256').write_text(hashlib.sha256(b'public').hexdigest()+'  '+str(out/'file')+'\n')
            (root/'sleep').write_text('#!/bin/sh\nexit 0\n');(root/'sleep').chmod(0o755)
            (root/'curl').write_text('''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:];root=Path(os.environ['ROOT'])
if '--data' not in args:print(json.dumps({'data':{'is_syncing':False,'is_optimistic':False,'el_offline':False}}));sys.exit(0)
method=json.loads(args[args.index('--data')+1])['method']
if method=='eth_chainId':result=hex(int(os.environ['ACTUAL']))
elif method=='eth_blockNumber':
 marker=root/'head';result='0x2' if marker.exists() else '0x1';marker.touch()
elif method=='eth_call':result='0x'+'0'*64
elif method=='eth_getBlockByNumber':result={'number':'0x1'}
else:raise AssertionError(method)
print(json.dumps({'result':result}))
''')
            (root/'curl').chmod(0o755)
            script=(COMMON/'checks/l2.sh').read_text().replace('/out/',str(out)+'/')
            env={k:v for k,v in os.environ.items() if k!='EEZ_L2_CHAIN_ID'}
            env.update(PATH=str(root)+':'+os.environ['PATH'],ROOT=str(root),ACTUAL=str(actual))
            if expected is not None:env['EEZ_L2_CHAIN_ID']=str(expected)
            return subprocess.run(['bash','-c',script],capture_output=True,text=True,env=env,timeout=10)

    def test_localnet_default_lark_override_and_invalid_or_conflicting_values(self):
        for expected,actual in ((None,424242),(424242,424242),(696969,696969)):
            result=self.execute(expected,actual)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('L2 '+str(actual)+' advanced',result.stdout)
        for expected,actual in (('',424242),('invalid',424242),(0,424242),(696969,424242)):
            result=self.execute(expected,actual)
            self.assertNotEqual(result.returncode,0)
            self.assertNotIn('advanced',result.stdout)
