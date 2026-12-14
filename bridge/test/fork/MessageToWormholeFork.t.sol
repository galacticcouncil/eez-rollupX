// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IWormhole} from "../../src/interfaces/IWormhole.sol";
import {SignPublishedMessage} from "../../script/SignPublishedMessage.s.sol";
import {WormholeCores} from "../../script/WormholeCores.sol";
import {IWormholeParser, MessageToWormholeTest} from "../integration/MessageToWormhole.t.sol";

/// @notice `MessageToWormholeTest` against the real Wormhole core on a copy of Ethereum mainnet,
///         with the EEZ contracts deployed into the copy. Needs `ETH_RPC_URL` (an Ethereum mainnet
///         RPC that serves block `FORK_BLOCK` and the logs of `ATTESTATION_BLOCK`); without it
///         `setUp` skips the suite, and Forge reports a single skipped `setUp()`.
/// @dev Shows that the deployed core accepts the call from an EEZ proxy and emits the message, and
///      that `SignPublishedMessage` builds the body the real guardians sign. It cannot show the
///      guardians signing a message published here.
contract MessageToWormholeForkTest is MessageToWormholeTest {
    /// @dev Wormhole core on Ethereum mainnet.
    address internal constant CORE = 0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B;
    uint256 internal constant FORK_BLOCK = 26_627_735;
    /// @dev The fixture `test/fixtures/ethereum-token-attestation.hex`: Wormhole message
    ///      2/000000000000000000000000<TOKEN_BRIDGE>/712187, a token attestation (token metadata,
    ///      no transfer) signed by 13 of the 19 guardians of set 7, as served by Wormholescan's
    ///      public API on 2026-12-14. Its event is in `ATTESTATION_BLOCK`.
    address internal constant TOKEN_BRIDGE = 0x3ee18B2214AFF97000D974cf647E7C347E8fa585;
    uint64 internal constant ATTESTATION_SEQUENCE = 712_187;
    uint256 internal constant ATTESTATION_BLOCK = 26_615_000;

    function setUp() public override {
        string memory rpc = vm.envOr("ETH_RPC_URL", string(""));
        vm.skip(bytes(rpc).length == 0);
        vm.createSelectFork(rpc, FORK_BLOCK); // first, so EEZ deploys into the copy
        super.setUp();
        assertEq(CORE, WormholeCores.ETHEREUM);
        assertEq(wormhole.messageFee(), 0, "the senders here pay no fee");
    }

    function _deployWormhole() internal pure override returns (address) {
        return CORE;
    }

    /// @dev Only the real guardians' signatures count on the real core: one test signature is
    ///      short of guardian set 7's quorum of 13.
    function _testGuardianVerdict() internal pure override returns (bool valid, string memory reason) {
        return (false, "no quorum");
    }

    /// @dev `SignPublishedMessage`, as its `run` does it, on a real message: it reads the event
    ///      from the chain and rebuilds the exact body the real guardians signed, so the message
    ///      id it prints for a test network is the one Wormhole would give the same message. It
    ///      signs for the core's guardian set, 7, and the core rejects the one test signature.
    function test_fork_signerRebuildsTheBodyTheGuardiansSigned() public {
        bytes memory real = vm.parseBytes(vm.readLine("test/fixtures/ethereum-token-attestation.hex"));
        (IWormhole.VM memory signed, bool valid, string memory reason) = IWormhole(CORE).parseAndVerifyVM(real);
        assertTrue(valid, reason);
        assertEq(signed.emitterAddress, bytes32(uint256(uint160(TOKEN_BRIDGE))));
        assertEq(signed.sequence, ATTESTATION_SEQUENCE);
        assertEq(signed.guardianSetIndex, 7);

        (, IWormhole.VM memory rebuilt, bool ours, string memory why) =
            new SignPublishedMessage().signPublished(CORE, ATTESTATION_BLOCK, TOKEN_BRIDGE, ATTESTATION_SEQUENCE, 1);

        assertEq(block.number, ATTESTATION_BLOCK);
        assertEq(rebuilt.hash, signed.hash);
        assertEq(rebuilt.timestamp, signed.timestamp);
        assertEq(rebuilt.emitterChainId, 2);
        assertEq(rebuilt.payload, signed.payload);
        assertEq(rebuilt.guardianSetIndex, 7);
        assertFalse(ours);
        assertEq(why, "no quorum");
    }

    /// @dev A block can hold several messages from one emitter, as when one post carries several
    ///      sends from the same L2 contract. The signer takes the requested sequence and refuses
    ///      one the block does not have. Block 26,615,165 holds Token Bridge sequences
    ///      712194 and 712195.
    function test_fork_signerPicksTheRequestedSequence() public {
        uint256 twoMessagesBlock = 26_615_165;
        bytes memory first = new SignPublishedMessage().observe(CORE, twoMessagesBlock, TOKEN_BRIDGE, 712_194);
        bytes memory second = new SignPublishedMessage().observe(CORE, twoMessagesBlock, TOKEN_BRIDGE, 712_195);
        assertEq(IWormholeParser(CORE).parseVM(new SignPublishedMessage().sign(1, 7, first)).sequence, 712_194);
        assertEq(IWormholeParser(CORE).parseVM(new SignPublishedMessage().sign(1, 7, second)).sequence, 712_195);

        SignPublishedMessage signer = new SignPublishedMessage();
        vm.expectRevert(bytes("no message with that emitter and sequence in that block"));
        signer.observe(CORE, ATTESTATION_BLOCK, TOKEN_BRIDGE, ATTESTATION_SEQUENCE + 1);
    }
}
