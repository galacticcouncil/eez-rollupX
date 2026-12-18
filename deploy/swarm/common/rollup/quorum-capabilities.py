#!/usr/bin/env python3
"""Independent v2 capability preflight against immutable local deployment inputs.

Encoding follows eez-control-rpc/VALIDATION_IDENTITY.md and its portable vectors.
No server-reported identity is used as configuration. This checks compatibility;
Core still verifies the actual settlement signatures.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile


class Number:
    def __init__(self, token): self.token = token


def canonical(document):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('duplicate JSON key')
            key.encode('utf-8')
            result[key] = value
        return result
    def invalid(_): raise ValueError('invalid JSON number')
    if isinstance(document,bytes):document=document.decode('utf-8')
    value = json.loads(document, object_pairs_hook=pairs, parse_int=Number, parse_float=Number, parse_constant=invalid)
    def encode(item, depth=0):
        if isinstance(item, (dict, list)) and depth >= 128: raise ValueError('JSON nesting exceeds 128')
        if isinstance(item, Number): return item.token
        if isinstance(item, dict):
            return '{' + ','.join(json.dumps(k, ensure_ascii=False)+':'+encode(item[k], depth+1)
                                  for k in sorted(item, key=lambda k:k.encode('utf-8'))) + '}'
        if isinstance(item, list): return '[' + ','.join(encode(v, depth+1) for v in item) + ']'
        return json.dumps(item, ensure_ascii=False, separators=(',', ':'))
    return encode(value).encode('utf-8')


def rlp(value):
    if isinstance(value, int): value = value.to_bytes((value.bit_length()+7)//8, 'big')
    if isinstance(value, list):
        data = b''.join(rlp(item) for item in value); offset = 0xc0
    else:
        data = value; offset = 0x80
        if len(data) == 1 and data[0] < 128: return data
    if len(data) < 56: return bytes([offset+len(data)]) + data
    length = len(data).to_bytes((len(data).bit_length()+7)//8, 'big')
    return bytes([offset+55+len(length)]) + length + data


def identity_preimage(rollup_id, chain_id, system, eezl2, digest, profile, registry, manager):
    return rlp([b'eez.validation-identity', 11, rollup_id, chain_id, system, eezl2, digest, profile, registry, manager])


def keccak(data):
    result = subprocess.run(['cast', 'keccak'], input=b'0x'+data.hex().encode(), capture_output=True, timeout=15, check=True)
    return bytes.fromhex(result.stdout.decode().strip()[2:])


def decode_frame(data):
    if not 5 <= len(data) <= 4096 or data[0] != 0 or int.from_bytes(data[1:5], 'big') != len(data)-5:
        raise ValueError('invalid unary gRPC frame')
    data = data[5:]; pos = 0; fields = {}
    def varint():
        nonlocal pos
        value = 0
        for shift in range(0, 70, 7):
            if pos >= len(data): raise ValueError('truncated protobuf integer')
            byte = data[pos]; pos += 1; value |= (byte & 127) << shift
            if not byte & 128:
                if value >= 2**64: raise ValueError('protobuf integer overflow')
                return value
        raise ValueError('oversized protobuf integer')
    while pos < len(data):
        tag = varint(); field, wire = tag >> 3, tag & 7
        if field == 0: raise ValueError('invalid protobuf field')
        if wire == 0: value = varint()
        elif wire == 2:
            size = varint()
            if pos+size > len(data): raise ValueError('truncated protobuf bytes')
            value = data[pos:pos+size]; pos += size
        else: raise ValueError('unsupported capability field encoding')
        if field in fields: raise ValueError('duplicate capability field')
        fields[field] = value
    return fields


def validate(fields, expected, minimum):
    if fields.get(1) != 1 or fields.get(2) != 2 or fields.get(3) != expected:
        raise ValueError('signer validation identity/profile mismatch')
    if not isinstance(fields.get(4),int) or not minimum <= fields[4] <= 2**32-1: raise ValueError('invalid signer window ceiling')
    if any(not isinstance(fields.get(i), int) or fields[i] <= 0 for i in (5,6,7,9,10)):
        raise ValueError('invalid signer effective limits')
    if fields[7] > min(fields[5], 268435456): raise ValueError('invalid signer message limit')


def capabilities(host):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory); request = root/'request'; headers = root/'headers'
        request.write_bytes(bytes(5))
        tls = Path(os.environ['EEZ_PROVER_TLS_DIR']) / (host + ':50061')
        # curl treats a colon in --cert as the start of a password. Keep the
        # host:port directory in cwd and pass only the PEM filenames.
        process = subprocess.Popen(['curl','-q','-fsS','--http2','--max-time','10',
            '--cacert','ca.pem','--cert','cert.pem','--key','key.pem',
            '-H','Content-Type: application/grpc','-H','TE: trailers','--dump-header',str(headers),
            '--data-binary','@'+str(request),'https://'+host+':50061/prove.v2.Prover/Capabilities'],
            cwd=tls, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            body = process.stdout.read(4097)
            if len(body) > 4096: raise ValueError('capability response exceeds 4 KiB')
            if process.wait(timeout=12): raise ValueError('capability transport failed')
            statuses = [line.split(':',1)[1].strip() for line in headers.read_text().splitlines()
                        if line.lower().startswith('grpc-status:')]
            if statuses != ['0']: raise ValueError('capability RPC did not succeed')
            return decode_frame(body)
        finally:
            if process.poll() is None: process.kill(); process.wait()
            process.stdout.close()


def main():
    document = Path('/out/l2-genesis.json').read_bytes()
    if len(document) > 8*1024*1024: raise ValueError('genesis exceeds preflight bound')
    genesis = json.loads(document)
    profile = subprocess.check_output(['eez-genesis-block-hash','/out/l2-genesis.json','--network-profile','/out/l1-genesis.json'],timeout=30,text=True).strip()
    raw = lambda name: bytes.fromhex(os.environ[name].removeprefix('0x'))
    expected = keccak(identity_preimage(int(os.environ['EEZ_ROLLUP_ID']), genesis['config']['chainId'],
        raw('EEZ_L2_SYSTEM_ADDRESS'),raw('EEZL2_ADDRESS'),keccak(canonical(document)),
        bytes.fromhex(profile[2:]),raw('EEZ_REGISTRY_ADDRESS'),raw('EEZ_ROLLUP_MANAGER_ADDRESS')))
    minimum = genesis['config']['rollupX']['syncIntervalBlocks']
    ceilings = {}
    for host in ('signer-1','signer-2','signer-3'):
        fields = capabilities(host); validate(fields, expected, minimum); ceilings[host] = fields[4]
    print('EEZ_QUORUM_CAPABILITIES '+json.dumps({'schema':1,'validation_identity':'0x'+expected.hex(),'members':3,'window_ceilings':ceilings}))


if __name__ == '__main__':
    try: main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit('Quorum capability preflight failed: '+str(error)) from None
