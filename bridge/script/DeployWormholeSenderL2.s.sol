// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";
import {WormholeSender} from "../test/mocks/WormholeSender.sol";

/// @title DeployWormholeSenderL2
/// @notice Test networks only. Deploys the demo `WormholeSender` on the L2, which publishes
///         messages on the L1's Wormhole core: the real core, or a test network's stand-in from
///         `DeployTestWormholeCore`. The sender keeps that core for good; moving to another core
///         means a new sender, and so a new emitter.
/// @dev The messages' emitter is the sender's EEZ proxy on the L1, which only the L1 registry can
///      compute: `computeCrossChainProxyAddress(WORMHOLE_SENDER, <L2 rollup id>)` on it.
///
///      Outputs: WORMHOLE_SENDER=<addr>, WORMHOLE_PROXY_ON_L2=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployWormholeSenderL2.s.sol \
///          --sig "run(address,address)" $EEZ_L2 $WORMHOLE \
///          --rpc-url $L2_RPC [--broadcast --private-key $PK]
contract DeployWormholeSenderL2 is Script {
    /// @dev EEZ's rollup ID for Ethereum.
    uint64 internal constant L1_ROLLUP_ID = 0;

    function run(address eezL2, address wormholeOnL1) external {
        require(eezL2.code.length > 0, "EEZL2 address has no code");
        require(wormholeOnL1 != address(0), "Wormhole address missing");

        vm.startBroadcast();
        WormholeSender sender = new WormholeSender(eezL2, wormholeOnL1);
        vm.stopBroadcast();

        address coreProxy = IProxyRegistry(eezL2).computeCrossChainProxyAddress(wormholeOnL1, L1_ROLLUP_ID);
        require(address(sender.WORMHOLE()) == coreProxy, "unexpected Wormhole proxy");
        console.log("WORMHOLE_SENDER=%s", address(sender));
        console.log("WORMHOLE_PROXY_ON_L2=%s", coreProxy);
    }
}
