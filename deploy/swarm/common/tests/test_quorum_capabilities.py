"""Portable identity vectors and bounded capability decoding, independent of Rust."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

COMMON=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('quorum_caps',COMMON/'rollup/quorum-capabilities.py')
caps=importlib.util.module_from_spec(spec);spec.loader.exec_module(caps)


class CapabilitiesTest(unittest.TestCase):
    def test_curl_does_not_parse_the_signer_port_as_a_certificate_password(self):
        with patch.dict(caps.os.environ, EEZ_PROVER_TLS_DIR='/private/tls'), \
                patch.object(caps.subprocess, 'Popen', side_effect=OSError('captured')) as launch:
            with self.assertRaisesRegex(OSError, 'captured'):
                caps.capabilities('signer-2')
        args = launch.call_args.args[0]
        self.assertEqual(launch.call_args.kwargs['cwd'], Path('/private/tls/signer-2:50061'))
        for flag, name in (('--cacert', 'ca.pem'), ('--cert', 'cert.pem'), ('--key', 'key.pem')):
            self.assertEqual(args[args.index(flag) + 1], name)
        self.assertEqual(args[-1], 'https://signer-2:50061/prove.v2.Prover/Capabilities')

    def test_exact_portable_json_and_rlp_vectors(self):
        vectors=json.loads((COMMON.parents[2]/'crates/eez-control-rpc/conformance/validation-identity.json').read_text())
        self.assertEqual(vectors['validation_version'],11)
        for item in vectors['canonical_json']:
            self.assertEqual(caps.canonical(item['input']).hex(),item['canonical_utf8_hex'][2:])
        for item in vectors['invalid_json']:
            with self.subTest(item=item),self.assertRaises((ValueError,UnicodeError)):caps.canonical(item)
        for item in vectors['identities']:
            raw=lambda key:bytes.fromhex(item[key][2:])
            encoded=caps.identity_preimage(int(item['rollup_id']),int(item['chain_id']),raw('system_address'),
                raw('eez_l2_address'),raw('chain_document_digest'),raw('network_profile_hash'),raw('registry'),raw('manager'))
            self.assertEqual(encoded.hex(),item['rlp'][2:])

    def test_identity_limits_and_frame_boundaries_fail_closed(self):
        identity=b'a'*32
        fields={1:1,2:2,3:identity,4:1024,5:1000,6:1000,7:500,9:1000,10:1000}
        caps.validate(fields,identity,6)
        for key,value in ((1,0),(2,1),(3,b'b'*32),(4,5),(5,0),(7,1001),(9,0)):
            with self.subTest(key=key),self.assertRaises(ValueError):caps.validate({**fields,key:value},identity,6)
        body=b'\x08\x01\x10\x02\x1a\x20'+identity
        self.assertEqual(caps.decode_frame(b'\x00'+len(body).to_bytes(4,'big')+body),{1:1,2:2,3:identity})
        for frame in (b'',b'\x01'+len(body).to_bytes(4,'big')+body,b'\x00\x00\x00\x00\x02\x08\x80',
                      b'\x00\x00\x00\x00\x04\x08\x01\x08\x01',bytes(4097)):
            with self.subTest(size=len(frame)),self.assertRaises(ValueError):caps.decode_frame(frame)
