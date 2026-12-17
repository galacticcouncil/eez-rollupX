// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {RollupDeployment} from "./utils/RollupDeployment.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {ProxyAdmin} from "@openzeppelin/contracts/proxy/transparent/ProxyAdmin.sol";
import {ITransparentUpgradeableProxy} from "@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

contract GovernanceProxyIntegrationTest is Test {
    bytes32 private constant ADMIN_SLOT = bytes32(uint256(keccak256("eip1967.proxy.admin")) - 1);
    bytes32 private constant IMPL_SLOT = bytes32(uint256(keccak256("eip1967.proxy.implementation")) - 1);
    address private committee;
    address private constant AUTHORITY = address(0xA11CE);
    bytes32 private constant SOURCE = keccak256("bootstrap");

    function testOperationalHandoffDoesNotTransferProxyAdmin() external {
        (Rollup manager, GovernanceExecutor executor, ProxyAdmin admin) = _deploy();
        assertEq(manager.owner(), address(executor));
        assertEq(admin.owner(), address(this));
        assertNotEq(admin.owner(), address(executor));
    }

    function testExplicitAdminHandoffUsesGovernanceQueueForImplementationChange() external {
        (Rollup manager, GovernanceExecutor executor, ProxyAdmin admin) = _deploy();
        admin.transferOwnership(address(executor));
        Rollup implementation = new Rollup(manager.EEZContract());
        bytes memory data = abi.encodeCall(
            ProxyAdmin.upgradeAndCall,
            (ITransparentUpgradeableProxy(address(manager)), address(implementation), bytes(""))
        );
        GovernanceExecutor.Operation memory op = GovernanceExecutor.Operation({
            authorityEpoch: 1,
            nonce: 1,
            sourceDomain: SOURCE,
            target: address(admin),
            calldataHash: keccak256(data),
            origin: GovernanceExecutor.Origin.Governance
        });
        vm.prank(AUTHORITY);
        executor.schedule(op, data);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.warp(block.timestamp + 100);
        executor.execute(op, data);
        assertEq(address(uint160(uint256(vm.load(address(manager), IMPL_SLOT)))), address(implementation));
        assertEq(manager.owner(), address(executor));
        assertEq(manager.rollupId(), executor.ROLLUP_ID());
    }

    function _deploy() private returns (Rollup manager, GovernanceExecutor executor, ProxyAdmin admin) {
        committee = address(0xC011);
        vm.etch(committee, hex"00");
        EEZ eez = RollupDeployment.deployEEZ(address(0xCAFE), address(this));
        manager = RollupDeployment.deploy(address(eez), address(this), 1, new address[](0), new bytes32[](0));
        uint64 id = eez.registerRollup(address(manager), keccak256("genesis"));
        executor = new GovernanceExecutor(address(eez), id, AUTHORITY, SOURCE, committee, 100);
        admin = ProxyAdmin(address(uint160(uint256(vm.load(address(manager), ADMIN_SLOT)))));
        manager.transferOwnership(address(executor));
    }
}
