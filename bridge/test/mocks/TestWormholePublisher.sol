// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IWormholePublisher} from "../../src/interfaces/IWormholePublisher.sol";

/// @title TestWormholePublisher
/// @notice TEST ONLY. Stands in for the Wormhole core's publishing side where there is no Wormhole.
///         It copies the real core's `publishMessage`: an exact fee, one sequence counter per
///         caller, and the same event. Nothing signs what it emits.
contract TestWormholePublisher is IWormholePublisher {
    uint256 public messageFee;
    mapping(address emitter => uint64) public nextSequence;

    function publishMessage(
        uint32 nonce,
        bytes memory payload,
        uint8 consistencyLevel
    )
        external
        payable
        returns (uint64 sequence)
    {
        require(msg.value == messageFee, "invalid fee");
        sequence = nextSequence[msg.sender]++;
        emit LogMessagePublished(msg.sender, sequence, nonce, payload, consistencyLevel);
    }
}
