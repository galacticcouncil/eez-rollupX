"""Network profiles bind shared templates, with typed values and fail-closed selection."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'common'))
import stack_config as config


class StackConfigTest(unittest.TestCase):
    def fixture(self, directory):
        root=Path(directory)
        (root/'node.yml').write_text(json.dumps({'template':{'services':{'node':{
            'image':'fixture','command':['run','__FLAGS__'],'deploy':{'replicas':'__COUNT__'}},
            'optional':{'image':'other'}},'configs':{'entry':{'file':'run.sh'}}}}))
        profile=root/'network.yml';profile.write_text(json.dumps({'schema':1,'values':{'FLAGS':[],'COUNT':0},
            'components':{'node':{'services':['node']}},'checks':{}}))
        return profile

    def test_zero_empty_splices_and_component_selection_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(config,'STACKS',Path(directory)):
            path=self.fixture(directory);spec=config.load(path,'node')
            self.assertEqual(spec['services']['node']['command'],['run'])
            self.assertEqual(spec['services']['node']['deploy']['replicas'],0)
            self.assertNotIn('optional',spec['services'])
            spec['services']['node']['command'].append('mutation')
            self.assertEqual(config.load(path,'node')['services']['node']['command'],['run'])
            with self.assertRaises(ValueError):config.load(path,'unsupported')

    def test_bad_profile_and_missing_values_reject(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(config,'STACKS',Path(directory)):
            path=self.fixture(directory);data=json.loads(path.read_text())
            data['values'].pop('COUNT');path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):config.load(path,'node')
            path.write_text('schema: [\nPRIVATE_SENTINEL: invalid')
            with self.assertRaises(ValueError) as error:config.load(path,'node')
            self.assertNotIn('PRIVATE_SENTINEL',str(error.exception))

    def test_invalid_roles_and_template_paths_reject(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(config,'STACKS',Path(directory)):
            path=self.fixture(directory);original=json.loads(path.read_text())
            for update in ({'services':[]},{'services':['unknown']},{'template':'../escape'}):
                data={**original,'components':{'node':update}};path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):config.load(path,'node')
