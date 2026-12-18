// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {TestWormholeCore} from "../test/mocks/TestWormholeCore.sol";
import {WormholeCores} from "./WormholeCores.sol";

/// @title DeployTestWormholeCore
/// @notice Test networks only. Deploys a stand-in Wormhole core that trusts one test guardian and
///         publishes messages, for a chain without Wormhole. On a chain with Wormhole, skip this
///         script and pass the real core's address to the other scripts.
/// @dev Refuses the chains in `WormholeCores`. `wormholeChainId` is the chain it stands in for:
///      2 on the L1 (Ethereum), 73 for a Hydration test chain. Guardian set index 0, no fee.
///
///      Outputs: TEST_WORMHOLE_CORE=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployTestWormholeCore.s.sol \
///          --sig "run(uint16,address)" $WORMHOLE_CHAIN_ID $TEST_GUARDIAN \
///          --rpc-url $RPC [--broadcast --private-key $PK]
contract DeployTestWormholeCore is Script {
    function run(uint16 wormholeChainId, address testGuardian) external {
        require(WormholeCores.on(block.chainid) == address(0), "this chain has a real Wormhole core: use it");
        require(wormholeChainId != 0, "Wormhole chain id missing");
        require(testGuardian != address(0), "test guardian missing");

        address[] memory guardians = new address[](1);
        guardians[0] = testGuardian;

        vm.startBroadcast();
        TestWormholeCore core = new TestWormholeCore(guardians, 0, wormholeChainId, 0);
        vm.stopBroadcast();

        console.log("TEST_WORMHOLE_CORE=%s", address(core));
    }
}
