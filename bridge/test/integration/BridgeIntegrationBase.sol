// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IntegrationBase} from "eez-core-protocol/test/IntegrationBase.t.sol";
import {ExecutionEntry, RollupUpdate, L2ToL1Call, ExpectedL1ToL2Call} from "eez-core-protocol/src/interfaces/IEEZ.sol";
import {
    ExecutionEntry as L2Entry,
    CrossChainCall,
    ExpectedOutgoingCrossChainCall
} from "eez-core-protocol/src/interfaces/IEEZL2.sol";

import {DeliveryReceipt} from "../../src/DeliveryReceipt.sol";

/// @notice The protocol's one-EVM fixture (real `EEZ` behind its proxy, real `EEZL2`, real
///         `CrossChainProxy` contracts, mock proof system), plus the steps the Composer and prover
///         would perform for one cross-chain call in each direction.
/// @dev The test plays the prover: it writes the execution entries. If a contract's real result
///      differs from the entry the test wrote, EEZ fails the step with `RollingHashMismatch`, so
///      these helpers also check that each side returned what the other side was told.
abstract contract BridgeIntegrationBase is IntegrationBase {
    bytes internal constant DELIVERED_RETURN = abi.encodePacked(DeliveryReceipt.DELIVERED);

    // ── L1 -> L2 ────────────────────────────────────────────────────────────────────────────────

    /// @notice Hash identifying an L1 contract's call to an L2 contract through its proxy.
    function _l1ToL2Hash(address l1Source, address l2Target, bytes memory data) internal pure returns (bytes32) {
        return _ccHash(false, l1Source, MAINNET_ROLLUP_ID, l2Target, L2_ROLLUP_ID, 0, data);
    }

    /// @notice Post, in a new L1 block, the entry an L1 call to an L2 contract consumes; the L1
    ///         caller sees (`success`, `returned`) as the proxy call's result.
    function _postL1Entry(bytes32 callHash, bool success, bytes memory returned) internal {
        vm.roll(block.number + 1);
        RollupUpdate[] memory updates = _nextUpdate(callHash);
        ExecutionEntry[] memory entries = new ExecutionEntry[](1);
        entries[0].rollupUpdates = updates;
        entries[0].proxyEntryHash = callHash;
        entries[0].destinationRollupId = L2_ROLLUP_ID;
        entries[0].l2ToL1Calls = new L2ToL1Call[](0);
        entries[0].expectedL1ToL2Calls = new ExpectedL1ToL2Call[](0);
        entries[0].rollingHash = _hEntryBegin(updates, callHash);
        entries[0].success = success;
        entries[0].returnData = returned;
        _postBatchToL2(entries);
    }

    function _postL1Entry(bytes32 callHash, bytes memory returned) internal {
        _postL1Entry(callHash, true, returned);
    }

    /// @notice Post, in a new L1 block, a lookup-only entry: the shape the Composer builds for an
    ///         L1 -> L2 call whose L1 frame is reverted afterwards. It returns `predicted` and
    ///         leaves the L2 root where it is (`currentRoot == newRoot`); nothing is delivered on L2.
    function _postLookupOnlyEntry(bytes32 callHash, bytes memory predicted) internal {
        vm.roll(block.number + 1);
        bytes32 live = _getRollupState(L2_ROLLUP_ID);
        RollupUpdate[] memory updates = new RollupUpdate[](1);
        updates[0] = RollupUpdate({rollupId: L2_ROLLUP_ID, currentRoot: live, newRoot: live, newEtherBalance: 0});
        ExecutionEntry[] memory entries = new ExecutionEntry[](1);
        entries[0].rollupUpdates = updates;
        entries[0].proxyEntryHash = callHash;
        entries[0].destinationRollupId = L2_ROLLUP_ID;
        entries[0].l2ToL1Calls = new L2ToL1Call[](0);
        entries[0].expectedL1ToL2Calls = new ExpectedL1ToL2Call[](0);
        entries[0].rollingHash = _hEntryBegin(updates, callHash);
        entries[0].success = true;
        entries[0].returnData = predicted;
        _postBatchToL2(entries);
    }

    /// @notice Run the L2 side of an L1 -> L2 call as the system delivery, asserting that the
    ///         target's real result is (`callSucceeds`, `returned`).
    function _deliverToL2(
        address l1Source,
        address l2Target,
        bytes memory data,
        bool callSucceeds,
        bytes memory returned,
        bytes32 callHash
    )
        internal
    {
        CrossChainCall[] memory calls = new CrossChainCall[](1);
        calls[0] = CrossChainCall({
            gas: 0,
            revertNextNCalls: 0,
            isStatic: false,
            sourceAddress: l1Source,
            sourceRollupId: MAINNET_ROLLUP_ID,
            targetAddress: l2Target,
            value: 0,
            data: data
        });
        L2Entry[] memory entries = new L2Entry[](1);
        entries[0] = L2Entry({
            proxyEntryHash: callHash,
            incomingCalls: calls,
            expectedOutgoingCalls: new ExpectedOutgoingCrossChainCall[](0),
            rollingHash: _hCallEnd(_hCallBegin(_hEntryBeginL2(callHash), callHash), callSucceeds, returned),
            success: true,
            returnData: ""
        });
        vm.prank(SYSTEM_ADDRESS);
        managerL2.executeIncomingCrossChainCall(entries, _emptyL2StaticEntries());
    }

    // ── L2 -> L1 ────────────────────────────────────────────────────────────────────────────────

    /// @notice Hash identifying an L2 contract's call to an L1 contract through its proxy.
    function _l2ToL1Hash(address l2Source, address l1Target, bytes memory data) internal view returns (bytes32) {
        return _ccHashL2Out(l2Source, l1Target, MAINNET_ROLLUP_ID, 0, data);
    }

    /// @notice Load, in a new L2 block, the table entry an L2 call to an L1 contract consumes; the
    ///         L2 caller sees (`success`, `returned`) as the proxy call's result.
    function _loadL2Entry(bytes32 outgoing, bool success, bytes memory returned) internal {
        vm.roll(block.number + 1);
        L2Entry[] memory entries = new L2Entry[](1);
        entries[0] = L2Entry({
            proxyEntryHash: outgoing,
            incomingCalls: new CrossChainCall[](0),
            expectedOutgoingCalls: new ExpectedOutgoingCrossChainCall[](0),
            rollingHash: _hEntryBeginL2(outgoing),
            success: success,
            returnData: returned
        });
        _loadL2Table(entries, _emptyL2StaticEntries());
    }

    function _loadL2Entry(bytes32 outgoing, bytes memory returned) internal {
        _loadL2Entry(outgoing, true, returned);
    }

    /// @notice Run the L1 side of an L2 -> L1 call inside a post, as `proxy(l2Source)`, asserting
    ///         that the target's real result is (`callSucceeds`, `returned`).
    function _executeOnL1(
        address l2Source,
        address l1Target,
        bytes memory data,
        bool callSucceeds,
        bytes memory returned,
        bytes32 outgoing
    )
        internal
    {
        L2ToL1Call[] memory calls = new L2ToL1Call[](1);
        calls[0] = L2ToL1Call({
            gas: 0,
            revertNextNCalls: 0,
            isStatic: false,
            sourceAddress: l2Source,
            sourceRollupId: L2_ROLLUP_ID,
            targetAddress: l1Target,
            value: 0,
            data: data
        });
        RollupUpdate[] memory updates = _nextUpdate(outgoing);
        ExecutionEntry[] memory entries = new ExecutionEntry[](1);
        entries[0] = ExecutionEntry({
            rollupUpdates: updates,
            proxyEntryHash: bytes32(0),
            destinationRollupId: L2_ROLLUP_ID,
            l2ToL1Calls: calls,
            expectedL1ToL2Calls: new ExpectedL1ToL2Call[](0),
            rollingHash: _hCallEnd(_hCallBegin(_hEntryBegin(updates, bytes32(0)), outgoing), callSucceeds, returned),
            success: true,
            returnData: ""
        });
        _postBatchToL2(entries, 1);
    }

    // ── Internal ────────────────────────────────────────────────────────────────────────────────

    /// @dev A fresh L2 root per post; the mock proof system accepts any transition.
    function _nextUpdate(bytes32 seed) internal view returns (RollupUpdate[] memory updates) {
        bytes32 current = _getRollupState(L2_ROLLUP_ID);
        updates = new RollupUpdate[](1);
        updates[0] = RollupUpdate({
            rollupId: L2_ROLLUP_ID,
            currentRoot: current,
            newRoot: keccak256(abi.encode(current, seed)),
            newEtherBalance: 0
        });
    }
}
