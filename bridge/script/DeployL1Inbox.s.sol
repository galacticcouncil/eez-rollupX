// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {L1Inbox} from "../src/L1Inbox.sol";
import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";
import {WormholeCores} from "./WormholeCores.sol";

/// @title DeployL1Inbox
/// @notice Deploys an `L1Inbox` on the Wormhole core given: the real core, or a test network's
///         stand-in from `DeployTestWormholeCore`. The inbox keeps that core for good; moving to
///         another core means a new inbox, and L2 apps built for the old one must be redeployed.
/// @dev On a chain in `WormholeCores` it accepts only the real core there.
///
///      Outputs: L1_INBOX=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployL1Inbox.s.sol \
///          --sig "run(address,address,uint64,uint256)" $WORMHOLE $EEZ_L1 $L2_ROLLUP_ID $L2_CHAIN_ID \
///          --rpc-url $L1_RPC [--broadcast --private-key $PK]
contract DeployL1Inbox is Script {
    function run(address wormhole, address eez, uint64 l2RollupId, uint256 l2ChainId) external {
        address realCore = WormholeCores.on(block.chainid);
        require(realCore == address(0) || wormhole == realCore, "not this chain's Wormhole core");
        require(wormhole.code.length > 0, "Wormhole address has no code");
        require(eez.code.length > 0, "EEZ address has no code");
        // Fails if `eez` is not an EEZ manager with the proxy registry the inbox calls.
        IProxyRegistry(eez).computeCrossChainProxyAddress(address(1), l2RollupId);

        vm.startBroadcast();
        L1Inbox inbox = new L1Inbox(wormhole, eez, l2RollupId, l2ChainId);
        vm.stopBroadcast();

        console.log("L1_INBOX=%s", address(inbox));
    }
}
