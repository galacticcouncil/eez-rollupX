// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {HydrationMessage} from "../../src/HydrationMessage.sol";
import {L1Inbox} from "../../src/L1Inbox.sol";
import {IHydrationMessageReceiver, IL1Inbox} from "../../src/interfaces/IMessaging.sol";
import {RecordingReceiver} from "../mocks/RecordingReceiver.sol";
import {BridgeIntegrationBase} from "./BridgeIntegrationBase.sol";

/// @notice Shared steps for message tests: sign a Wormhole message the way guardians do, and relay
///         it from Ethereum to an L2 contract the way the relayer, Composer and prover would.
abstract contract MessageTestBase is BridgeIntegrationBase {
    uint256 internal constant L2_CHAIN = 696_969;
    /// @dev A sample Hydration contract, as Wormhole's 32-byte emitter address.
    bytes32 internal constant HYDRATION_APP = bytes32(uint256(uint160(0x000000000000000000000000000000000000a11c)));

    L1Inbox internal inbox;
    RecordingReceiver internal app;
    address internal relayer = makeAddr("relayer");
    uint64 internal nextSequence;

    /// @notice A message in Wormhole's wire format, signed by `keys` (key i as guardian i).
    /// @return vaa The signed message.
    /// @return messageId Its hash, `keccak256(keccak256(body))`, which the L2 app records once.
    function _signedMessage(
        uint256[] memory keys,
        uint32 guardianSetIndex,
        uint16 emitterChain,
        bytes32 emitter,
        uint8 consistency,
        bytes memory payload
    )
        internal
        returns (bytes memory vaa, bytes32 messageId)
    {
        bytes memory body = abi.encodePacked(
            uint32(1_800_000_000), uint32(0), emitterChain, emitter, nextSequence++, consistency, payload
        );
        messageId = keccak256(abi.encodePacked(keccak256(body)));
        bytes memory signatures;
        for (uint256 i; i < keys.length; ++i) {
            (uint8 v, bytes32 r, bytes32 s) = vm.sign(keys[i], messageId);
            // Guardian indices are one byte in Wormhole's format; the tests sign with a few keys.
            // forge-lint: disable-next-line(unsafe-typecast)
            signatures = abi.encodePacked(signatures, uint8(i), r, s, v - 27);
        }
        vaa = abi.encodePacked(uint8(1), guardianSetIndex, uint8(keys.length), signatures, body);
    }

    /// @notice The call `L1Inbox` makes on the L2 target for a message.
    function _receiverCall(bytes32 messageId, bytes32 sender, bytes memory data) internal pure returns (bytes memory) {
        return abi.encodeCall(IHydrationMessageReceiver.onHydrationMessage, (messageId, sender, data));
    }

    /// @notice Relay `vaa` and deliver it, asserting that `target` returned the delivery receipt
    ///         and that the inbox reported `messageId` in its return value and event.
    function _relay(bytes memory vaa, bytes32 messageId, bytes32 sender, address target, bytes memory data) internal {
        bytes memory call = _receiverCall(messageId, sender, data);
        bytes32 callHash = _l1ToL2Hash(address(inbox), target, call);
        _postL1Entry(callHash, DELIVERED_RETURN);
        vm.expectEmit(address(inbox));
        emit IL1Inbox.MessageRelayed(messageId, sender, target);
        vm.prank(relayer);
        assertEq(inbox.relayMessage(vaa), messageId);
        _deliverToL2(address(inbox), target, call, true, DELIVERED_RETURN, callHash);
    }

    function _payload(address target, bytes memory data) internal pure returns (bytes memory) {
        return HydrationMessage.encode(L2_CHAIN, target, data);
    }
}
