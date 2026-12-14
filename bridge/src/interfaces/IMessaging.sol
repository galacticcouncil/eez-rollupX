// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @title IL1Inbox
/// @notice Ethereum entry for messages from Hydration to our L2. Anyone can relay a signed
///         Wormhole message; the inbox checks it and calls the target L2 contract through its EEZ
///         proxy in the same transaction, so the relay must be sent to the Composer's L1 front.
/// @dev If the L2 call fails, the whole relay reverts: relaying the same message again later is
///      the retry. The inbox keeps no record of relayed messages. The L2 receiver records each
///      message it accepts (`IHydrationMessageReceiver.delivered`), and that record is the only
///      proof of delivery; see `relayMessage` for why L1 cannot hold it.
interface IL1Inbox {
    error ZeroAddress();
    error InvalidRollupId();
    error InvalidChainId();
    /// @param reason The reason the Wormhole core returned, e.g. "VM signature invalid" or
    ///        "no quorum". For some malformed messages the core reverts with its own error string
    ///        instead, and that revert is passed through unchanged.
    error InvalidMessage(string reason);
    error WrongSourceChain(uint16 emitterChainId);
    error NotFinalized(uint8 consistencyLevel);
    error WrongDestination(uint256 l2ChainId);

    /// @notice A relay returned the delivery receipt on L1. This is not proof of delivery: read
    ///         `delivered(messageId)` on the L2 target for that.
    event MessageRelayed(bytes32 indexed messageId, bytes32 indexed hydrationSender, address indexed target);

    /// @notice Check a signed Wormhole message and deliver it to its L2 target.
    /// @return messageId The Wormhole message hash, which the L2 target accepts once.
    function relayMessage(bytes calldata vaa) external returns (bytes32 messageId);
}

/// @title IHydrationMessageReceiver
/// @notice What an L2 contract implements to receive messages from Hydration. See
///         `HydrationMessageReceiver` for the caller check and the once-only record.
interface IHydrationMessageReceiver {
    /// @param messageId The Wormhole message hash. A receiver accepts each id once.
    /// @param hydrationSender The Hydration contract that published the message, as Wormhole's
    ///        32-byte address (a 20-byte EVM address, left-padded with zeros).
    /// @return receipt `DeliveryReceipt.DELIVERED` when the message was handled.
    function onHydrationMessage(
        bytes32 messageId,
        bytes32 hydrationSender,
        bytes calldata data
    )
        external
        returns (bytes32 receipt);

    /// @notice Whether this contract has accepted the message: the proof that it was delivered.
    function delivered(bytes32 messageId) external view returns (bool);
}
