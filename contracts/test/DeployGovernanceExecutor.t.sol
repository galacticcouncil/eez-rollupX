// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {RollupDeployment} from "./utils/RollupDeployment.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {ProxyAdmin} from "@openzeppelin/contracts/proxy/transparent/ProxyAdmin.sol";
import {DeployGovernanceExecutor, GovernanceDeployment} from "../script/DeployGovernanceExecutor.s.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

contract DeployGovernanceExecutorTest is Test {
    EEZ private eez;
    Rollup private manager;
    ProxyAdmin private admin;
    GovernanceDeployment.Config private config;
    DeployGovernanceExecutor private deployment;

    function setUp() external {
        eez = RollupDeployment.deployEEZ(address(0xCAFE), address(this));
        manager = RollupDeployment.deploy(address(eez), tx.origin, 1, new address[](0), new bytes32[](0));
        vm.prank(tx.origin);
        eez.registerRollup(address(manager), keccak256("genesis"));
        address committee = makeAddr("TC");
        vm.etch(committee, hex"00");
        bytes32 slot = bytes32(uint256(keccak256("eip1967.proxy.admin")) - 1);
        admin = ProxyAdmin(address(uint160(uint256(vm.load(address(manager), slot)))));
        config = GovernanceDeployment.Config(
            address(manager), address(admin), address(0xA11CE), keccak256("alpha"), committee, 1 days
        );
        deployment = new DeployGovernanceExecutor();
    }

    function testScriptHandsRegisteredManagerAndAdminToConfirmedExecutor() external {
        GovernanceExecutor executor = deployment.run(config);
        assertEq(manager.owner(), tx.origin);
        assertEq(admin.owner(), tx.origin);
        deployment.handoff(config, executor);
        assertEq(manager.owner(), address(executor));
        assertEq(admin.owner(), address(executor));
        assertEq(executor.EEZ_REGISTRY(), address(eez));
        assertEq(executor.ROLLUP_ID(), manager.rollupId());
        assertEq(executor.AUTHORITY_REGISTRY().authority(), config.authority);
        assertEq(executor.AUTHORITY_REGISTRY().technicalCommittee(), config.committee);
    }

    function testScriptRejectsWrongOwnerBeforeDeployment() external {
        vm.prank(tx.origin);
        manager.transferOwnership(address(0xBAD));
        vm.expectRevert("broadcast as current owner");
        deployment.run(config);
        assertEq(manager.owner(), address(0xBAD));
    }

    function testScriptRejectsUnregisteredManager() external {
        config.manager =
            address(RollupDeployment.deploy(address(eez), tx.origin, 1, new address[](0), new bytes32[](0)));
        vm.expectRevert("manager not registered");
        deployment.run(config);
    }

    function testHandoffRequiresPinnedAdmin() external {
        GovernanceExecutor executor = deployment.run(config);
        config.proxyAdmin = address(eez);
        vm.expectRevert("wrong manager ProxyAdmin");
        deployment.handoff(config, executor);
        assertEq(manager.owner(), tx.origin);
    }

    function testHandoffRequiresSameOwner() external {
        GovernanceExecutor executor = deployment.run(config);
        vm.prank(tx.origin);
        admin.transferOwnership(address(0xBAD));
        vm.expectRevert("broadcast as ProxyAdmin owner");
        deployment.handoff(config, executor);
        assertEq(manager.owner(), tx.origin);
    }

    function testNoHandoffToMissingExecutor() external {
        vm.expectRevert("executor missing");
        deployment.handoff(config, GovernanceExecutor(address(0xBAD)));
        assertEq(manager.owner(), tx.origin);
        assertEq(admin.owner(), tx.origin);
    }

    function testNoHandoffToDifferentRoles() external {
        GovernanceExecutor executor = deployment.run(config);
        config.authority = address(0xBAD);
        vm.expectRevert("wrong governance roles");
        deployment.handoff(config, executor);
        assertEq(manager.owner(), tx.origin);
        assertEq(admin.owner(), tx.origin);
    }
}
