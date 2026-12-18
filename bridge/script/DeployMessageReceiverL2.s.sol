// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {IProxyRegistry} from "../src/interfaces/IProxyRegistry.sol";
import {RecordingReceiver} from "../test/mocks/RecordingReceiver.sol";

/// @title DeployMessageReceiverL2
/// @notice Test networks only. Deploys a demo L2 app that records each message it receives from
///         `l1Inbox`. Anyone can switch it to refuse messages (`setRefusing`), to test retries.
/// @dev Also creates the inbox's proxy on the L2, the only caller the app accepts, if it does not
///      exist yet. The proxy must exist before the first relay: the current Composer simulates the
///      L2 delivery with the proxy's address as the caller but does not create the proxy, so the app
///      would reject that simulated call (`NotFromL1Inbox`) and the relay would fail to estimate.
///      Anyone can create the proxy, and each L2 needs it only once.
///
///      Outputs: DEMO_RECEIVER=<addr>, L1_INBOX_PROXY_ON_L2=<addr>
///
///      Call shape, from `bridge/`:
///        forge script script/DeployMessageReceiverL2.s.sol \
///          --sig "run(address,address)" $EEZ_L2 $L1_INBOX \
///          --rpc-url $L2_RPC [--broadcast --private-key $PK]
contract DeployMessageReceiverL2 is Script {
    /// @dev EEZ's rollup ID for Ethereum.
    uint64 internal constant L1_ROLLUP_ID = 0;

    function run(address eezL2, address l1Inbox) external {
        require(eezL2.code.length > 0, "EEZL2 address has no code");
        require(l1Inbox != address(0), "L1 inbox missing");
        IProxyRegistry registry = IProxyRegistry(eezL2);
        address inboxProxy = registry.computeCrossChainProxyAddress(l1Inbox, L1_ROLLUP_ID);
        (bool proxyExisted,,) = registry.authorizedProxies(inboxProxy);

        vm.startBroadcast();
        if (!proxyExisted) registry.getOrCreateCrossChainProxy(l1Inbox, L1_ROLLUP_ID);
        RecordingReceiver app = new RecordingReceiver(eezL2, l1Inbox);
        vm.stopBroadcast();

        (bool isProxy, address original, uint64 originalRollupId) = registry.authorizedProxies(inboxProxy);
        require(isProxy && original == l1Inbox && originalRollupId == L1_ROLLUP_ID, "inbox proxy not registered");

        console.log("DEMO_RECEIVER=%s", address(app));
        console.log("L1_INBOX_PROXY_ON_L2=%s", inboxProxy);
        console.log(proxyExisted ? "The inbox proxy already existed" : "Created the inbox proxy");
    }
}
