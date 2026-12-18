// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {L2GovernanceExecutor} from "../src/L2GovernanceExecutor.sol";
import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";

/// @title DeployL2GovernanceExecutor
/// @notice Deploys an `L2GovernanceExecutor` that runs operations from the L1 governance executor
///         at `l1GovernanceExecutor`, and creates that executor's proxy on the L2 if it does not
///         exist yet. The L2 executor keeps that L1 executor for good; a new L1 executor means a
///         new L2 executor, and the contracts it owns must be handed over again.
/// @dev The proxy must exist before the first delivery: the current Composer simulates the L2
///      delivery with the proxy's address as the caller but does not create the proxy, so the L2
///      executor would reject that simulated call (`NotFromL1Governance`). Anyone can create the
///      proxy, and each L2 needs it only once.
///      Running on the L2, the script cannot check `l1GovernanceExecutor`, and with a wrong
///      address no operation can ever reach the L2 executor. Check it on the L1 first:
///      `cast call --rpc-url $L1_RPC $EXECUTOR "AUTHORITY_REGISTRY()(address)"` returns its
///      authority registry.
///      The current L1 executor has no safe way to deliver (GOVERNANCE.md, "Do not deliver through
///      the current executor's `execute`").
///
///      Outputs: L2_GOVERNANCE_EXECUTOR=<addr>, L1_EXECUTOR_PROXY_ON_L2=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployL2GovernanceExecutor.s.sol \
///          --sig "run(address,address)" $EEZ_L2 $EXECUTOR \
///          --rpc-url $L2_RPC [--broadcast --private-key $PK]
contract DeployL2GovernanceExecutor is Script {
    /// @dev EEZ's rollup ID for Ethereum.
    uint64 internal constant L1_ROLLUP_ID = 0;

    function run(address eezL2, address l1GovernanceExecutor) external {
        require(eezL2.code.length > 0, "EEZL2 address has no code");
        require(l1GovernanceExecutor != address(0), "L1 governance executor missing");
        IProxyRegistry registry = IProxyRegistry(eezL2);
        address executorProxy = registry.computeCrossChainProxyAddress(l1GovernanceExecutor, L1_ROLLUP_ID);
        (bool proxyExisted,,) = registry.authorizedProxies(executorProxy);

        vm.startBroadcast();
        if (!proxyExisted) registry.getOrCreateCrossChainProxy(l1GovernanceExecutor, L1_ROLLUP_ID);
        L2GovernanceExecutor l2Executor = new L2GovernanceExecutor(eezL2, l1GovernanceExecutor);
        vm.stopBroadcast();

        (bool isProxy, address original, uint64 originalRollupId) = registry.authorizedProxies(executorProxy);
        require(
            isProxy && original == l1GovernanceExecutor && originalRollupId == L1_ROLLUP_ID,
            "executor proxy not registered"
        );

        console.log("L2_GOVERNANCE_EXECUTOR=%s", address(l2Executor));
        console.log("L1_EXECUTOR_PROXY_ON_L2=%s", executorProxy);
        console.log(proxyExisted ? "The executor proxy already existed" : "Created the executor proxy");
    }
}
