"""Local profile wiring and materialized builder-fixture checks."""
import json
from pathlib import Path
import subprocess
import unittest

import yaml
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"common"))
from stack_config import load as load_compose

LOCAL = Path(__file__).resolve().parents[1]
COMPONENTS = LOCAL.parent / 'common'


class ComponentsTest(unittest.TestCase):
    def test_each_stack_config_resolves_after_relocation(self):
        components=yaml.safe_load((LOCAL/'network.yml').read_text())['components']
        self.assertGreater(len(components),10)
        for path in components:
            stack=load_compose(LOCAL/'network.yml',path)
            for config in stack.get('configs',{}).values():
                if 'file' in config:
                    self.assertTrue(Path(config['file']).is_file(),path)
        relay = load_compose(LOCAL/'network.yml','relay')
        for service in ('postgres','relay-api','relay-housekeeper'):
            self.assertEqual(relay['services'][service]['environment']['EEZ_RELAY_DATABASE'],
                             'eez_localnet_relay')
        for component, service in (('l2', 'composer'), ('signers', 'signer-1')):
            rollup = load_compose(LOCAL/'network.yml',component)
            self.assertEqual(rollup['services'][service]['entrypoint'][-1],'/l2-fixtures.env')

    def test_local_builder_fixture_matches_shared_policy(self):
        import sys
        result = subprocess.run([sys.executable,str(COMPONENTS/'pbs/builder_config.py'),
            str(LOCAL/'fixtures/builder-profile.json'),'--check',str(LOCAL/'fixtures/builder.template.toml')],
            capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_shared_builder_renderer_rejects_missing_and_unsafe_values(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('builder_config',COMPONENTS/'pbs/builder_config.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        values = json.loads((LOCAL/'fixtures/builder-profile.json').read_text())
        values['RELAY_PUBLIC_KEY'] = '__RELAY_PUBLIC_KEY__'
        for bad in ('', 'quote"', 'line\nnext', 'escape\\value'):
            with self.subTest(value=bad),self.assertRaises(ValueError):
                module.render({**values,'SUBSIDY':bad})
        values.pop('SUBSIDY')
        with self.assertRaises(ValueError):module.render(values)
