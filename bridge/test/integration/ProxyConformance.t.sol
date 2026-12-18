// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IntegrationBase} from "eez-core-protocol/test/IntegrationBase.t.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {EEZBase} from "eez-core-protocol/src/base/EEZBase.sol";
import {ExecutionEntry, RollupUpdate, L2ToL1Call, ExpectedL1ToL2Call} from "eez-core-protocol/src/interfaces/IEEZ.sol";
import {
    ExecutionEntry as L2Entry,
    CrossChainCall,
    ExpectedOutgoingCrossChainCall
} from "eez-core-protocol/src/interfaces/IEEZL2.sol";

import {DeliveryReceipt} from "../../src/DeliveryReceipt.sol";

/// @dev The one registry view both managers share (`EEZBase.authorizedProxies`).
interface IProxyRegistry {
    function authorizedProxies(address proxy)
        external
        view
        returns (bool isProxy, address originalAddress, uint64 originalRollupId);
}

/// @notice Destination end of a bridge call, reduced to the two rules every bridge destination
///         shares: authenticate the calling proxy against the local manager's registry, and return
///         the receipt.
contract ReceiptDestination {
    IProxyRegistry public immutable MANAGER;
    address public peer;
    uint64 public peerRollupId;
    uint256 public total;

    error NotAuthorizedProxy();
    error PeerAlreadySet();

    constructor(address manager) {
        MANAGER = IProxyRegistry(manager);
    }

    function setPeer(address peer_, uint64 peerRollupId_) external {
        if (peer != address(0)) revert PeerAlreadySet();
        peer = peer_;
        peerRollupId = peerRollupId_;
    }

    function deliver(uint256 amount) external returns (bytes32) {
        (bool isProxy, address source, uint64 rollupId) = MANAGER.authorizedProxies(msg.sender);
        if (!isProxy || source != peer || rollupId != peerRollupId) revert NotAuthorizedProxy();
        total += amount;
        return DeliveryReceipt.DELIVERED;
    }
}

/// @notice Source end of a bridge call: raw call into the remote destination's proxy, bubble any
///         failure, require the receipt. No frame here catches the proxy call.
contract ReceiptSource {
    address public proxy;
    uint256 public confirmed;

    function setProxy(address proxy_) external {
        proxy = proxy_;
    }

    function send(uint256 amount) external {
        (bool ok, bytes memory ret) = proxy.call(abi.encodeCall(ReceiptDestination.deliver, (amount)));
        if (!ok) {
            assembly {
                revert(add(ret, 0x20), mload(ret))
            }
        }
        DeliveryReceipt.check(ret);
        confirmed += amount;
    }
}

