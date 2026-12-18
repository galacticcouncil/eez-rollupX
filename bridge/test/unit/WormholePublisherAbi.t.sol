// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";

import {IWormholePublisher, WORMHOLE_FINALIZED} from "../../src/interfaces/IWormholePublisher.sol";

/// @notice Pins `IWormholePublisher` to the deployed Wormhole core's ABI with literal values, so the
///         offline suite notices a change. The stand-in core implements the same interface and
///         would change with it; only the fork test checks against the real core.
contract WormholePublisherAbiTest is Test {
    /// @dev Values from Wormhole's `ethereum/contracts/interfaces/IWormhole.sol`.
    function test_interfaceMatchesTheDeployedCore() public pure {
        assertEq(IWormholePublisher.publishMessage.selector, bytes4(0xb19a437e));
        assertEq(IWormholePublisher.messageFee.selector, bytes4(0x1a90a219));
        assertEq(IWormholePublisher.nextSequence.selector, bytes4(0x4cf842b5));
        assertEq(IWormholePublisher.chainId.selector, bytes4(0x9a8a0592));
        assertEq(
            IWormholePublisher.LogMessagePublished.selector,
            bytes32(0x6eb224fb001ed210e379b335e35efe88672a8ce935d981a6896b27ffdf52a3b2)
        );
    }

    /// @dev 202 is "finalized" in Wormhole's `sdk/vaa/structs.go`; 200 and 201 let the guardians
    ///      sign before the Ethereum block is final.
    function test_sendersAskForFinalized() public pure {
        assertEq(WORMHOLE_FINALIZED, 202);
    }
}
