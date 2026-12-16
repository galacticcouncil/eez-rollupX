"""Pinned Foundry independently decodes the exact offline-signed rollout bytes."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attestation import plan, sign_transaction


class NativePlanTest(unittest.TestCase):
    def test_create_and_manager_calls_bind_nonce_chain_and_payload_without_rpc(self):
        tool = shutil.which('cast')
        if not tool or hashlib.sha256(Path(tool).read_bytes()).hexdigest() != 'ccd95a4607ca3ebfcb88bb90e7235cdb7f0564f5f1afa17478d5fccabbb222cb':
            self.skipTest('requires pinned Foundry 1.7.1 cast')
        def cast(*args): return subprocess.check_output([tool, *args], text=True, timeout=10).strip()
        with tempfile.TemporaryDirectory() as directory:
            mnemonic = Path(directory)/'mnemonic'
            mnemonic.write_text('test test test test test test test test test test test junk')
            wallet = ['--mnemonic', str(mnemonic), '--mnemonic-derivation-path', "m/44'/60'/0'/0/0"]
            owner = cast('wallet', 'address', *wallet).lower()
            context = dict(threshold=1, sender=owner, owner=owner, manager='0x'+'11'*20,
                registry='0x'+'22'*20, attester='0x'+'33'*20, proof_system='0x'+'44'*20,
                vkey='0x'+'55'*32, network_profile='0x'+'66'*32, nonce='0x5', pending_nonce='0x5',
                bytecode='0x6000', balance=hex(10**24), base_fee='0x1')
            planned = plan(context, ['0x'+'77'*20, '0x'+'88'*20], cast)
            self.assertEqual(planned['members'][1]['proof_system'], '0x5fc8d32690cc91d4c39d9d3abcbd16989f875707')
            funding = dict(sender=owner, recipient='0x'+'99'*20, data='0x', nonce='0xa',
                           gas=21000, gas_price=10**9, value=hex(10**18))
            for index, transaction in enumerate([*planned['transactions'], funding]):
                signed = sign_transaction(transaction, 414141, cast, wallet)
                decoded = json.loads(cast('decode-transaction', signed['raw'], '--json'))
                if isinstance(decoded, str): decoded = json.loads(decoded)
                self.assertEqual(int(decoded['nonce'], 0), 5 + index)
                self.assertEqual(int(decoded['chainId'], 0), 414141)
                self.assertEqual(int(decoded['value'], 0), int(transaction['value'], 0))
                self.assertEqual(decoded['input'], transaction['data'])
                self.assertEqual(decoded['to'].lower() if decoded['to'] else None, transaction['recipient'])
            for key, value in (('threshold', 2), ('pending_nonce', '0x6'), ('balance', '0x0')):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    plan({**context, key: value}, ['0x'+'77'*20, '0x'+'88'*20], cast)
