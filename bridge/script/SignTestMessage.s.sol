// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";

import {HydrationMessage} from "../src/HydrationMessage.sol";

/// @title SignTestMessage
/// @notice Test networks only. Builds a finalized Hydration -> L2 message in Wormhole's wire
///         format and signs it as the single guardian of `DeployMessageInboxL1`'s stand-in core.
///         Sends nothing: relay the printed message with `L1Inbox.relayMessage` through the
///         Composer's L1 front.
/// @dev The guardian key comes from the `TEST_GUARDIAN_KEY` environment variable. `sequence` must
///      differ between messages with otherwise identical contents, or they share one id.
///
///      Outputs: VAA=<hex>, MESSAGE_ID=<bytes32>
///
///      Call shape, from `bridge/`:
///        TEST_GUARDIAN_KEY=... forge script script/SignTestMessage.s.sol \
///          --sig "run(address,uint256,bytes32,uint64,bytes)" $TARGET $L2_CHAIN_ID $EMITTER $SEQUENCE $DATA
contract SignTestMessage is Script {
    function run(
        address target,
        uint256 l2ChainId,
        bytes32 emitter,
        uint64 sequence,
        bytes calldata data
    )
        external
        view
    {
        uint256 key = vm.envUint("TEST_GUARDIAN_KEY");
        bytes memory body = abi.encodePacked(
            uint32(block.timestamp),
            uint32(0),
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            emitter,
            sequence,
            HydrationMessage.FINALIZED,
            HydrationMessage.encode(l2ChainId, target, data)
        );
        bytes32 messageId = keccak256(abi.encodePacked(keccak256(body)));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(key, messageId);
        // version 1, guardian set 0, one signature from guardian 0 (v stored as 0 or 1)
        bytes memory vaa = abi.encodePacked(uint8(1), uint32(0), uint8(1), uint8(0), r, s, v - 27, body);

        console.log("VAA=%s", vm.toString(vaa));
        console.log("MESSAGE_ID=%s", vm.toString(messageId));
    }
}
