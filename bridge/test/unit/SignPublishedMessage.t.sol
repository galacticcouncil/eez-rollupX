// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test, Vm} from "forge-std/Test.sol";

import {IWormhole} from "../../src/interfaces/IWormhole.sol";
import {WORMHOLE_FINALIZED} from "../../src/interfaces/IWormholePublisher.sol";
import {SignPublishedMessage} from "../../script/SignPublishedMessage.s.sol";
import {TestWormholeCore} from "../mocks/TestWormholeCore.sol";

/// @notice `SignPublishedMessage` takes the emitter chain and the guardian set from the core it is
///         given, here a stand-in for Hydration's core (Wormhole chain 73) with guardian set 5.
///         The other tests use chain 2, where a signer that always wrote 2 would pass.
contract SignPublishedMessageTest is Test {
    uint256 internal constant TEST_GUARDIAN_KEY = 0x7E57;

    function test_signsForTheCoresChainAndGuardianSet() public {
        address[] memory guardians = new address[](1);
        guardians[0] = vm.addr(TEST_GUARDIAN_KEY);
        TestWormholeCore core = new TestWormholeCore(guardians, 5, 73, 0);

        vm.recordLogs();
        uint64 sequence = core.publishMessage(9, "to the L2", WORMHOLE_FINALIZED);
        Vm.Log[] memory logs = vm.getRecordedLogs();
        assertEq(logs.length, 1);

        SignPublishedMessage signer = new SignPublishedMessage();
        bytes memory body = signer.bodyForCore(address(core), uint32(block.timestamp), address(this), logs[0].data);
        (IWormhole.VM memory parsed, bool valid, string memory reason) =
            core.parseAndVerifyVM(signer.signForCore(address(core), TEST_GUARDIAN_KEY, body));

        assertTrue(valid, reason);
        assertEq(parsed.emitterChainId, 73);
        assertEq(parsed.guardianSetIndex, 5);
        assertEq(parsed.emitterAddress, bytes32(uint256(uint160(address(this)))));
        assertEq(parsed.sequence, sequence);
        assertEq(parsed.nonce, 9);
        assertEq(parsed.payload, bytes("to the L2"));
    }
}
