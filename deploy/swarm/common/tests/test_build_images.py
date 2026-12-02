"""Manual staging producer with mocked Git/Docker; no network or daemon."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'build-images.sh'


class ManualImagesTest(unittest.TestCase):
    def run_build(self, *, dirty=False, failed=False, push_failed=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root/'eez-core-protocol').mkdir()
        (root/'Cargo.lock').write_text('lock fixture')
        commands = root/'commands'
        commands.mkdir()
        git = commands/'git'
        git.write_text('''#!/usr/bin/env python3
import os,sys,tarfile
a=sys.argv[1:]
if a[:1]==['-C']:
    a=a[2:]
    if a==['rev-parse','--show-toplevel']:print(os.environ['TEST_ROOT']+'/eez-core-protocol')
    elif a==['rev-parse','HEAD']:print('b'*40)
elif a==['rev-parse','--show-toplevel']:print(os.environ['TEST_ROOT'])
elif a==['rev-parse','HEAD']:print('a'*40)
elif a[:1]==['diff']:sys.exit(int(os.environ['TEST_DIRTY']))
elif a[:1]==['ls-tree']:print('160000 commit '+'b'*40+' eez-core-protocol')
elif a[:2]==['remote','get-url']:print('git@github.com:example/eez.git')
elif a[:1]==['archive']:
    with tarfile.open(fileobj=sys.stdout.buffer,mode='w|'):pass
''')
        docker = commands/'docker'
        docker.write_text('''#!/usr/bin/env python3
import os,sys,json
from pathlib import Path
a=sys.argv[1:]
with open(os.environ['TEST_ROOT']+'/calls','a') as f:f.write(json.dumps(a)+'\\n')
if a[0]=='info':print('x86_64')
elif a[:2]==['buildx','inspect']:print('Driver: docker')
elif a[:2]==['buildx','build'] and os.environ['TEST_FAILED']=='1':sys.exit(1)
elif a[0]=='push' and os.environ.get('TEST_PUSH_FAILED')=='1':sys.exit(1)
elif a[0]=='create':print('temporary-container')
elif a[0]=='cp':Path(a[2]).write_text('binary fixture')
elif a[:2]==['image','inspect']:
    if a[-1]=='{{json .}}':print(json.dumps({'Id':'sha256:'+('e' if os.environ.get('TEST_IMAGE_CHANGED')=='1' else 'd')*64,'Os':'linux','Architecture':'amd64','Config':{'Labels':{
        'org.opencontainers.image.source':'https://github.com/example/eez','org.opencontainers.image.revision':'a'*40,
        'io.eez.protocol.revision':'b'*40,'io.eez.build.profile':'release','io.eez.build.method':'manual'}}}))
    elif 'RepoDigests' in a[-1]:print(json.dumps([a[2].split(':')[0]+'@sha256:'+'c'*64]))
    else:print('sha256:'+'d'*64)
''')
        for path in (git,docker):path.chmod(0o755)
        env={**os.environ,'PATH':str(commands)+os.pathsep+os.environ['PATH'],
             'TEST_ROOT':str(root),'TEST_DIRTY':str(int(dirty)),'TEST_FAILED':str(int(failed)),
             'TEST_PUSH_FAILED':str(int(push_failed))}
        result=subprocess.run(['bash',str(SCRIPT),'ghcr.io/example/lark',str(root/'output')],
                              env=env,capture_output=True,text=True)
        calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()] if (root/'calls').exists() else []
        return root,result,calls

    def retry(self,root,**overrides):
        env={**os.environ,'PATH':str(root/'commands')+os.pathsep+os.environ['PATH'],
             'TEST_ROOT':str(root),'TEST_DIRTY':'0','TEST_FAILED':'0',**overrides}
        return subprocess.run(['python3',str(SCRIPT.parent/'publish-images.py'),str(root/'output/manifest.json')],
                              cwd=root,env=env,capture_output=True,text=True)

    def test_manual_builds_are_sequential_bounded_and_digest_recorded(self):
        root,result,calls=self.run_build()
        self.assertEqual(result.returncode,0,result.stderr)
        builds=[a for a in calls if a[:2]==['buildx','build']]
        pushes=[a for a in calls if a[0]=='push']
        self.assertEqual(len(builds),3)
        self.assertEqual(len(pushes),3)
        self.assertEqual([build[build.index('--target')+1] for build in builds[:2]],['node','signer'])
        for build in builds[:2]:
            self.assertTrue(build[build.index('-f')+1].endswith('/Dockerfile.runtime'))
        for build in builds:
            self.assertIn('memory=24g',build)
            self.assertIn('cpu-quota=600000',build)
            self.assertIn('io.eez.build.method=manual',build)
            self.assertIn('org.opencontainers.image.revision='+'a'*40,build)
        for push in pushes:self.assertIn(':manual-',push[1])
        manifest=json.loads((root/'output/manifest.json').read_text())
        self.assertEqual(manifest['build_method'],'manual')
        self.assertEqual(manifest['qualification'],'live-staging-checks-pending')
        self.assertTrue(all('@sha256:' in value['reference'] for value in manifest['images'].values()))
        self.assertFalse(any(':latest' in arg for call in calls for arg in call))
        self.assertLess(max(calls.index(build) for build in builds),min(calls.index(push) for push in pushes))

    def test_build_failure_cannot_publish(self):
        _,result,calls=self.run_build(failed=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(call[0]=='push' for call in calls))

    def test_modified_checkout_cannot_build_or_publish(self):
        root,result,calls=self.run_build(dirty=True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(calls)
        self.assertFalse((root/'output').exists())

    def test_rejected_push_retains_local_manifest_and_can_resume_without_building(self):
        root,result,_=self.run_build(push_failed=True)
        self.assertNotEqual(result.returncode,0)
        manifest=json.loads((root/'output/manifest.json').read_text())
        self.assertFalse(manifest['published'])
        self.assertTrue(all(':manual-' in value['reference'] for value in manifest['images'].values()))
        result=self.retry(root)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(json.loads((root/'output/manifest.json').read_text())['published'])
        calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()]
        self.assertEqual(sum(call[:2]==['buildx','build'] for call in calls),3)
        before=sum(call[0]=='push' for call in calls)
        self.assertEqual(self.retry(root).returncode,0)
        calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()]
        self.assertEqual(sum(call[0]=='push' for call in calls),before)

    def test_changed_image_cannot_resume_publication(self):
        root,_,_=self.run_build(push_failed=True)
        result=self.retry(root,TEST_IMAGE_CHANGED='1')
        self.assertNotEqual(result.returncode,0)
        calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()]
        self.assertEqual(sum(call[0]=='push' for call in calls),1)

    def test_changed_archive_cannot_resume_publication(self):
        root,_,_=self.run_build(push_failed=True)
        (root/'output/runtime-binaries.tar.gz').write_text('changed')
        result=self.retry(root)
        self.assertNotEqual(result.returncode,0)
        calls=[json.loads(line) for line in (root/'calls').read_text().splitlines()]
        self.assertEqual(sum(call[0]=='push' for call in calls),1)
