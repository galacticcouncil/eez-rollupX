// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {L1Inbox} from "../src/L1Inbox.sol";
import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";
import {TestWormhole} from "../test/mocks/TestWormhole.sol";

/// @title DeployMessageInboxL1
/// @notice Test networks only. Deploys a stand-in Wormhole core that trusts one test guardian,
///         and an `L1Inbox` that verifies messages with it.
/// @dev Whoever holds the test guardian's key can sign "Hydration" messages this inbox accepts,
///      so these two contracts must never be used where real messages matter. The script refuses
///      Ethereum mainnet. The guardian set index is 0; sign with `SignTestMessage`.
///
///      Outputs: TEST_WORMHOLE=<addr>, L1_INBOX=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployMessageInboxL1.s.sol \
///          --sig "run(address,uint64,uint256,address)" $EEZ_L1 $L2_ROLLUP_ID $L2_CHAIN_ID $TEST_GUARDIAN \
///          --rpc-url $L1_RPC [--broadcast --private-key $PK]
contract DeployMessageInboxL1 is Script {
    function run(address eez, uint64 l2RollupId, uint256 l2ChainId, address testGuardian) external {
        require(block.chainid != 1, "stand-in Wormhole: not for Ethereum mainnet");
        require(eez.code.length > 0, "EEZ address has no code");
        require(testGuardian != address(0), "test guardian missing");
        // Fails if `eez` is not an EEZ manager with the proxy registry the inbox calls.
        IProxyRegistry(eez).computeCrossChainProxyAddress(address(1), l2RollupId);

        address[] memory guardians = new address[](1);
        guardians[0] = testGuardian;

        vm.startBroadcast();
        TestWormhole wormhole = new TestWormhole(guardians, 0);
        L1Inbox inbox = new L1Inbox(address(wormhole), eez, l2RollupId, l2ChainId);
        vm.stopBroadcast();

        console.log("TEST_WORMHOLE=%s", address(wormhole));
        console.log("L1_INBOX=%s", address(inbox));
    }
}
