"""Static checks for the server localnet's storage and network boundaries."""
import json
from pathlib import Path
import unittest

import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"common"))
from stack_config import load as load_compose
from check_jobs import environment


ROOT = Path(__file__).resolve().parents[1]


class LocalnetStackTest(unittest.TestCase):
    def test_all_runtime_roles_have_valid_limits_and_reservations(self):
        count = 0
        for name in ('l1', 'l2', 'signers', 'relay', 'builder', 'boost', 'explorers'):
            stack = load_compose(ROOT/'network.yml',name)
            for role, service in stack['services'].items():
                resource = service['deploy']['resources']
                limits, reserved = resource['limits'], resource['reservations']
                self.assertGreater(float(limits['cpus']), 0, role)
                self.assertGreater(float(reserved['cpus']), 0, role)
                self.assertLessEqual(float(reserved['cpus']), float(limits['cpus']), role)
                def memory(value):
                    return float(value[:-1]) * {'M': 2**20, 'G': 2**30}[value[-1]]
                self.assertGreater(memory(reserved['memory']), 0, role)
                self.assertLessEqual(memory(reserved['memory']), memory(limits['memory']), role)
                count += 1
        self.assertEqual(count, 21)

    def setUp(self):
        self.stack = load_compose(ROOT/'network.yml','l1')
        self.prepare = load_compose(ROOT/'network.yml','prepare')

    def test_images_are_immutable_and_ports_private(self):
        for service in self.stack["services"].values():
            self.assertRegex(service["image"], r"@sha256:[0-9a-f]{64}$")
            self.assertNotIn("ports", service)
            self.assertEqual(list(service["networks"]), ["l1"])

    def test_single_writers_stay_on_the_data_node(self):
        for service in self.stack["services"].values():
            deploy = service["deploy"]
            self.assertEqual(deploy["replicas"], 1)
            self.assertEqual(deploy["update_config"]["order"], "stop-first")
            self.assertEqual(deploy["rollback_config"]["order"], "stop-first")
            self.assertIn("node.labels.platform.data == true", deploy["placement"]["constraints"])

    def test_preparation_and_clients_share_fresh_chain_volumes(self):
        for role in ("genesis", "validators"):
            self.assertEqual(self.prepare["volumes"][role], self.stack["volumes"][role])
        for role, volume in self.stack["volumes"].items():
            self.assertTrue(volume["external"])
            self.assertEqual(volume["name"], f"eez-localnet-414141-{role}")
        for role in ("execution", "beacon", "validator"):
            self.assertIn("genesis:/genesis:ro", self.stack["services"][role]["volumes"])

    def test_engine_secret_only_reaches_execution_and_beacon(self):
        for role in ("execution", "beacon"):
            self.assertEqual(self.stack["services"][role]["secrets"],
                             [{"source": "engine_jwt", "target": "engine-jwt"}])
        self.assertNotIn("secrets", self.stack["services"]["validator"])
        self.assertTrue(self.stack["secrets"]["engine_jwt"]["external"])

    def test_fixture_and_health_check_match_local_manifest(self):
        manifest = json.loads((ROOT.parents[1] / "networks/localnet.example.json").read_text())
        self.assertEqual(manifest["l1_chain_id"], 414141)
        self.assertEqual(manifest["l2_chain_id"], 424242)
        self.assertIn(f'export CHAIN_ID={manifest["l1_chain_id"]} ', (ROOT / "scripts/prepare.sh").read_text())
        context = environment(ROOT/"network.yml")
        for layer in ("l1", "l2"):
            self.assertEqual(int(context[f"EEZ_{layer.upper()}_CHAIN_ID"]), manifest[f"{layer}_chain_id"])

    def test_every_runtime_and_setup_task_has_bounded_logs(self):
        for filename in ("stacks/l1.yml", "stacks/relay.yml", "stacks/builder.yml", "stacks/boost.yml", "stacks/l2.yml",
                         "stacks/prepare.yml", "stacks/pbs-bootstrap.yml", "stacks/builder-fund.yml",
                         "stacks/pbs-canary.yml", "stacks/l2-deploy.yml", "stacks/l2-canary.yml"):
            stack = load_compose(ROOT/'network.yml',Path(filename).stem)
            for name, service in stack["services"].items():
                self.assertEqual(service["logging"], {
                    "driver": "json-file", "options": {"max-size": "20m", "max-file": "3"}},
                    f"{filename}: {name}")
