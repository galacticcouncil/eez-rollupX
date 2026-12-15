// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {EEZProxy} from "eez-core-protocol/src/proxy/EEZProxy.sol";
import {TransparentUpgradeableProxy} from "@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol";
import {ECDSAProofSystem} from "../src/ECDSAProofSystem.sol";
import {AuthorityRegistry} from "../src/governance/AuthorityRegistry.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

/// @notice Local simulation only: no RPC, funded keys, broadcast, or public deployment.
contract RehearseGovernance is Script {
    address private constant BOOTSTRAP = address(0xA11CE);
    address private constant NATIVE = address(0xB0B);
    bytes32 private constant SOURCE = keccak256("alpha bootstrap");
    uint64 private constant DELAY = 1 days;

    function run() external {
        address committee = address(0xC011);
        vm.etch(committee, hex"00");
        EEZ eez = EEZ(address(new EEZProxy(address(new EEZ(address(0xCAFE))), BOOTSTRAP)));
        ECDSAProofSystem proofSystem = new ECDSAProofSystem(address(0x51));
        address[] memory systems = new address[](1);
        systems[0] = address(proofSystem);
        bytes32[] memory keys = new bytes32[](1);
        keys[0] = bytes32(uint256(0x51));
        Rollup manager = Rollup(
            address(
                new TransparentUpgradeableProxy(
                    address(new Rollup(address(eez))),
                    BOOTSTRAP,
                    abi.encodeCall(Rollup.initialize, (BOOTSTRAP, 1, systems, keys))
                )
            )
        );
        vm.prank(BOOTSTRAP);
        uint64 rollupId = eez.registerRollup(address(manager), keccak256("initial root"));
        GovernanceExecutor executor =
            new GovernanceExecutor(address(eez), rollupId, BOOTSTRAP, SOURCE, committee, DELAY);
        vm.prank(BOOTSTRAP);
        manager.transferOwnership(address(executor));
        require(manager.owner() == address(executor), "handoff failed");

        bytes32 nextKey = keccak256("rehearsal version two");
        bytes memory data = abi.encodeCall(manager.updateVerificationKey, (address(proofSystem), nextKey));
        GovernanceExecutor.Operation memory op = _operation(executor, 1, address(manager), data);
        vm.prank(BOOTSTRAP);
        executor.schedule(op, data);
        require(manager.verificationKey(address(proofSystem)) == keys[0], "executed before delay");
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, data);
        require(manager.verificationKey(address(proofSystem)) == nextKey, "key update failed");

        // One queued epoch-1 operation must become unexecutable at rotation.
        data = abi.encodeCall(manager.setThreshold, (2));
        GovernanceExecutor.Operation memory stale = _operation(executor, 2, address(manager), data);
        vm.prank(BOOTSTRAP);
        executor.schedule(stale, data);
        AuthorityRegistry registry = executor.AUTHORITY_REGISTRY();
        bytes memory rotation = abi.encodeCall(registry.rotateAuthority, (NATIVE, keccak256("native governance")));
        op = _operation(executor, 3, address(registry), rotation);
        vm.prank(BOOTSTRAP);
        executor.schedule(op, rotation);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, rotation);
        require(registry.epoch() == 2 && registry.authority() == NATIVE, "cutover failed");
        (bool success, bytes memory reason) = address(executor).call(abi.encodeCall(executor.execute, (stale, data)));
        require(!success && bytes4(reason) == GovernanceExecutor.WrongAuthority.selector, "stale operation accepted");

        op = _operation(executor, 1, address(manager), data);
        vm.prank(NATIVE);
        executor.schedule(op, data);
        vm.prank(committee);
        executor.execute(op, data);
        require(manager.threshold() == 2, "committee fast-track failed");

        data = abi.encodeCall(manager.setThreshold, (1));
        op = _operation(executor, 1, address(manager), data);
        op.origin = GovernanceExecutor.Origin.Committee;
        vm.prank(committee);
        executor.schedule(op, data);
        vm.prank(NATIVE);
        executor.cancel(op);
        op.nonce = 2;
        vm.prank(committee);
        executor.schedule(op, data);
        vm.warp(block.timestamp + 30 days);
        executor.execute(op, data);
        require(manager.threshold() == 1, "committee recovery failed");
        console.log("PASS: TC fast-track, governance veto, 30-day recovery");
        console.log("PASS: handoff, delayed manager change, authority cutover, stale rejection");
        console.log("GOVERNANCE_EXECUTOR=%s", address(executor));
        console.log("AUTHORITY_REGISTRY=%s", address(registry));
    }

    function _operation(
        GovernanceExecutor executor,
        uint64 nonce,
        address target,
        bytes memory data
    )
        private
        view
        returns (GovernanceExecutor.Operation memory)
    {
        AuthorityRegistry registry = executor.AUTHORITY_REGISTRY();
        return GovernanceExecutor.Operation({
            authorityEpoch: registry.epoch(),
            nonce: nonce,
            sourceDomain: registry.sourceDomain(),
            target: target,
            calldataHash: keccak256(data),
            origin: GovernanceExecutor.Origin.Governance
        });
    }
}
