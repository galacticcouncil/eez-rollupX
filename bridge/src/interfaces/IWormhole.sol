// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @notice The part of the Wormhole core contract the bridge uses. The struct layouts and the
///         function signature match Wormhole's `ethereum/contracts/interfaces/IWormhole.sol`
///         (checked at wormhole 6c77a63), so this interface talks to the deployed core.
interface IWormhole {
    struct Signature {
        bytes32 r;
        bytes32 s;
        uint8 v;
        uint8 guardianIndex;
    }

    struct VM {
        uint8 version;
        uint32 timestamp;
        uint32 nonce;
        uint16 emitterChainId;
        bytes32 emitterAddress;
        uint64 sequence;
        uint8 consistencyLevel;
        bytes payload;
        uint32 guardianSetIndex;
        Signature[] signatures;
        bytes32 hash;
    }

    /// @notice Parse a signed message and check it against the guardian set it names: the
    ///         current set, or an older one that has not expired yet; a quorum of signatures; and
    ///         each signature from its guardian. Some malformed messages make the core revert with
    ///         its own error string instead of returning `valid == false`.
    /// @return vm The parsed message. `vm.hash` is `keccak256(keccak256(body))`, unique per message.
    /// @return valid Whether every check passed.
    /// @return reason Why a check failed, empty when `valid`.
    function parseAndVerifyVM(bytes calldata encodedVM)
        external
        view
        returns (VM memory vm, bool valid, string memory reason);
}
