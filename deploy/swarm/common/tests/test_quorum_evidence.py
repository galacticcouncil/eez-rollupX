"""Independent ABI fixture exercises the rollup-specific proof assignment check."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('quorum_evidence', Path(__file__).resolve().parents[1]/'rollup/quorum-evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def word(value): return value.to_bytes(32, 'big')


def fixture(indexes=(0, 1), proof_size=65):
    # One tuple with a 12-word head; three independently constructed ABI tails.
    systems = word(2) + word(101) + word(102)
    rollup = word(1) + word(64) + word(len(indexes)) + b''.join(word(i) for i in indexes)
    assignments = word(1) + word(32) + rollup
    proof = word(proof_size) + bytes(96)
    proofs = word(2) + word(64) + word(64 + len(proof)) + proof + proof
    head = [0] * 12
    head[5] = 384
    head[6] = head[5] + len(systems)
    head[9] = head[6] + len(assignments)
    return '0xe4a480e4' + (word(32) + b''.join(word(value) for value in head) + systems + assignments + proofs).hex()


MEMBERS = [{'proof_system': '0x' + format(100+i, '040x'), 'attester': '0x' + format(i, '040x')} for i in (1, 2, 3)]


class EvidenceTest(unittest.TestCase):
    def test_success_selects_two_independent_signers_for_the_intended_rollup(self):
        result = evidence.verify(fixture(), MEMBERS, 1)
        self.assertEqual(result['attesters'], [member['attester'] for member in MEMBERS[:2]])

    def test_global_proof_count_cannot_hide_a_single_rollup_assignment(self):
        for raw, rollup, excluded in ((fixture((0,)), 1, None), (fixture((1, 0)), 1, None),
                (fixture((0, 2)), 1, None), (fixture(), 2, None),
                (fixture(proof_size=64), 1, None), (fixture(), 1, MEMBERS[0]['proof_system']),
                (fixture()[:-64], 1, None)):
            with self.subTest(rollup=rollup, excluded=excluded), self.assertRaises(ValueError):
                evidence.verify(raw, MEMBERS, rollup, excluded)
