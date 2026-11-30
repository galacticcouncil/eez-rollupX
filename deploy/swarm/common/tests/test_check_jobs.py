"""Shared read-only payload descriptions never authorize signed-job retries."""
from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from check_jobs import ACTIONS,requirements,readonly_command


class CheckJobsTest(unittest.TestCase):
    def test_payload_requirements_are_independent_of_transport(self):
        self.assertEqual(requirements(ACTIONS['check-all']),{'pbs':True,'deployment':True,'explorers':False})
        self.assertEqual(requirements(ACTIONS['check-explorers']),{'pbs':False,'deployment':False,'explorers':True})
        self.assertEqual(readonly_command(ACTIONS['check-all']),'bash /l1.sh && bash /pbs.sh && bash /l2.sh')

    def test_signed_or_unknown_payloads_cannot_gain_readonly_retries(self):
        for scripts in (ACTIONS['probe-pbs'],(),('unknown.sh',),('l1.sh','canary.sh')):
            with self.subTest(scripts=scripts),self.assertRaises(ValueError):readonly_command(scripts)
