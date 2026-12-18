"""Quorum rollout barriers, durable transaction ownership and role isolation."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import attestation as quorum
from stack_config import load


def member(index):
    return {'attester': '0x' + format(index, '040x'),
            'proof_system': '0x' + format(100 + index, '040x'), 'vkey': '0x' + format(200 + index, '064x')}


def saved_plan():
    return {'members': [member(i) for i in (1, 2, 3)], 'context': {
        'manager': '0x' + 'a'*40, 'registry': '0x' + 'b'*40},
        'transactions': [{'step': name, 'nonce': hex(index), 'sender': member(1)['attester'],
            'recipient': member(1)['proof_system'], 'data': '0x1234', 'gas': 100000, 'gas_price': 2000000000}
            for index, name in enumerate(('deploy-2', 'deploy-3', 'register-2', 'register-3', 'activate'))]}


class QuorumTest(unittest.TestCase):
    def run_rollout(self, state, failure=None):
        events = []
        durable = deepcopy(state)
        def save(): durable.update(deepcopy(state))
        def submit(tx):
            self.assertEqual(durable['plan']['transactions'][int(tx['nonce'], 16)]['raw'], tx['raw'])
            events.append(tx['step'])
            if failure == tx['step']: raise RuntimeError('uncertain receipt')
        def sign(tx, *args): return {**tx, 'raw': 'recorded-' + tx['nonce'], 'hash': 'hash-' + tx['nonce']}
        def agree():
            events.append('agree')
            if failure == 'agree': raise RuntimeError('two members unavailable')
        with patch.object(quorum, 'sign_transaction', side_effect=sign), patch.object(quorum, 'plan', side_effect=AssertionError('must retain plan')):
            try:
                quorum.rollout(state, save, [member(2)['attester'], member(3)['attester']], None, None, 1,
                    lambda: self.fail('must not resnapshot'), submit, lambda _: events.append('publish'),
                    lambda: events.append('start'), agree, lambda _: events.append('verify'))
            except RuntimeError:
                if failure is None: raise
        return events

    def test_threshold_is_last_and_requires_all_three_handshakes(self):
        state = {'plan': saved_plan()}
        events = self.run_rollout(state, 'agree')
        self.assertEqual(events, ['deploy-2', 'deploy-3', 'register-2', 'register-3', 'publish', 'start', 'agree'])
        self.assertNotIn('raw', state['plan']['transactions'][4])
        events = self.run_rollout(state)
        self.assertEqual(events[-3:], ['agree', 'activate', 'verify'])
        self.assertTrue(state['activated'])

    def test_uncertain_broadcast_retains_identical_nonce_bytes_and_prevents_following_operations(self):
        state = {'plan': saved_plan()}
        self.assertEqual(self.run_rollout(state, 'deploy-2'), ['deploy-2'])
        original = deepcopy(state['plan']['transactions'][0])
        self.run_rollout(state)
        self.assertEqual(state['plan']['transactions'][0], original)
        resumed = self.run_rollout(state)
        self.assertNotIn('activate', resumed)
        self.assertEqual(resumed[-1], 'verify')

    def test_member_key_replacement_and_duplicate_identities_are_rejected(self):
        state = {'plan': saved_plan()}
        state['plan']['members'][1]['attester'] = member(9)['attester']
        with self.assertRaisesRegex(ValueError, 'keys changed'): self.run_rollout(state)
        for key in ('attester', 'proof_system', 'vkey'):
            members = [member(i) for i in (1, 2, 3)]
            members[2][key] = members[1][key]
            with self.assertRaisesRegex(ValueError, 'duplicate'): quorum.roster(members)

    def test_extra_services_reuse_capacity_and_receive_only_their_own_secret(self):
        for network in ('localnet', 'lark'):
            base = load(Path(__file__).resolve().parents[2]/network/'network.yml', 'signers')
            original = deepcopy(base)
            spec = quorum.signer_stack(base, {2: 'key-two', 3: 'key-three'})
            self.assertEqual(base, original)
            self.assertEqual(set(spec['services']), {'signer-1', 'signer-2', 'signer-3'})
            self.assertEqual(spec['services']['signer-1'], base['services']['signer-1'])
            self.assertEqual(set(spec['volumes']), {'deployment'})
            for index in (2, 3):
                service = spec['services']['signer-' + str(index)]
                self.assertEqual(service['image'], base['services']['signer-1']['image'])
                self.assertEqual(service['deploy'], base['services']['signer-1']['deploy'])
                self.assertEqual(service['secrets'], [{'source': 'signer_' + str(index), 'target': 'signer-env'},
                    {'source': f'tls_signer_{index}', 'target': 'prover-tls'}])
                self.assertEqual(spec['secrets'][f'tls_signer_{index}']['name'],
                                 f'eez-{network}-hydrationx-tls-signer-{index}')
                self.assertEqual(len(service['configs']), 1)
