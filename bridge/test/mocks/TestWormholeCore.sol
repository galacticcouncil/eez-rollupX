// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IWormholePublisher} from "../../src/interfaces/IWormholePublisher.sol";
import {TestWormhole} from "./TestWormhole.sol";

/// @title TestWormholeCore
/// @notice TEST NETWORKS ONLY. Stands in for the Wormhole core on a chain without Wormhole, at one
///         address for both directions: it checks signed messages as `TestWormhole` does, and
///         publishes messages as the real core does (an exact fee, one sequence counter per
///         caller, the same event). Pass its address wherever the real core's would go; on a
///         chain with Wormhole, pass the real core instead.
/// @dev Its guardians are test keys. Whoever holds one can sign any message this core accepts,
///      and nothing watches what it publishes: `SignPublishedMessage` signs those messages as a
///      test guardian, in the real guardians' place. The fee is fixed at deployment.
contract TestWormholeCore is TestWormhole, IWormholePublisher {
    /// @notice The Wormhole chain id this core stands in for (2 for Ethereum, 73 for Hydration).
    uint16 public immutable chainId;
    uint256 public immutable messageFee;
    mapping(address emitter => uint64) public nextSequence;

    constructor(
        address[] memory testGuardians,
        uint32 guardianSetIndex,
        uint16 wormholeChainId,
        uint256 fee
    )
        TestWormhole(testGuardians, guardianSetIndex)
    {
        chainId = wormholeChainId;
        messageFee = fee;
    }

    /// @notice The guardian set index this core's messages must name. Same function as the real core.
    function getCurrentGuardianSetIndex() external view returns (uint32) {
        return GUARDIAN_SET_INDEX;
    }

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
