// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {DeliveryReceipt} from "../../src/DeliveryReceipt.sol";
import {HydrationMessage} from "../../src/HydrationMessage.sol";
import {HydrationMessageReceiver} from "../../src/HydrationMessageReceiver.sol";
import {L1Inbox} from "../../src/L1Inbox.sol";
import {IL1Inbox} from "../../src/interfaces/IMessaging.sol";
import {RecordingReceiver} from "../mocks/RecordingReceiver.sol";
import {TestWormhole} from "../mocks/TestWormhole.sol";
import {MessageTestBase} from "./MessageTestBase.sol";

/// @notice Relays a message, then reverts its own frame, so EEZ composes the L1 -> L2 call as a
///         lookup-only entry.
contract RelayThenRevert {
    error Undo();

    function relayThenRevert(L1Inbox inbox, bytes calldata vaa) external {
        inbox.relayMessage(vaa);
        revert Undo();
    }
}

/// @notice A successful L1 transaction whose relay sub-frame reverts: it catches the revert.
contract LookupMaker {
    RelayThenRevert internal immutable HELPER = new RelayThenRevert();

    function run(L1Inbox inbox, bytes calldata vaa) external {
        try HELPER.relayThenRevert(inbox, vaa) {} catch {}
    }
}

/// @notice Messages from Hydration to an L2 app through `L1Inbox`, with real EEZ contracts and a
///         stand-in Wormhole core signed by three test guardians (quorum 3).
contract MessageInboxTest is MessageTestBase {
    uint32 internal constant GUARDIAN_SET = 7;

    TestWormhole internal wormhole;
    uint256[] internal guardianKeys;

    function setUp() public override {
        super.setUp();
        address[] memory guardians = new address[](3);
        for (uint256 i; i < 3; ++i) {
            guardianKeys.push(0xA11CE + i);
            guardians[i] = vm.addr(guardianKeys[i]);
        }
        wormhole = new TestWormhole(guardians, GUARDIAN_SET);
        inbox = new L1Inbox(address(wormhole), address(rollups), L2_ROLLUP_ID, L2_CHAIN);
        app = new RecordingReceiver(address(managerL2), address(inbox));
    }

    /// @dev A finalized message from `HYDRATION_APP` on Hydration, signed by the guardians.
    function _message(bytes memory payload) internal returns (bytes memory vaa, bytes32 id) {
        return _signedMessage(
            guardianKeys,
            GUARDIAN_SET,
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            HYDRATION_APP,
            HydrationMessage.FINALIZED,
            payload
        );
    }

    // ── Delivery ────────────────────────────────────────────────────────────────────────────────

    function test_relay_deliversToTheL2AppWithTheIdAndHydrationSender() public {
        bytes memory data = abi.encode("hello from Hydration", uint256(42));
        (bytes memory vaa, bytes32 id) = _message(_payload(address(app), data));

        _relay(vaa, id, HYDRATION_APP, address(app), data);
        _assertDeliveredOnce(id, data);
    }

    /// @dev Compares `lastData` by hash: a `bytes` comparison, inlined with `_relay`, exceeds the
    ///      stack under `via_ir`.
    function _assertDeliveredOnce(bytes32 id, bytes memory data) internal view {
        assertTrue(app.delivered(id));
        assertEq(app.received(), 1);
        assertEq(app.lastMessageId(), id);
        assertEq(app.lastSender(), HYDRATION_APP);
        assertEq(keccak256(app.lastData()), keccak256(data), "data");
    }

    /// @dev The retry path: a refusing app makes the whole relay revert, so the message stays
    ///      undelivered and the same signed message is relayed again once the app accepts it.
    function test_relay_aRefusingAppRevertsTheRelayAndTheMessageCanBeRelayedAgain() public {
        bytes memory data = "later";
        (bytes memory vaa, bytes32 id) = _message(_payload(address(app), data));
        app.setRefusing(true);

        address inboxProxyOnL2 = managerL2.createCrossChainProxy(address(inbox), MAINNET_ROLLUP_ID);
        vm.prank(inboxProxyOnL2);
        vm.expectRevert(RecordingReceiver.Refused.selector);
        app.onHydrationMessage(id, HYDRATION_APP, data);
        assertFalse(app.delivered(id), "a refusal leaves no record");

        bytes memory refusal = abi.encodeWithSelector(RecordingReceiver.Refused.selector);
        _postL1Entry(_l1ToL2Hash(address(inbox), address(app), _receiverCall(id, HYDRATION_APP, data)), false, refusal);
        vm.prank(relayer);
        vm.expectRevert(refusal);
        inbox.relayMessage(vaa);

        app.setRefusing(false);
        _relay(vaa, id, HYDRATION_APP, address(app), data);
        assertTrue(app.delivered(id));
        assertEq(app.received(), 1);
    }

    /// @dev A target without the receiver function returns nothing, so the relay fails on the
    ///      missing receipt instead of "succeeding" with nothing delivered.
    function test_relay_aTargetWithoutTheReceiverFailsTheRelay() public {
        address noReceiver = makeAddr("plain account on L2");
        (bytes memory vaa, bytes32 id) = _message(_payload(noReceiver, ""));
        _postL1Entry(_l1ToL2Hash(address(inbox), noReceiver, _receiverCall(id, HYDRATION_APP, "")), true, "");

        vm.prank(relayer);
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        inbox.relayMessage(vaa);
    }

    // ── Each message once, recorded on L2 ───────────────────────────────────────────────────────

    /// @dev The second relay's L2 call reverts in the receiver, so the Composer composes a failed
    ///      entry and the whole relay reverts with the receiver's error.
    function test_relay_theL2AppAcceptsEachMessageOnce() public {
        (bytes memory vaa, bytes32 id) = _message(_payload(address(app), "once"));
        _relay(vaa, id, HYDRATION_APP, address(app), "once");

        // The L2 half: the same call from the inbox's proxy now fails in the receiver.
        bytes memory again = abi.encodeWithSelector(HydrationMessageReceiver.AlreadyDelivered.selector, id);
        address inboxProxyOnL2 = managerL2.computeCrossChainProxyAddress(address(inbox), MAINNET_ROLLUP_ID);
        vm.prank(inboxProxyOnL2);
        vm.expectRevert(again);
        app.onHydrationMessage(id, HYDRATION_APP, "once");

        // The L1 half: the relay fails with that error.
        _postL1Entry(_l1ToL2Hash(address(inbox), address(app), _receiverCall(id, HYDRATION_APP, "once")), false, again);
        vm.prank(relayer);
        vm.expectRevert(again);
        inbox.relayMessage(vaa);
        assertEq(app.received(), 1);
    }

    /// @dev Regression for the lookup-only burn. A transaction that relays a message inside a
    ///      frame it reverts leaves a lookup-only entry that predicts the receipt and delivers
    ///      nothing. A direct relay later in the same L1 block can consume that entry and get the
    ///      receipt. That must leave no record that blocks the real delivery.
    function test_relay_aLookupEntryConsumedByAnotherRelayDoesNotBurnTheMessage() public {
        bytes memory data = "governance action";
        (bytes memory vaa, bytes32 id) = _message(_payload(address(app), data));
        bytes32 callHash = _l1ToL2Hash(address(inbox), address(app), _receiverCall(id, HYDRATION_APP, data));

        // Composer bundle [post, tx1]: tx1's relay frame is reverted afterwards.
        _postLookupOnlyEntry(callHash, DELIVERED_RETURN);
        bytes32 rootBefore = _getRollupState(L2_ROLLUP_ID);
        new LookupMaker().run(inbox, vaa);
        assertEq(rollups.entryQueueIndex(L2_ROLLUP_ID), 0, "tx1's consumption rolled back");

        // tx2, same L1 block, after the bundle, sent by anyone straight to L1: it consumes the
        // leftover entry and gets the receipt, though nothing reaches the L2.
        vm.prank(makeAddr("anyone"));
        assertEq(inbox.relayMessage(vaa), id);
        assertEq(_getRollupState(L2_ROLLUP_ID), rootBefore, "nothing delivered on L2");
        assertFalse(app.delivered(id));
        assertEq(app.received(), 0);

        // The message is not burned: a normal relay in a later block delivers it.
        _relay(vaa, id, HYDRATION_APP, address(app), data);
        assertTrue(app.delivered(id));
        assertEq(app.received(), 1);
    }

    // ── Rejections in L1Inbox ───────────────────────────────────────────────────────────────────

    function test_relay_rejectsMessagesTheGuardiansDidNotSign() public {
        uint256[] memory strangers = new uint256[](3);
        for (uint256 i; i < 3; ++i) {
            strangers[i] = 0xBAD + i;
        }
        (bytes memory forged,) = _signedMessage(
            strangers,
            GUARDIAN_SET,
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            HYDRATION_APP,
            HydrationMessage.FINALIZED,
            _payload(address(app), "")
        );
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.InvalidMessage.selector, "VM signature invalid"));
        inbox.relayMessage(forged);

        uint256[] memory two = new uint256[](2);
        (two[0], two[1]) = (guardianKeys[0], guardianKeys[1]);
        (bytes memory shortOfQuorum,) = _signedMessage(
            two,
            GUARDIAN_SET,
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            HYDRATION_APP,
            HydrationMessage.FINALIZED,
            _payload(address(app), "")
        );
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.InvalidMessage.selector, "no quorum"));
        inbox.relayMessage(shortOfQuorum);
    }

    function test_relay_rejectsMessagesFromOtherChains() public {
        uint16 ethereum = 2;
        (bytes memory vaa,) = _signedMessage(
            guardianKeys, GUARDIAN_SET, ethereum, HYDRATION_APP, HydrationMessage.FINALIZED, _payload(address(app), "")
        );
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.WrongSourceChain.selector, ethereum));
        inbox.relayMessage(vaa);
    }

    /// @dev Every level but finalized (202) is refused, including 200 (instant), 201 (safe, which
    ///      Wormhole signs for Hydration before finality) and 203 (custom).
    function testFuzz_relay_rejectsEveryConsistencyLevelButFinalized(uint8 level) public {
        vm.assume(level != HydrationMessage.FINALIZED);
        (bytes memory vaa,) = _signedMessage(
            guardianKeys,
            GUARDIAN_SET,
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            HYDRATION_APP,
            level,
            _payload(address(app), "")
        );
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.NotFinalized.selector, level));
        inbox.relayMessage(vaa);
    }

    function test_relay_rejectsTheLevelsJustBelowAndAboveFinalized() public {
        for (uint8 level = 200; level <= 203; ++level) {
            if (level == HydrationMessage.FINALIZED) continue;
            testFuzz_relay_rejectsEveryConsistencyLevelButFinalized(level);
        }
    }

    function test_relay_rejectsOtherHydrationPayloads() public {
        (bytes memory untagged,) = _message(abi.encode(keccak256("another payload"), L2_CHAIN, address(app), ""));
        vm.expectRevert(HydrationMessage.NotAnL2Message.selector);
        inbox.relayMessage(untagged);

        (bytes memory empty,) = _message("");
        vm.expectRevert(HydrationMessage.NotAnL2Message.selector);
        inbox.relayMessage(empty);
    }

    function test_relay_rejectsMessagesForAnotherL2() public {
        uint256 otherL2 = 424_242;
        (bytes memory vaa,) = _message(HydrationMessage.encode(otherL2, address(app), ""));
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.WrongDestination.selector, otherL2));
        inbox.relayMessage(vaa);
    }

    // ── The receiver's checks ───────────────────────────────────────────────────────────────────

    function test_receiver_acceptsOnlyTheInboxProxyFromEthereum() public {
        bytes32 id = keccak256("a message");
        vm.expectRevert(HydrationMessageReceiver.NotFromL1Inbox.selector);
        app.onHydrationMessage(id, HYDRATION_APP, "direct");

        address otherL1Contract = managerL2.createCrossChainProxy(makeAddr("other L1 contract"), MAINNET_ROLLUP_ID);
        vm.prank(otherL1Contract);
        vm.expectRevert(HydrationMessageReceiver.NotFromL1Inbox.selector);
        app.onHydrationMessage(id, HYDRATION_APP, "impostor");

        address inboxOnAnotherRollup = managerL2.createCrossChainProxy(address(inbox), 5);
        vm.prank(inboxOnAnotherRollup);
        vm.expectRevert(HydrationMessageReceiver.NotFromL1Inbox.selector);
        app.onHydrationMessage(id, HYDRATION_APP, "wrong rollup");
        assertFalse(app.delivered(id), "a rejected caller leaves no record");

        address inboxProxy = managerL2.createCrossChainProxy(address(inbox), MAINNET_ROLLUP_ID);
        vm.prank(inboxProxy);
        assertEq(app.onHydrationMessage(id, HYDRATION_APP, "real"), DeliveryReceipt.DELIVERED);
        assertTrue(app.delivered(id));
        assertEq(app.received(), 1);
    }

    function test_receiver_acceptsEachMessageIdOnce() public {
        address inboxProxy = managerL2.createCrossChainProxy(address(inbox), MAINNET_ROLLUP_ID);
        bytes32 first = keccak256("first");
        vm.startPrank(inboxProxy);
        app.onHydrationMessage(first, HYDRATION_APP, "one");

        vm.expectRevert(abi.encodeWithSelector(HydrationMessageReceiver.AlreadyDelivered.selector, first));
        app.onHydrationMessage(first, HYDRATION_APP, "one");

        app.onHydrationMessage(keccak256("second"), HYDRATION_APP, "one");
        vm.stopPrank();
        assertEq(app.received(), 2);
    }

    // ── Construction ────────────────────────────────────────────────────────────────────────────

    function test_constructors_rejectMissingInputs() public {
        vm.expectRevert(IL1Inbox.ZeroAddress.selector);
        new L1Inbox(address(0), address(rollups), L2_ROLLUP_ID, L2_CHAIN);
        vm.expectRevert(IL1Inbox.ZeroAddress.selector);
        new L1Inbox(address(wormhole), address(0), L2_ROLLUP_ID, L2_CHAIN);
        vm.expectRevert(IL1Inbox.InvalidRollupId.selector);
        new L1Inbox(address(wormhole), address(rollups), MAINNET_ROLLUP_ID, L2_CHAIN);
        vm.expectRevert(IL1Inbox.InvalidChainId.selector);
        new L1Inbox(address(wormhole), address(rollups), L2_ROLLUP_ID, 0);

        vm.expectRevert(HydrationMessageReceiver.ZeroAddress.selector);
        new RecordingReceiver(address(0), address(inbox));
        vm.expectRevert(HydrationMessageReceiver.ZeroAddress.selector);
        new RecordingReceiver(address(managerL2), address(0));
    }
}
