// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Vm} from "forge-std/Vm.sol";

import {IWormholePublisher, WORMHOLE_FINALIZED} from "../../src/interfaces/IWormholePublisher.sol";
import {TestWormholePublisher} from "../mocks/TestWormholePublisher.sol";
import {WormholeSender} from "../mocks/WormholeSender.sol";
import {BridgeIntegrationBase} from "./BridgeIntegrationBase.sol";

/// @notice An L2 contract publishes a Wormhole message on Ethereum through EEZ, with no bridge
///         contract on Ethereum: it calls the core's EEZ proxy on the L2, and EEZ runs the call on
///         Ethereum from the L2 contract's own EEZ proxy, which becomes the emitter. Here the core is
///         a stand-in; `MessageToWormholeForkTest` runs the same tests against the real core.
contract MessageToWormholeTest is BridgeIntegrationBase {
    uint32 internal constant NONCE = 7;

    IWormholePublisher internal wormhole;

    function setUp() public virtual override {
        super.setUp();
        wormhole = IWormholePublisher(_deployWormhole());
    }

    function _deployWormhole() internal virtual returns (address) {
        return address(new TestWormholePublisher());
    }

    /// @dev The whole path: the Composer loads the entry on the L2, the sender sees the predicted
    ///      sequence, then the post runs the call on Ethereum and the core really returns it.
    ///      Unless the core returns exactly `abi.encode(sequence)`, EEZ skips the entry
    ///      (`RollingHashMismatch`), and as the post's only entry that makes `_executeOnL1` revert
    ///      with `AllImmediateL2TxsFailed`, so the prediction is checked too.
    function test_send_publishesOnEthereumFromTheSendersEEZProxy() public {
        WormholeSender sender = new WormholeSender(address(managerL2), address(wormhole));
        address emitter = rollups.computeCrossChainProxyAddress(address(sender), L2_ROLLUP_ID);
        bytes memory payload = bytes("hello from the L2");

        uint64 sequence = _send(sender, payload);

        assertEq(sequence, 0);
        assertEq(wormhole.nextSequence(emitter), 1);
        (bool isProxy, address original, uint64 rollupId) = rollups.authorizedProxies(emitter);
        assertTrue(isProxy);
        assertEq(original, address(sender));
        assertEq(rollupId, L2_ROLLUP_ID);
    }

    /// @dev A second message continues the emitter's sequence; another L2 contract gets its own
    ///      emitter, so a receiver can tell the senders apart.
    function test_send_eachL2ContractHasItsOwnEmitterAndSequence() public {
        WormholeSender first = new WormholeSender(address(managerL2), address(wormhole));
        WormholeSender second = new WormholeSender(address(managerL2), address(wormhole));
        assertEq(address(first.WORMHOLE()), address(second.WORMHOLE()));

        assertEq(_send(first, "one"), 0);
        assertEq(_send(first, "two"), 1);
        assertEq(_send(second, "three"), 0);

        address firstEmitter = rollups.computeCrossChainProxyAddress(address(first), L2_ROLLUP_ID);
        address secondEmitter = rollups.computeCrossChainProxyAddress(address(second), L2_ROLLUP_ID);
        assertTrue(firstEmitter != secondEmitter);
        assertEq(wormhole.nextSequence(firstEmitter), 2);
        assertEq(wormhole.nextSequence(secondEmitter), 1);
    }

    /// @dev Runs one send through both chains and checks the core's event: emitted by the core,
    ///      with the sender's EEZ proxy as the emitter and the payload unchanged.
    function _send(WormholeSender sender, bytes memory payload) internal returns (uint64 sequence) {
        address emitter = rollups.computeCrossChainProxyAddress(address(sender), L2_ROLLUP_ID);
        uint64 expected = wormhole.nextSequence(emitter);
        bytes memory call = abi.encodeCall(IWormholePublisher.publishMessage, (NONCE, payload, WORMHOLE_FINALIZED));
        bytes32 outgoing = _l2ToL1Hash(address(sender), address(wormhole), call);
        bytes memory returned = abi.encode(expected);

        _loadL2Entry(outgoing, returned);
        sequence = sender.send(NONCE, payload);
        assertEq(sequence, expected);

        vm.recordLogs();
        _executeOnL1(address(sender), address(wormhole), call, true, returned, outgoing);
        _assertPublished(vm.getRecordedLogs(), emitter, expected, payload);
    }

    function _assertPublished(
        Vm.Log[] memory logs,
        address emitter,
        uint64 sequence,
        bytes memory payload
    )
        internal
        view
    {
        bytes32 topic = IWormholePublisher.LogMessagePublished.selector;
        uint256 found;
        for (uint256 i; i < logs.length; ++i) {
            if (logs[i].emitter != address(wormhole) || logs[i].topics[0] != topic) continue;
            ++found;
            assertEq(logs[i].topics[1], bytes32(uint256(uint160(emitter))));
            (uint64 seq, uint32 nonce, bytes memory published, uint8 level) =
                abi.decode(logs[i].data, (uint64, uint32, bytes, uint8));
            assertEq(seq, sequence);
            assertEq(nonce, NONCE);
            assertEq(published, payload);
            assertEq(level, WORMHOLE_FINALIZED);
        }
        assertEq(found, 1);
    }
}
