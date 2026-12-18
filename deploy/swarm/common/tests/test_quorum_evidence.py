"""Independent ABI fixture exercises the rollup-specific proof assignment check."""
import importlib.util
import json
import subprocess
import tempfile
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('quorum_evidence', Path(__file__).resolve().parents[1]/'rollup/quorum-evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def word(value): return value.to_bytes(32, 'big')


def fixture(indexes=(0, 1), proof_size=65):
    # One tuple with a 11-word head; three independently constructed ABI tails.
    systems = word(2) + word(101) + word(102)
    rollup = word(1) + word(96) + word(2**64 - 1) + word(len(indexes)) + b''.join(word(i) for i in indexes)
    assignments = word(1) + word(32) + rollup
    proof = word(proof_size) + bytes(96)
    proofs = word(2) + word(64) + word(64 + len(proof)) + proof + proof
    head = [0] * 11
    head[5] = 352
    head[6] = head[5] + len(systems)
    head[9] = head[6] + len(assignments)
    return '0x336e3814' + (word(32) + b''.join(word(value) for value in head) + systems + assignments + proofs).hex()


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

    def run_post_check(self, *, number=400, canonical=True, wrong_block=False, excluded=2):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canary, post, block = ('0x' + digit*64 for digit in 'abc')
            inputs = {'block_hash':canary, 'l1_start':'0x64', 'excluded':MEMBERS[excluded]['proof_system']}
            (root/'input.json').write_text(json.dumps(inputs))
            (root/'plan.json').write_text(json.dumps({'members':MEMBERS}))
            replies = {
                'eez_getSettlementByL2Block': {'canonicalL2':canonical, 'matchedL2Block':{'hash':canary},
                                               'l1TransactionHash':post, 'l1BlockHash':block, 'l1BlockNumber':hex(number)},
                'eth_getTransactionReceipt': {'status':'0x1','blockNumber':hex(number),
                                               'transactionHash':post,'blockHash':block},
                'eth_getBlockByNumber': {'hash':canary if wrong_block else block,'transactions':[
                    {'hash':canary,'to':'0xabc','input':'0xdead'},  # unrelated earlier post
                    {'hash':post,'to':'0xabc','input':fixture()}]},
            }
            for method, result in replies.items():
                (root/method).write_text(json.dumps({'result':result}))
            (root/'rpc.sh').write_text("""
check_l1() { :; }
cast() { echo 2; }
sha256sum() { :; }
rpc() { echo "$@" >> calls; cat "$1"; }
""")
            (root/'deployments.env').write_text(
                'EEZ_REGISTRY_ADDRESS=0xabc\nEEZ_ROLLUP_MANAGER_ADDRESS=0x123\nEEZ_ROLLUP_ID=1\n')
            script = Path(evidence.__file__).with_name('quorum-posts.sh').read_text()
            script = script.replace('/rpc.sh','./rpc.sh').replace('/input.json','input.json')
            script = script.replace('/out/deployments.env','deployments.env').replace('/out/quorum/plan.json','plan.json')
            script = script.replace('/quorum-evidence.py',evidence.__file__)
            result = subprocess.run(['bash','-c',script],cwd=root,text=True,capture_output=True,timeout=5)
            self.assertEqual((root/'calls').read_text().splitlines()[0],
                             f'eez_getSettlementByL2Block ["{canary}"] composer 18998')
            return result

    def test_exact_canary_post_survives_long_delay_and_ignores_unrelated_posts(self):
        result = self.run_post_check()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('EEZ_QUORUM_POSTS_VERIFIED posts=1',result.stdout)

    def test_require_canonical_post_after_pause_without_excluded_signer(self):
        for case in ({'number':100},{'canonical':False},{'wrong_block':True},{'excluded':0}):
            with self.subTest(case=case):
                result = self.run_post_check(**case)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('POSTS_VERIFIED',result.stdout)
                if 'excluded' in case:
                    self.assertIn('paused signer participated',result.stderr)
