// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {console} from "forge-std/Script.sol";
import {GovernanceDeployment} from "./DeployGovernanceExecutor.s.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";
import {RuntimeUpgrades} from "../src/governance/RuntimeUpgrades.sol";

/// @notice Deploy without transferring ownership. After confirmation and verification,
/// use DeployGovernanceExecutor.handoff with the same Config and --slow.
contract DeployRuntimeGovernance is GovernanceDeployment {
    struct Deployment {
        Config config;
        uint256 l2ChainId;
        bytes32 l2GenesisHash;
        uint64 l2GenesisTimestamp;
        uint64 blockSeconds;
        uint64 minNotice;
        uint64 cancelNotice;
        uint64 finalityBudget;
        RuntimeUpgrades.Release genesis;
    }

    function run(Deployment memory d) external returns (GovernanceExecutor executor, RuntimeUpgrades schedule) {
        require(d.finalityBudget != 0 && d.cancelNotice > d.finalityBudget, "insufficient finality margin");
        require(
            uint256(d.minNotice) > 2 * uint256(d.config.minDelay) + d.cancelNotice, "no cancellation response window"
        );
        vm.startBroadcast();
        executor = _deploy(d.config);
        schedule = new RuntimeUpgrades(
            executor,
            d.l2ChainId,
            d.l2GenesisHash,
            d.l2GenesisTimestamp,
            d.blockSeconds,
            d.minNotice,
            d.cancelNotice,
            d.genesis
        );
        vm.stopBroadcast();
        console.log("EXECUTION_SCHEDULE=%s", address(schedule));
    }
}
