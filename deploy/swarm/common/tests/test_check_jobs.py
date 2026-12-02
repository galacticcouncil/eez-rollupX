"""Shared read-only payload descriptions never authorize signed-job retries."""
from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from check_jobs import ACTIONS,requirements,readonly_command,environment,DEPENDENCIES


class CheckJobsTest(unittest.TestCase):
    def test_chain_ids_and_quorum_dependencies_come_from_shared_profiles(self):
        root=Path(__file__).resolve().parents[2]
        for network,l1,l2 in (('localnet','414141','424242'),('lark','686868','696969')):
            context=environment(root/network/'network.yml')
            self.assertEqual((context['EEZ_L1_CHAIN_ID'],context['EEZ_L2_CHAIN_ID']),(l1,l2))
        for dependencies in DEPENDENCIES.values():
            for path,target in dependencies.values():
                self.assertTrue(path.is_file())
                self.assertEqual('/'+path.name,target)
    def test_payload_requirements_are_independent_of_transport(self):
        self.assertEqual(requirements(ACTIONS['check-all']),{'pbs':True,'deployment':True,'explorers':False})
        self.assertEqual(requirements(ACTIONS['check-explorers']),{'pbs':False,'deployment':False,'explorers':True})
        self.assertEqual(readonly_command(ACTIONS['check-all']),'bash /l1.sh && bash /pbs.sh && bash /l2.sh')

    def test_signed_or_unknown_payloads_cannot_gain_readonly_retries(self):
        for scripts in (ACTIONS['probe-pbs'],(),('unknown.sh',),('l1.sh','canary.sh')):
            with self.subTest(scripts=scripts),self.assertRaises(ValueError):readonly_command(scripts)
