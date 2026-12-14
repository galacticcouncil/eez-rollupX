// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

// Wormhole's "finalized" consistency level. On Ethereum the guardians sign such a message only
// after its block is final; 200 and 201 would let them sign earlier.
uint8 constant WORMHOLE_FINALIZED = 202;

/// @title IWormholePublisher
/// @notice The part of the Wormhole core that publishes messages. The function and event
///         signatures match Wormhole's `ethereum/contracts/interfaces/IWormhole.sol`.
/// @dev An L2 contract publishes on Ethereum by calling these functions on the Ethereum core's EEZ
///      proxy on the L2. EEZ then runs the call on Ethereum from the L2 contract's own EEZ proxy
///      there, so that proxy is the message's emitter.
interface IWormholePublisher {
    /// @notice Emitted by the core for every published message. The guardians sign what it says.
    event LogMessagePublished(
        address indexed sender, uint64 sequence, uint32 nonce, bytes payload, uint8 consistencyLevel
    );

    /// @notice Publish `payload` with the caller as the emitter. The core requires
    ///         `msg.value == messageFee()` exactly and reverts with "invalid fee" otherwise.
    /// @return sequence The emitter's sequence number for this message, counting from 0.
    function publishMessage(
        uint32 nonce,
        bytes memory payload,
        uint8 consistencyLevel
    )
        external
        payable
        returns (uint64 sequence);

    function messageFee() external view returns (uint256);

    /// @notice The sequence number the emitter's next message will get.
    function nextSequence(address emitter) external view returns (uint64);

    /// @notice The Wormhole chain id the guardians give this core's messages (2 on Ethereum).
    function chainId() external view returns (uint16);
}
