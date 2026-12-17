"""Common ordering and terminal observations are independent of the transport."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'common'))
from runtime_lifecycle import change, settled, job_complete, JobFailure


class RuntimeTest(unittest.TestCase):
    def test_unknown_roles_and_invalid_replicas_cannot_scale(self):
        class Adapter:
            roles={'unrelated':None}
            def preflight(self):pass
            def apply(self,*args):raise AssertionError('must not scale')
        for count in (True,2,-1):
            with self.assertRaises(ValueError):change(Adapter(),count)
        with self.assertRaises(ValueError):change(Adapter(),1)

    def test_dependency_failure_prevents_starting_consumers(self):
        class Adapter:
            roles=dict.fromkeys(('postgres','execution','beacon','builder','validator','l2-node'))
            calls=[]
            def preflight(self):pass
            def apply(self,roles,replicas):
                self.calls.extend(roles)
                if 'beacon' in roles:raise RuntimeError('transport failed')
                return True
        adapter=Adapter()
        with self.assertRaises(RuntimeError):change(adapter,1)
        self.assertIn('execution',adapter.calls)
        self.assertNotIn('builder',adapter.calls)
        self.assertNotIn('validator',adapter.calls)

    def test_actual_shutdown_and_one_current_writer_are_required(self):
        self.assertFalse(settled([dict(state='running',desiredState='shutdown')],0))
        self.assertFalse(settled([dict(state='orphaned')],0))
        self.assertTrue(settled([dict(state='shutdown')],0))
        self.assertFalse(settled([dict(state='running'),dict(state='running',desiredState='shutdown')],1))
        self.assertTrue(settled([dict(state='shutdown'),dict(state='running',desiredState='running')],1))

    def test_single_attempt_jobs_never_hide_prior_failures(self):
        self.assertFalse(job_complete([]))
        self.assertTrue(job_complete([dict(state='complete')]))
        for tasks in ([dict(state='failed')],[dict(state='orphaned')],
                      [dict(state='failed'),dict(state='complete')]):
            with self.assertRaises(JobFailure):job_complete(tasks)
