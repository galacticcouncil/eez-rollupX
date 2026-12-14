// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @title HydrationMessage
/// @notice The format of a message from Hydration to a contract on our L2, as a Hydration contract
///         publishes it through Wormhole, and the constants `L1Inbox` checks.
/// @dev A Hydration contract sends a message by calling the Wormhole core on Hydration:
///        wormhole.publishMessage(nonce, HydrationMessage.encode(l2ChainId, target, data), 202)
///      The publishing contract's own address is the sender the L2 app sees; Wormhole guarantees
///      it. No other contract on Hydration is involved.
library HydrationMessage {
    /// @notice Hydration's Wormhole chain ID.
    uint16 internal constant HYDRATION_WORMHOLE_CHAIN = 73;

    /// @notice Wormhole's "finalized" consistency level: guardians sign only after the source
    ///         block is final, so a reorg on Hydration cannot undo a delivered message.
    uint8 internal constant FINALIZED = 202;

    /// @notice First word of every message, so Hydration's other Wormhole payloads (token
    ///         transfers, governance actions) are never read as L2 messages.
    bytes32 internal constant TAG = keccak256("eez.hydration.l2-message.v0");

    error NotAnL2Message();

    /// @param l2ChainId The destination L2's EVM chain ID. It keeps a message for one L2 from
    ///        being relayed into another, since a Wormhole message is valid on every chain.
    /// @param target The L2 contract to call. It must implement `IHydrationMessageReceiver`.
    /// @param data Passed to the target unchanged.
    function encode(uint256 l2ChainId, address target, bytes memory data) internal pure returns (bytes memory) {
        return abi.encode(TAG, l2ChainId, target, data);
    }

    /// @notice Decode a payload, reverting with `NotAnL2Message` when it does not start with `TAG`.
    ///         A tagged payload that is otherwise malformed reverts in `abi.decode`.
    function decode(bytes memory payload) internal pure returns (uint256 l2ChainId, address target, bytes memory data) {
        bytes32 tag;
        if (payload.length >= 32) {
            assembly ("memory-safe") {
                tag := mload(add(payload, 0x20))
            }
        }
        if (tag != TAG) revert NotAnL2Message();
        (, l2ChainId, target, data) = abi.decode(payload, (bytes32, uint256, address, bytes));
    }
}
