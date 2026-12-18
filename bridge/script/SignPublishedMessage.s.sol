// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Script, console} from "forge-std/Script.sol";
import {Vm} from "forge-std/Vm.sol";

import {IWormhole} from "../src/interfaces/IWormhole.sol";
import {IWormholePublisher} from "../src/interfaces/IWormholePublisher.sol";
import {IWormholeCoreViews} from "./WormholeCores.sol";

/// @title SignPublishedMessage
/// @notice Test networks only. Does the guardians' job for a message published on a stand-in core
///         from `DeployTestWormholeCore`: finds the core's `LogMessagePublished` event for
///         (emitter, sequence) in an L1 block, builds the signed message body from it as the
///         guardians do, and signs it as test guardian 0. Sends nothing. On a network with
///         Wormhole the guardians sign instead: fetch their signed message from Wormhole by
///         (chain, emitter, sequence); its id equals this script's `MESSAGE_ID`.
/// @dev The timestamp comes from the block and every other field from the event, as the guardians
///      take them, except the emitter chain: the guardians use the chain id set in their own
///      configuration, and this script uses the core's `chainId()`. The two are equal on a real
///      core; on a stand-in the deployer chose it. `MessageToWormholeForkTest` rebuilds a real
///      Ethereum message this way. The message is signed for the core's current guardian set.
///      The key comes from `TEST_GUARDIAN_KEY`. `VALID_ON_CORE` reports whether the core itself
///      accepts the signed message: false when the key is not the core's test guardian, or the
///      core is a real one.
///
///      Outputs: VAA=<hex>, MESSAGE_ID=<bytes32>, VALID_ON_CORE=<bool>
///
///      Call shape, from `bridge/`:
///        TEST_GUARDIAN_KEY=... forge script script/SignPublishedMessage.s.sol \
///          --sig "run(address,uint256,address,uint64)" $WORMHOLE $L1_BLOCK $EMITTER $SEQUENCE \
///          --rpc-url $L1_RPC
contract SignPublishedMessage is Script {
    function run(address core, uint256 blockNumber, address emitter, uint64 sequence) external {
        (bytes memory vaa, IWormhole.VM memory parsed, bool valid, string memory reason) =
            signPublished(core, blockNumber, emitter, sequence, vm.envUint("TEST_GUARDIAN_KEY"));

        console.log("VAA=%s", vm.toString(vaa));
        console.log("MESSAGE_ID=%s", vm.toString(parsed.hash));
        console.log("VALID_ON_CORE=%s", valid);
        if (!valid) console.log("The core rejects it: %s", reason);
    }

    /// @notice What `run` does, returned instead of printed: the signed message for the one
    ///         `emitter` published with `sequence` in `blockNumber`, and the core's verdict on it.
    function signPublished(
        address core,
        uint256 blockNumber,
        address emitter,
        uint64 sequence,
        uint256 key
    )
        public
        returns (bytes memory vaa, IWormhole.VM memory parsed, bool valid, string memory reason)
    {
        vaa = signForCore(core, key, observe(core, blockNumber, emitter, sequence));
        (parsed, valid, reason) = IWormholeCoreViews(core).parseAndVerifyVM(vaa);
    }

    /// @notice The body the guardians sign for the message `emitter` published with `sequence`.
    /// @dev Reads the event with `eth_getLogs`, then moves the fork to `blockNumber` for its time.
    ///      Later reads of the core, such as its guardian set, are then at that block too.
    function observe(
        address core,
        uint256 blockNumber,
        address emitter,
        uint64 sequence
    )
        public
        returns (bytes memory body)
    {
        bytes32[] memory topics = new bytes32[](2);
        topics[0] = IWormholePublisher.LogMessagePublished.selector;
        topics[1] = bytes32(uint256(uint160(emitter)));
        Vm.EthGetLogs[] memory logs = vm.eth_getLogs(blockNumber, blockNumber, core, topics);

        bytes memory eventData;
        uint256 found;
        for (uint256 i; i < logs.length; ++i) {
            (uint64 logged,,,) = abi.decode(logs[i].data, (uint64, uint32, bytes, uint8));
            if (logged != sequence) continue;
            eventData = logs[i].data;
            ++found;
        }
        require(found == 1, "no message with that emitter and sequence in that block");

        vm.rollFork(blockNumber);
        // The cheatcode, not `block.timestamp`: with `via_ir` the compiler may move a
        // `block.timestamp` read across the roll, but not a call. Wormhole timestamps are 32-bit
        // seconds, as the guardians write them.
        // forge-lint: disable-next-line(unsafe-typecast)
        body = bodyForCore(core, uint32(vm.getBlockTimestamp()), emitter, eventData);
    }

    /// @notice `bodyFromEvent` with the core's `chainId()` as the emitter chain.
    function bodyForCore(
        address core,
        uint32 timestamp,
        address emitter,
        bytes memory eventData
    )
        public
        view
        returns (bytes memory)
    {
        return bodyFromEvent(timestamp, IWormholePublisher(core).chainId(), emitter, eventData);
    }

    /// @notice The signed body for one `LogMessagePublished` event: timestamp(4) nonce(4)
    ///         emitterChain(2) emitter(32) sequence(8) consistencyLevel(1) payload.
    /// @param eventData The event's data: (sequence, nonce, payload, consistencyLevel).
    function bodyFromEvent(
        uint32 timestamp,
        uint16 emitterChain,
        address emitter,
        bytes memory eventData
    )
        public
        pure
        returns (bytes memory)
    {
        (uint64 sequence, uint32 nonce, bytes memory payload, uint8 consistencyLevel) =
            abi.decode(eventData, (uint64, uint32, bytes, uint8));
        return abi.encodePacked(
            timestamp, nonce, emitterChain, bytes32(uint256(uint160(emitter))), sequence, consistencyLevel, payload
        );
    }

    /// @notice `body` signed for the core's current guardian set, as `sign` does.
    function signForCore(address core, uint256 key, bytes memory body) public view returns (bytes memory) {
        return sign(key, IWormholeCoreViews(core).getCurrentGuardianSetIndex(), body);
    }

    /// @notice `body` as a version 1 signed message with one signature, from guardian 0 of
    ///         `guardianSetIndex`, over `keccak256(keccak256(body))`.
    function sign(uint256 key, uint32 guardianSetIndex, bytes memory body) public pure returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(key, keccak256(abi.encodePacked(keccak256(body))));
        // v is stored as 0 or 1
        return abi.encodePacked(uint8(1), guardianSetIndex, uint8(1), uint8(0), r, s, v - 27, body);
    }
}
