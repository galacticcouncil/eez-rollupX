// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {L1Inbox} from "../src/L1Inbox.sol";
import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";
import {IWormholePublisher} from "../src/interfaces/IWormholePublisher.sol";
import {IWormholeCoreViews, WormholeCores} from "./WormholeCores.sol";

/// @dev The EEZ registry's public `rollups` getter.
interface IEEZRollups {
    function rollups(uint64 rollupId) external view returns (address rollupContract, bytes32 root, uint256 etherBalance);
}

/// @title DeployL1Inbox
/// @notice Deploys an `L1Inbox` on the Wormhole core given: the real core, or a test network's
///         stand-in from `DeployTestWormholeCore`. The inbox keeps that core for good; moving to
///         another core means a new inbox, and L2 apps built for the old one must be redeployed.
/// @dev On a chain in `WormholeCores` it accepts only the real core there. On every chain it
///      requires `wormhole` to answer `chainId()` and `getCurrentGuardianSetIndex()`, as the real
///      core and `TestWormholeCore` do (the older `TestWormhole` does not), and the rollup to be
///      registered on `eez`.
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
        require(_answersLikeACore(wormhole), "not a Wormhole core");
        require(eez.code.length > 0, "EEZ address has no code");
        // Fails if `eez` is not an EEZ manager with the proxy registry the inbox calls.
        IProxyRegistry(eez).computeCrossChainProxyAddress(address(1), l2RollupId);
        (address rollupContract,,) = IEEZRollups(eez).rollups(l2RollupId);
        require(rollupContract != address(0), "rollup not registered on this EEZ registry");

        vm.startBroadcast();
        L1Inbox inbox = new L1Inbox(wormhole, eez, l2RollupId, l2ChainId);
        vm.stopBroadcast();

        console.log("L1_INBOX=%s", address(inbox));
    }

    function _answersLikeACore(address wormhole) internal view returns (bool) {
        try IWormholePublisher(wormhole).chainId() returns (uint16 chainId) {
            if (chainId == 0) return false;
        } catch {
            return false;
        }
        try IWormholeCoreViews(wormhole).getCurrentGuardianSetIndex() returns (uint32) {
            return true;
        } catch {
            return false;
        }
    }
}
