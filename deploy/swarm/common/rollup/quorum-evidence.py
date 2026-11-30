#!/usr/bin/env python3
"""Decode the pinned Core batch fields needed for settlement quorum evidence.

Receipt success establishes on-chain signature verification. This independently
checks that the intended rollup selected two distinct configured signing keys.
"""
import json
from pathlib import Path
import sys


def verify(raw, members, rollup_id, excluded=None):
    if not raw.startswith('0xe4a480e4'):
        raise ValueError('not the pinned Core postAndVerifyBatch selector')
    data = bytes.fromhex(raw[10:])
    def word(at):
        if at < 0 or at % 32 or at + 32 > len(data): raise ValueError('invalid ABI word')
        return int.from_bytes(data[at:at+32], 'big')
    batch = word(0)
    if batch != 32 or batch + 12*32 > len(data): raise ValueError('invalid batch tuple')
    def array(at):
        size = word(at)
        if size > 16 or at + 32 + size*32 > len(data): raise ValueError('invalid quorum array')
        return at + 32, size
    systems_at, count = array(batch + word(batch + 5*32))
    systems = []
    for index in range(count):
        value = word(systems_at + index*32)
        if not 0 < value < 2**160: raise ValueError('invalid verifier address')
        systems.append('0x' + format(value, '040x'))
    known = {member['proof_system']: member['attester'] for member in members}
    if count not in (2, 3) or systems != sorted(set(systems)) or not set(systems) <= known.keys():
        raise ValueError('batch does not contain two or three configured verifiers')
    if excluded in systems: raise ValueError('paused signer participated in degraded test')
    proofs_at, proofs = array(batch + word(batch + 9*32))
    if proofs != count: raise ValueError('proof count mismatch')
    for index in range(proofs):
        start = proofs_at + word(proofs_at + index*32)
        if word(start) != 65 or start + 32 + 65 > len(data): raise ValueError('invalid ECDSA proof length')
    rollups_at, rollups = array(batch + word(batch + 6*32))
    selected = []
    for index in range(rollups):
        start = rollups_at + word(rollups_at + index*32)
        if word(start) != rollup_id: continue
        indexes_at, size = array(start + word(start + 32))
        indexes = [word(indexes_at + i*32) for i in range(size)]
        if indexes != sorted(set(indexes)) or any(i >= count for i in indexes): raise ValueError('invalid rollup assignments')
        selected.append([systems[i] for i in indexes])
    if len(selected) != 1 or len({known[system] for system in selected[0]}) < 2:
        raise ValueError('intended rollup did not select two independent signers')
    return {'proof_systems': systems, 'attesters': [known[system] for system in selected[0]]}


if __name__ == '__main__':
    try:
        bindings = json.loads(Path(sys.argv[1]).read_text())
        result = verify(sys.stdin.read().strip(), bindings['members'], int(sys.argv[2]),
                        sys.argv[3] if len(sys.argv) == 4 else None)
        print(json.dumps(result))
    except (ValueError, KeyError, IndexError) as error:
        sys.exit(str(error))
