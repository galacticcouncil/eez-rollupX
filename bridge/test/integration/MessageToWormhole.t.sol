// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Vm} from "forge-std/Vm.sol";

import {IWormhole} from "../../src/interfaces/IWormhole.sol";
import {IWormholePublisher, WORMHOLE_FINALIZED} from "../../src/interfaces/IWormholePublisher.sol";
import {SignPublishedMessage} from "../../script/SignPublishedMessage.s.sol";
import {IWormholeCoreViews} from "../../script/WormholeCores.sol";
import {TestWormholeCore} from "../mocks/TestWormholeCore.sol";
import {WormholeSender} from "../mocks/WormholeSender.sol";
import {BridgeIntegrationBase} from "./BridgeIntegrationBase.sol";

/// @dev The core's parser, which skips the signature checks. Same function on the real core.
interface IWormholeParser {
    function parseVM(bytes memory encodedVM) external pure returns (IWormhole.VM memory vm);
}

/// @notice An L2 contract publishes a Wormhole message on Ethereum through EEZ, with no bridge
///         contract on Ethereum: it calls the core's EEZ proxy on the L2, and EEZ runs the call on
///         Ethereum from the L2 contract's own EEZ proxy, which becomes the emitter. Here the core is
///         the test networks' stand-in, `TestWormholeCore`; `MessageToWormholeForkTest` runs the
///         same tests against the real core.
contract MessageToWormholeTest is BridgeIntegrationBase {
    uint32 internal constant NONCE = 7;
    uint256 internal constant TEST_GUARDIAN_KEY = 0x7E57;

    IWormholePublisher internal wormhole;
    /// @dev The data of the last `LogMessagePublished` event `_send` checked.
    bytes internal publishedEvent;

    function setUp() public virtual override {
        super.setUp();
        wormhole = IWormholePublisher(_deployWormhole());
    }

    function _deployWormhole() internal virtual returns (address) {
        address[] memory guardians = new address[](1);
        guardians[0] = vm.addr(TEST_GUARDIAN_KEY);
        // Guardian set 3, not 0, so a signer that does not take the core's set fails here.
        return address(new TestWormholeCore(guardians, 3, 2, 0));
    }

    /// @dev What the core's `parseAndVerifyVM` says about a message signed by the test guardian.
    function _testGuardianVerdict() internal virtual returns (bool valid, string memory reason) {
        return (true, "");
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

    /// @dev A published message, signed with `SignPublishedMessage`'s steps after it has read the
    ///      event (`observe` reads it from a chain's logs, which a test cannot): the core parses it
    ///      back with the sender's EEZ proxy as the emitter, Ethereum's chain id, the core's
    ///      guardian set and the event's fields. Only the stand-in accepts the test guardian's
    ///      signature.
    function test_publishedMessage_signedFromTheCoresEvent() public {
        WormholeSender sender = new WormholeSender(address(managerL2), address(wormhole));
        address emitter = rollups.computeCrossChainProxyAddress(address(sender), L2_ROLLUP_ID);
        bytes memory payload = bytes("for Hydration");
        uint64 sequence = _send(sender, payload);

        SignPublishedMessage signer = new SignPublishedMessage();
        bytes memory body = signer.bodyForCore(address(wormhole), uint32(block.timestamp), emitter, publishedEvent);
        bytes memory vaa = signer.signForCore(address(wormhole), TEST_GUARDIAN_KEY, body);
        uint32 guardianSet = IWormholeCoreViews(address(wormhole)).getCurrentGuardianSetIndex();

        IWormhole.VM memory parsed = IWormholeParser(address(wormhole)).parseVM(vaa);
        assertEq(parsed.timestamp, block.timestamp);
        assertEq(parsed.nonce, NONCE);
        assertEq(parsed.emitterChainId, 2);
        assertEq(parsed.emitterAddress, bytes32(uint256(uint160(emitter))));
        assertEq(parsed.sequence, sequence);
        assertEq(parsed.consistencyLevel, WORMHOLE_FINALIZED);
        assertEq(parsed.payload, payload);
        assertEq(parsed.hash, keccak256(abi.encodePacked(keccak256(body))));

        assertEq(parsed.guardianSetIndex, guardianSet);

        (, bool valid, string memory reason) = IWormholeCoreViews(address(wormhole)).parseAndVerifyVM(vaa);
        (bool expectedValid, string memory expectedReason) = _testGuardianVerdict();
        assertEq(valid, expectedValid);
        assertEq(reason, expectedReason);
    }

    /// @dev The core's event carries the caller's nonce and consistency level as given; the
    ///      senders above always use level 202.
    function test_publishMessage_emitsTheGivenNonceAndLevel() public {
        uint8[2] memory levels = [uint8(1), 200];
        for (uint32 nonce; nonce < levels.length; ++nonce) {
            uint64 expected = wormhole.nextSequence(address(this));
            vm.expectEmit(address(wormhole));
            emit IWormholePublisher.LogMessagePublished(address(this), expected, nonce, "direct", levels[nonce]);
            assertEq(wormhole.publishMessage(nonce, "direct", levels[nonce]), expected);
        }
    }

    /// @dev The core takes exactly `messageFee()`, which is 0 here, so a sender that pays fails.
    function test_publishMessage_requiresTheExactFee() public {
        assertEq(wormhole.messageFee(), 0);
        vm.expectRevert(bytes("invalid fee"));
        wormhole.publishMessage{value: 1}(NONCE, "paid", WORMHOLE_FINALIZED);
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

    function _assertPublished(Vm.Log[] memory logs, address emitter, uint64 sequence, bytes memory payload) internal {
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
            publishedEvent = logs[i].data;
        }
        assertEq(found, 1);
    }
}
