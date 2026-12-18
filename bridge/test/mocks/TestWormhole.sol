// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IWormhole} from "../../src/interfaces/IWormhole.sol";

/// @notice Stand-in for the Wormhole core in one-EVM tests, signed with test keys. It parses the
///         real message layout and makes the core's main checks, with the deployed core's results:
///         version 1 and guardian indices that ascend and exist (reverts), a quorum of
///         `n * 2 / 3 + 1` and `ecrecover` against `keccak256(keccak256(body))` (returns false).
/// @dev It holds one guardian set. The real core also accepts an older set that has not expired;
///      the fork tests run `L1Inbox` against the deployed core.
contract TestWormhole {
    address[] internal guardians;
    uint32 public immutable GUARDIAN_SET_INDEX;

    constructor(address[] memory keys, uint32 guardianSetIndex) {
        guardians = keys;
        GUARDIAN_SET_INDEX = guardianSetIndex;
    }

    function parseAndVerifyVM(bytes calldata encoded)
        external
        view
        returns (IWormhole.VM memory vm, bool valid, string memory reason)
    {
        vm = parseVM(encoded);
        if (vm.guardianSetIndex != GUARDIAN_SET_INDEX) return (vm, false, "invalid guardian set");
        if (vm.signatures.length < guardians.length * 2 / 3 + 1) return (vm, false, "no quorum");
        int256 last = -1;
        for (uint256 i; i < vm.signatures.length; ++i) {
            IWormhole.Signature memory sig = vm.signatures[i];
            require(int256(uint256(sig.guardianIndex)) > last, "signature indices must be ascending");
            last = int256(uint256(sig.guardianIndex));
            require(sig.guardianIndex < guardians.length, "guardian index out of bounds");
            if (ecrecover(vm.hash, sig.v, sig.r, sig.s) != guardians[sig.guardianIndex]) {
                return (vm, false, "VM signature invalid");
            }
        }
        return (vm, true, "");
    }

    /// @dev Layout: version(1) guardianSetIndex(4) count(1) count * [index(1) r(32) s(32) v(1)],
    ///      then the body: timestamp(4) nonce(4) emitterChain(2) emitter(32) sequence(8)
    ///      consistency(1) payload.
    function parseVM(bytes calldata e) public pure returns (IWormhole.VM memory vm) {
        vm.version = uint8(e[0]);
        require(vm.version == 1, "VM version incompatible");
        vm.guardianSetIndex = uint32(bytes4(e[1:5]));
        uint256 count = uint8(e[5]);
        vm.signatures = new IWormhole.Signature[](count);
        uint256 o = 6;
        for (uint256 i; i < count; ++i) {
            vm.signatures[i] = IWormhole.Signature({
                guardianIndex: uint8(e[o]),
                r: bytes32(e[o + 1:o + 33]),
                s: bytes32(e[o + 33:o + 65]),
                v: uint8(e[o + 65]) + 27
            });
            o += 66;
        }
        bytes calldata body = e[o:];
        vm.hash = keccak256(abi.encodePacked(keccak256(body)));
        vm.timestamp = uint32(bytes4(body[0:4]));
        vm.nonce = uint32(bytes4(body[4:8]));
        vm.emitterChainId = uint16(bytes2(body[8:10]));
        vm.emitterAddress = bytes32(body[10:42]);
        vm.sequence = uint64(bytes8(body[42:50]));
        vm.consistencyLevel = uint8(body[50]);
        vm.payload = body[51:];
    }
}
