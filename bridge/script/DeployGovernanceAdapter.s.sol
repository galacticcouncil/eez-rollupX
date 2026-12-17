// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {GovernanceAdapter} from "../src/GovernanceAdapter.sol";
import {IWormholeCoreViews, WormholeCores} from "./WormholeCores.sol";

/// @dev The L1 governance executor's and its authority registry's functions the script uses.
interface IGovernanceExecutorViews {
    function AUTHORITY_REGISTRY() external view returns (IAuthorityRegistry);
}

interface IAuthorityRegistry {
    function retiredDomain(bytes32 domain) external view returns (bool);
    function rotateAuthority(address nextAuthority, bytes32 nextDomain) external;
}

/// @title DeployGovernanceAdapter
/// @notice Deploys a `GovernanceAdapter` for the L1 governance executor at `executor`, on the
///         Wormhole core given: the real core, or a test network's stand-in from
///         `DeployTestWormholeCore`. The adapter keeps the core, the dispatcher and the executor
///         for good.
/// @dev `dispatcher` is Hydration's `GovernanceDispatcher`, the only emitter the adapter accepts:
///      `0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0`. A test network's stand-in guardian can sign
///      as that address too, so the same value rehearses mainnet. On a chain in `WormholeCores`
///      the script accepts only the real core there.
///
///      `executor` may not exist yet: pass its predicted address, then deploy the executor with
///      `GOVERNANCE_ADAPTER` as `authority` and `ADAPTER_SOURCE_DOMAIN` as `sourceDomain`. If it
///      exists, the adapter acts only after an operation of the executor's current authority
///      calls `AUTHORITY_REGISTRY` with `ROTATE_AUTHORITY_DATA` and is executed (GOVERNANCE.md,
///      "Deployment order"). The script then prints no call data if the registry has retired the
///      adapter's source domain, which it never accepts again.
///
///      Outputs: GOVERNANCE_ADAPTER=<addr>, ADAPTER_SOURCE_DOMAIN=<bytes32>, and for an existing
///      executor AUTHORITY_REGISTRY=<addr>, ROTATE_AUTHORITY_DATA=<hex>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployGovernanceAdapter.s.sol \
///          --sig "run(address,address,address)" $WORMHOLE $DISPATCHER $EXECUTOR \
///          --rpc-url $L1_RPC [--broadcast --private-key $PK]
contract DeployGovernanceAdapter is Script {
    /// @notice Hydration's `GovernanceDispatcher`, the only dispatcher accepted on a chain in
    ///         `WormholeCores`: the adapter schedules whatever its dispatcher publishes.
    address internal constant HYDRATION_DISPATCHER = 0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0;

    function run(address wormhole, address dispatcher, address executor) external {
        address realCore = WormholeCores.on(block.chainid);
        require(realCore == address(0) || wormhole == realCore, "not this chain's Wormhole core");
        require(wormhole.code.length > 0, "Wormhole address has no code");
        // Fails on a contract without guardian sets, such as the older `TestWormhole`. The
        // adapter's constructor checks `chainId()`.
        IWormholeCoreViews(wormhole).getCurrentGuardianSetIndex();
        require(dispatcher != address(0), "dispatcher missing");
        require(realCore == address(0) || dispatcher == HYDRATION_DISPATCHER, "not Hydration's GovernanceDispatcher");
        require(executor != address(0), "executor missing");

        vm.startBroadcast();
        GovernanceAdapter adapter = new GovernanceAdapter(wormhole, bytes32(uint256(uint160(dispatcher))), executor);
        vm.stopBroadcast();

        bytes32 domain = adapter.SOURCE_DOMAIN();
        console.log("GOVERNANCE_ADAPTER=%s", address(adapter));
        console.log("ADAPTER_SOURCE_DOMAIN=%s", vm.toString(domain));
        if (executor.code.length == 0) {
            console.log("No executor at %s yet: deploy it with this adapter as its authority", executor);
            return;
        }
        IAuthorityRegistry registry = IGovernanceExecutorViews(executor).AUTHORITY_REGISTRY();
        console.log("AUTHORITY_REGISTRY=%s", address(registry));
        if (registry.retiredDomain(domain)) {
            console.log("The registry retired this source domain: install the adapter with a fresh one");
            return;
        }
        bytes memory rotate = abi.encodeCall(IAuthorityRegistry.rotateAuthority, (address(adapter), domain));
        console.log("ROTATE_AUTHORITY_DATA=%s", vm.toString(rotate));
    }
}
