// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {ProxyAdmin} from "@openzeppelin/contracts/proxy/transparent/ProxyAdmin.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

/// @dev Shared preflight for the two opt-in governance deployment scripts.
abstract contract GovernanceDeployment is Script {
    bytes32 private constant ADMIN_SLOT = bytes32(uint256(keccak256("eip1967.proxy.admin")) - 1);

    struct Config {
        address manager;
        address proxyAdmin;
        address authority;
        bytes32 sourceDomain;
        address committee;
        uint64 minDelay;
    }

    /// @dev Call inside the broadcast context so both ownership checks use the actual signer.
    function _checkOwners(Config memory c) internal view returns (Rollup manager) {
        manager = Rollup(c.manager);
        uint64 rollupId = manager.rollupId();
        require(rollupId != 0, "manager not registered");
        (address registeredManager,,) = EEZ(payable(manager.EEZContract())).rollups(rollupId);
        require(registeredManager == c.manager, "wrong registered manager");
        (, address broadcaster,) = vm.readCallers();
        require(manager.owner() == broadcaster, "broadcast as current owner");
        require(
            c.proxyAdmin != address(0) && address(uint160(uint256(vm.load(c.manager, ADMIN_SLOT)))) == c.proxyAdmin,
            "wrong manager ProxyAdmin"
        );
        require(ProxyAdmin(c.proxyAdmin).owner() == broadcaster, "broadcast as ProxyAdmin owner");
    }

    function _deploy(Config memory c) internal returns (GovernanceExecutor executor) {
        Rollup manager = _checkOwners(c);
        executor = new GovernanceExecutor(
            manager.EEZContract(), manager.rollupId(), c.authority, c.sourceDomain, c.committee, c.minDelay
        );
        console.log("GOVERNANCE_EXECUTOR=%s", address(executor));
        console.log("AUTHORITY_REGISTRY=%s", address(executor.AUTHORITY_REGISTRY()));
    }
}

/// @notice Deploy first, verify the confirmed deployment, then invoke handoff separately.
/// @dev Use --slow and reserve the owner account for both broadcasts.
contract DeployGovernanceExecutor is GovernanceDeployment {
    function run(Config memory c) external returns (GovernanceExecutor executor) {
        vm.startBroadcast();
        executor = _deploy(c);
        vm.stopBroadcast();
    }

    function handoff(Config memory c, GovernanceExecutor executor) external {
        vm.startBroadcast();
        Rollup manager = _checkOwners(c);
        require(address(executor).code.length != 0, "executor missing");
        require(
            executor.EEZ_REGISTRY() == manager.EEZContract() && executor.ROLLUP_ID() == manager.rollupId()
                && executor.MIN_DELAY() == c.minDelay,
            "wrong executor"
        );
        require(
            executor.AUTHORITY_REGISTRY().authority() == c.authority
                && executor.AUTHORITY_REGISTRY().sourceDomain() == c.sourceDomain
                && executor.AUTHORITY_REGISTRY().technicalCommittee() == c.committee
                && executor.AUTHORITY_REGISTRY().epoch() == 1,
            "wrong governance roles"
        );
        manager.transferOwnership(address(executor));
        ProxyAdmin(c.proxyAdmin).transferOwnership(address(executor));
        vm.stopBroadcast();
        require(
            manager.owner() == address(executor) && ProxyAdmin(c.proxyAdmin).owner() == address(executor),
            "ownership handoff failed"
        );
    }
}
