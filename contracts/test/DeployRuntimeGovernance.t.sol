// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {RollupDeployment} from "./utils/RollupDeployment.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {DeployRuntimeGovernance} from "../script/DeployRuntimeGovernance.s.sol";
import {GovernanceDeployment, DeployGovernanceExecutor} from "../script/DeployGovernanceExecutor.s.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";
import {ExecutionUpgradeSchedule} from "../src/governance/ExecutionUpgradeSchedule.sol";

contract DeployRuntimeGovernanceTest is Test {
    function _config(address owner) private returns (DeployRuntimeGovernance.Deployment memory d) {
        EEZ eez = RollupDeployment.deployEEZ(address(0xCAFE), address(this));
        Rollup manager = RollupDeployment.deploy(address(eez), owner, 1, new address[](0), new bytes32[](0));
        vm.prank(owner);
        eez.registerRollup(address(manager), keccak256("genesis state"));
        address committee = makeAddr("TC");
        vm.etch(committee, hex"00");
        bytes32 slot = bytes32(uint256(keccak256("eip1967.proxy.admin")) - 1);
        address admin = address(uint160(uint256(vm.load(address(manager), slot))));
        d = DeployRuntimeGovernance.Deployment({
            config: GovernanceDeployment.Config(
                address(manager), admin, address(0xA11CE), keccak256("bootstrap"), committee, 400
            ),
            finalityBudget: 100,
            l2ChainId: 31338,
            l2GenesisHash: keccak256("genesis header"),
            l2GenesisTimestamp: uint64(block.timestamp),
            blockSeconds: 2,
            minNotice: 1_001,
            cancelNotice: 200,
            genesis: ExecutionUpgradeSchedule.Release(
                0, keccak256("manifest"), keccak256("node"), keccak256("guest"), bytes32(0)
            )
        });
    }

    function testDeploysAndHandsOffOnlyAfterScheduleExists() external {
        DeployRuntimeGovernance.Deployment memory d = _config(tx.origin);
        (GovernanceExecutor executor, ExecutionUpgradeSchedule schedule) = new DeployRuntimeGovernance().run(d);
        assertEq(Rollup(d.config.manager).owner(), tx.origin);
        new DeployGovernanceExecutor().handoff(d.config, executor);
        assertEq(Rollup(d.config.manager).owner(), address(executor));
        assertEq(address(schedule.CONTROLLER()), address(executor));
        assertEq(schedule.L2_GENESIS_HASH(), d.l2GenesisHash);
        assertEq(schedule.L2_GENESIS_TIMESTAMP(), d.l2GenesisTimestamp);
        assertEq(schedule.releaseAt(0).runtimeVersion, 0);
    }

    function testRejectsWrongOwnerWithoutHandoff() external {
        DeployRuntimeGovernance.Deployment memory d = _config(address(0xBAD));
        DeployRuntimeGovernance script = new DeployRuntimeGovernance();
        vm.expectRevert("broadcast as current owner");
        script.run(d);
        assertEq(Rollup(d.config.manager).owner(), address(0xBAD));
    }

    function testRejectsInsufficientFinalityMargin() external {
        DeployRuntimeGovernance.Deployment memory d = _config(tx.origin);
        DeployRuntimeGovernance script = new DeployRuntimeGovernance();
        d.finalityBudget = d.cancelNotice;
        vm.expectRevert("insufficient finality margin");
        script.run(d);
        d.finalityBudget = 0;
        vm.expectRevert("insufficient finality margin");
        script.run(d);
        assertEq(Rollup(d.config.manager).owner(), tx.origin);
    }

    function testRejectsUnsafeNoticeMargins() external {
        DeployRuntimeGovernance.Deployment memory d = _config(tx.origin);
        d.minNotice = 2 * d.config.minDelay + d.cancelNotice;
        DeployRuntimeGovernance script = new DeployRuntimeGovernance();
        vm.expectRevert("no cancellation response window");
        script.run(d);
        assertEq(Rollup(d.config.manager).owner(), tx.origin);
    }
}
