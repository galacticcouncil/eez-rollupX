// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {RollupDeployment} from "./utils/RollupDeployment.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {DeployGovernanceExecutor} from "../script/DeployGovernanceExecutor.s.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

contract DeployGovernanceExecutorTest is Test {
    function testScriptHandsRegisteredManagerToExecutor() external {
        // startBroadcast() uses the transaction origin when no signer is supplied.
        (EEZ eez, Rollup manager) = _manager(tx.origin);
        vm.prank(tx.origin);
        uint64 rollupId = eez.registerRollup(address(manager), keccak256("genesis"));
        DeployGovernanceExecutor deployment = new DeployGovernanceExecutor();
        GovernanceExecutor executor = deployment.run(address(manager), address(0xA11CE), keccak256("alpha"), 1 days);
        assertEq(manager.owner(), address(executor));
        assertEq(executor.EEZ_REGISTRY(), address(eez));
        assertEq(executor.ROLLUP_ID(), rollupId);
        assertEq(executor.AUTHORITY_REGISTRY().authority(), address(0xA11CE));
    }

    function testScriptRejectsWrongOwnerBeforeDeployment() external {
        (EEZ eez, Rollup manager) = _manager(address(0xBAD));
        vm.prank(address(0xBAD));
        eez.registerRollup(address(manager), keccak256("genesis"));
        DeployGovernanceExecutor deployment = new DeployGovernanceExecutor();
        vm.expectRevert("broadcast as current owner");
        deployment.run(address(manager), address(0xA11CE), keccak256("alpha"), 1 days);
        assertEq(manager.owner(), address(0xBAD));
    }

    function testScriptRejectsUnregisteredManager() external {
        (, Rollup manager) = _manager(tx.origin);
        DeployGovernanceExecutor deployment = new DeployGovernanceExecutor();
        vm.expectRevert("manager not registered");
        deployment.run(address(manager), address(0xA11CE), keccak256("alpha"), 1 days);
    }

    function _manager(address owner) private returns (EEZ eez, Rollup manager) {
        eez = RollupDeployment.deployEEZ(address(0xCAFE), address(this));
        manager = RollupDeployment.deploy(address(eez), owner, 1, new address[](0), new bytes32[](0));
    }
}
