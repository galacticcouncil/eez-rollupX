"""Anonymous registry inspection and exact runtime-manifest/source identity gates."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
REPO=ROOT.parents[2]
sys.path.insert(0,str(ROOT))
import images
from lifecycle import DeploymentError
from test_rollup import inputs


class ImagesTest(unittest.TestCase):
    def labels(self, manifest):
        origin=subprocess.check_output(['git','-C',str(REPO),'remote','get-url','origin'],text=True).strip()
        source=origin.removesuffix('.git').replace('git@github.com:', 'https://github.com/')
        return {'org.opencontainers.image.revision':manifest['root_commit'],
                'org.opencontainers.image.source':source,
                'io.eez.protocol.revision':manifest['protocol_commit'],'io.eez.build.profile':'release'}

    def test_wrong_source_is_rejected_even_for_matching_revision(self):
        refs,manifest=self.manifest()
        labels={**self.labels(manifest),'org.opencontainers.image.source':'https://github.com/other/fork'}
        with patch.object(images,'inspect',return_value=labels), self.assertRaisesRegex(DeploymentError,'identity mismatch'):
            images.verify(refs,manifest)

    def test_compatible_node_update_retains_old_signer_and_deploy_revisions(self):
        refs,manifest=self.manifest()
        labels=self.labels(manifest)
        def metadata(reference):
            return labels if reference==refs['node'] else {**labels,'org.opencontainers.image.revision':'0'*40}
        with patch.object(images,'inspect',side_effect=metadata):
            self.assertEqual(len(images.verify_node(refs['node'],manifest,refs)),5)
            with self.assertRaisesRegex(DeploymentError,'identity mismatch'):images.verify(refs,manifest)
        manifest['protocol_commit']='0'*40
        with patch.object(images,'inspect') as inspect,self.assertRaises(DeploymentError):
            images.verify_node(refs['node'],manifest,refs)
        inspect.assert_not_called()

    def manifest(self):
        refs=inputs()['images']
        return refs,{'schema':2,'root_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
          'protocol_commit':subprocess.check_output(['git','ls-tree','HEAD','eez-core-protocol'],text=True).split()[2],
          'cargo_lock_sha256':hashlib.sha256((REPO/'Cargo.lock').read_bytes()).hexdigest(),
          'binaries_sha256':'a'*64,'platform':'linux/amd64','profile':'release','published':True,
          'images':{role:{'reference':refs[role],'image_id':'sha256:'+'a'*64} for role in ('node','signer','deploy')}}

    def test_registry_lookup_is_anonymous_platform_bound_and_never_imports_images(self):
        reference=inputs()['images']['node']
        metadata={'manifest':{'digest':reference.split('@')[1]},
                  'image':{'linux/amd64':{'os':'linux','architecture':'amd64','config':{'Labels':{'test':'value'}}}}}
        def run(args,**kwargs):
            self.assertEqual(args[:1],['docker'])
            self.assertIn('imagetools',args)
            self.assertNotIn('pull',args)
            config=Path(args[args.index('--config')+1])
            self.assertEqual(json.loads((config/'config.json').read_text()),{'auths':{}})
            self.assertNotIn('DOCKER_AUTH_CONFIG',kwargs['env'])
            self.assertNotIn('GITHUB_TOKEN',kwargs['env'])
            return subprocess.CompletedProcess(args,0,json.dumps(metadata),'')
        with patch.dict(os.environ,{'DOCKER_AUTH_CONFIG':'PRIVATE_SENTINEL','GITHUB_TOKEN':'PRIVATE_SENTINEL'}), \
             patch.object(images.subprocess,'run',side_effect=run):
            self.assertEqual(images.inspect(reference),{'test':'value'})
            metadata['manifest']['digest']='sha256:'+'0'*64
            with self.assertRaisesRegex(DeploymentError,'digest mismatch'):images.inspect(reference)
            metadata['manifest']['digest']=reference.split('@')[1]
            metadata['image']['linux/amd64']['architecture']='arm64'
            with self.assertRaisesRegex(DeploymentError,'linux/amd64'):images.inspect(reference)
        with patch.object(images.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','PRIVATE_SENTINEL')):
            with self.assertRaises(DeploymentError) as error:images.inspect(reference)
            self.assertNotIn('PRIVATE_SENTINEL',str(error.exception))

    def test_ghcr_must_be_the_registry_before_any_lookup(self):
        for registry in ('other.example/ghcr.io', 'mirror.ghcr.io', 'ghcr.io.example', 'ghcr.io:5000'):
            refs = inputs()['images']
            refs['node'] = refs['node'].replace('ghcr.io', registry)
            with self.subTest(registry=registry), patch.object(images, 'inspect') as inspect:
                with self.assertRaisesRegex(DeploymentError, 'must use GHCR'):
                    images.verify(refs, {})
                inspect.assert_not_called()

    def test_runtime_manifest_and_registry_labels_must_match_before_qualification(self):
        refs,manifest=self.manifest()
        labels=self.labels(manifest)
        with patch.object(images,'inspect',return_value=labels) as inspect:
            evidence=images.verify(refs,manifest)
            self.assertEqual(len(evidence),5)
            self.assertEqual(inspect.call_count,5)
            manifest['build_method']='manual'
            manifest['qualification']='live-staging-checks-pending'
            self.assertEqual(images.verify(refs,manifest),evidence)
            labels['io.eez.protocol.revision']='0'*40
            with self.assertRaisesRegex(DeploymentError,'identity mismatch'):images.verify(refs,manifest)
        for key,value in (('published',False),('root_commit','0'*40),('profile','debug')):
            candidate=deepcopy(manifest);candidate[key]=value
            with patch.object(images,'inspect') as inspect,self.assertRaises(DeploymentError):images.verify(refs,candidate)
            inspect.assert_not_called()
        refs['node']='ghcr.io/other/node@sha256:'+'f'*64
        with patch.object(images,'inspect') as inspect,self.assertRaisesRegex(DeploymentError,'differs from its manifest'):
            images.verify(refs,manifest)
        inspect.assert_not_called()