/// @notice Runs the bridge's receipt and authentication convention through the real `EEZ` and
///         `EEZL2` managers and real `CrossChainProxy` contracts at the pinned protocol revision.
/// @dev One EVM stands in for both chains, as in the protocol's own `IntegrationTest*` suites. The
///      test plays the prover: it writes the execution entries the Composer would produce. Only the
///      proof system is a mock. Nothing here involves the Composer, so held transactions,
///      composition and eviction are out of reach of this suite.
contract ProxyConformanceTest is IntegrationBase {
    bytes internal constant DELIVERED_RETURN = abi.encodePacked(DeliveryReceipt.DELIVERED);

    function test_receiptBytesAreTheAbiReturnOfBytes32() public pure {
        assertEq(DELIVERED_RETURN, abi.encode(DeliveryReceipt.DELIVERED));
        assertEq(DELIVERED_RETURN.length, 32);
    }

    // ── L1 → L2 ──────────────────────────────────────────────────────────────────────────────────

    function test_L1ToL2_sourceSeesExactly32ReceiptBytesThroughARealProxy() public {
        (ReceiptSource l1Source, ReceiptDestination l2Destination) = _deployL1ToL2Pair();
        bytes memory data = abi.encodeCall(ReceiptDestination.deliver, (7));
        bytes32 callHash =
            _ccHash(false, address(l1Source), MAINNET_ROLLUP_ID, address(l2Destination), L2_ROLLUP_ID, 0, data);

        // L1: the posted entry carries the destination's attested return data.
        _postL1Entry(callHash, DELIVERED_RETURN);
        l1Source.send(7);
        assertEq(l1Source.confirmed(), 7);

        // L2: the same call identity runs against the real destination. The rolling hash binds
        // (success, returnData), so a destination that returned anything but the receipt would
        // fail here with RollingHashMismatch.
        _deliverToL2(address(l1Source), address(l2Destination), data, DELIVERED_RETURN, callHash);
        assertEq(l2Destination.total(), 7);

        // The destination-side proxy was created by the delivery and is what the destination saw.
        address l1SourceOnL2 = managerL2.computeCrossChainProxyAddress(address(l1Source), MAINNET_ROLLUP_ID);
        (bool isProxy, address source, uint64 rollupId) = managerL2.authorizedProxies(l1SourceOnL2);
        assertTrue(isProxy);
        assertEq(source, address(l1Source));
        assertEq(rollupId, MAINNET_ROLLUP_ID);
    }

    function test_L1ToL2_anAttestedNonReceiptReturnRevertsTheSource() public {
        (ReceiptSource l1Source, ReceiptDestination l2Destination) = _deployL1ToL2Pair();
        bytes memory data = abi.encodeCall(ReceiptDestination.deliver, (7));
        bytes32 callHash =
            _ccHash(false, address(l1Source), MAINNET_ROLLUP_ID, address(l2Destination), L2_ROLLUP_ID, 0, data);

        _postL1Entry(callHash, "");
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        l1Source.send(7);
        assertEq(l1Source.confirmed(), 0);
    }

    /// @dev What a relay sent outside the Composer front meets in a block with no post.
    function test_L1ToL2_withoutAPostInTheBlockTheTopLevelCallReverts() public {
        (ReceiptSource l1Source,) = _deployL1ToL2Pair();
        vm.roll(block.number + 1);
        vm.expectRevert(abi.encodeWithSelector(EEZ.ExecutionNotInCurrentBlock.selector, L2_ROLLUP_ID));
        l1Source.send(7);
        assertEq(l1Source.confirmed(), 0);
    }

    /// @dev The same call in a block whose post carries no entry for it.
    function test_L1ToL2_withAPostButNoMatchingEntryTheTopLevelCallReverts() public {
        (ReceiptSource l1Source, ReceiptDestination l2Destination) = _deployL1ToL2Pair();
        bytes memory other = abi.encodeCall(ReceiptDestination.deliver, (8));
        _postL1Entry(
            _ccHash(false, address(l1Source), MAINNET_ROLLUP_ID, address(l2Destination), L2_ROLLUP_ID, 0, other),
            DELIVERED_RETURN
        );
        vm.expectRevert(EEZBase.ExecutionNotFound.selector);
        l1Source.send(7);
        assertEq(l1Source.confirmed(), 0);
    }

    /// @dev The hazard the receipt exists for: an address where no proxy was ever created is an
    ///      account without code, and a call to it succeeds with empty return data.
    function test_L1ToL2_aCodelessProxyAddressIsAnEmptySuccessAndTheCheckRejectsIt() public {
        ReceiptDestination l2Destination = new ReceiptDestination(address(managerL2));
        ReceiptSource l1Source = new ReceiptSource();
        address neverCreated = rollups.computeCrossChainProxyAddress(address(l2Destination), L2_ROLLUP_ID);
        assertEq(neverCreated.code.length, 0);
        l1Source.setProxy(neverCreated);

        (bool ok, bytes memory ret) = neverCreated.call(abi.encodeCall(ReceiptDestination.deliver, (7)));
        assertTrue(ok);
        assertEq(ret.length, 0);

        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        l1Source.send(7);
    }

    function test_L1ToL2_destinationRejectsADeliveryFromAnotherSource() public {
        (, ReceiptDestination l2Destination) = _deployL1ToL2Pair();
        ReceiptSource impostor = new ReceiptSource();
        bytes memory data = abi.encodeCall(ReceiptDestination.deliver, (7));
        bytes32 callHash =
            _ccHash(false, address(impostor), MAINNET_ROLLUP_ID, address(l2Destination), L2_ROLLUP_ID, 0, data);

        // The delivery itself is well-formed; the destination's own check is what refuses it.
        bytes memory refusal = abi.encodeWithSelector(ReceiptDestination.NotAuthorizedProxy.selector);
        _deliverToL2Expecting(address(impostor), address(l2Destination), data, false, refusal, callHash);
        assertEq(l2Destination.total(), 0);
    }

    function test_destinationRejectsADirectCaller() public {
        (, ReceiptDestination l2Destination) = _deployL1ToL2Pair();
        vm.expectRevert(ReceiptDestination.NotAuthorizedProxy.selector);
        l2Destination.deliver(7);
    }

    // ── L2 → L1 ──────────────────────────────────────────────────────────────────────────────────

    function test_L2ToL1_sourceSeesTheReceiptAndTheL1CallRunsInsideThePost() public {
        ReceiptDestination l1Destination = new ReceiptDestination(address(rollups));
        ReceiptSource l2Source = new ReceiptSource();
        l1Destination.setPeer(address(l2Source), L2_ROLLUP_ID);
        l2Source.setProxy(managerL2.createCrossChainProxy(address(l1Destination), MAINNET_ROLLUP_ID));

        bytes memory data = abi.encodeCall(ReceiptDestination.deliver, (5));
        bytes32 outgoing = _ccHashL2Out(address(l2Source), address(l1Destination), MAINNET_ROLLUP_ID, 0, data);

        // L2: the loaded table supplies the L1 call's return data to the L2 transaction.
        vm.roll(block.number + 1);
        L2Entry[] memory l2Entries = new L2Entry[](1);
        l2Entries[0] = L2Entry({
            proxyEntryHash: outgoing,
            incomingCalls: new CrossChainCall[](0),
            expectedOutgoingCalls: new ExpectedOutgoingCrossChainCall[](0),
            rollingHash: _hEntryBeginL2(outgoing),
            success: true,
            returnData: DELIVERED_RETURN
        });
        _loadL2Table(l2Entries, _emptyL2StaticEntries());
        l2Source.send(5);
        assertEq(l2Source.confirmed(), 5);

        // L1: the post executes the call from proxy(l2Source, 1) and binds its real result.
        L2ToL1Call[] memory calls = new L2ToL1Call[](1);
        calls[0] = L2ToL1Call({
            gas: 0,
            revertNextNCalls: 0,
            isStatic: false,
            sourceAddress: address(l2Source),
            sourceRollupId: L2_ROLLUP_ID,
            targetAddress: address(l1Destination),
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
            rollingHash: _hCallEnd(_hCallBegin(_hEntryBegin(updates, bytes32(0)), outgoing), true, DELIVERED_RETURN),
            success: true,
            returnData: ""
        });
        _postBatchToL2(entries, 1);
        assertEq(l1Destination.total(), 5);

        address l2SourceOnL1 = rollups.computeCrossChainProxyAddress(address(l2Source), L2_ROLLUP_ID);
        (bool isProxy, address source, uint64 rollupId) = rollups.authorizedProxies(l2SourceOnL1);
        assertTrue(isProxy);
        assertEq(source, address(l2Source));
        assertEq(rollupId, L2_ROLLUP_ID);
    }

    // ── Helpers (the test's stand-in for the Composer and prover) ────────────────────────────────

    function _deployL1ToL2Pair() private returns (ReceiptSource l1Source, ReceiptDestination l2Destination) {
        l2Destination = new ReceiptDestination(address(managerL2));
        l1Source = new ReceiptSource();
        l2Destination.setPeer(address(l1Source), MAINNET_ROLLUP_ID);
        l1Source.setProxy(rollups.createCrossChainProxy(address(l2Destination), L2_ROLLUP_ID));
    }

    function _nextUpdate(bytes32 callHash) private view returns (RollupUpdate[] memory updates) {
        bytes32 current = _getRollupState(L2_ROLLUP_ID);
        updates = new RollupUpdate[](1);
        updates[0] = RollupUpdate({
            rollupId: L2_ROLLUP_ID,
            currentRoot: current,
            newRoot: keccak256(abi.encode(current, callHash)),
            newEtherBalance: 0
        });
    }

    function _postL1Entry(bytes32 callHash, bytes memory returned) private {
        vm.roll(block.number + 1);
        RollupUpdate[] memory updates = _nextUpdate(callHash);
        ExecutionEntry[] memory entries = new ExecutionEntry[](1);
        entries[0].rollupUpdates = updates;
        entries[0].proxyEntryHash = callHash;
        entries[0].destinationRollupId = L2_ROLLUP_ID;
        entries[0].l2ToL1Calls = new L2ToL1Call[](0);
        entries[0].expectedL1ToL2Calls = new ExpectedL1ToL2Call[](0);
        entries[0].rollingHash = _hEntryBegin(updates, callHash);
        entries[0].success = true;
        entries[0].returnData = returned;
        _postBatchToL2(entries);
    }

    function _deliverToL2(
        address source,
        address target,
        bytes memory data,
        bytes memory returned,
        bytes32 callHash
    )
        private
    {
        _deliverToL2Expecting(source, target, data, true, returned, callHash);
    }

    function _deliverToL2Expecting(
        address source,
        address target,
        bytes memory data,
        bool callSucceeds,
        bytes memory returned,
        bytes32 callHash
    )
        private
    {
        CrossChainCall[] memory calls = new CrossChainCall[](1);
        calls[0] = CrossChainCall({
            gas: 0,
            revertNextNCalls: 0,
            isStatic: false,
            sourceAddress: source,
            sourceRollupId: MAINNET_ROLLUP_ID,
            targetAddress: target,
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
}
