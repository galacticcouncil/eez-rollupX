// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {HydrationMessage} from "../../src/HydrationMessage.sol";
import {L1Inbox} from "../../src/L1Inbox.sol";
import {IL1Inbox} from "../../src/interfaces/IMessaging.sol";
import {IWormhole} from "../../src/interfaces/IWormhole.sol";
import {RecordingReceiver} from "../mocks/RecordingReceiver.sol";
import {MessageTestBase} from "../integration/MessageTestBase.sol";

/// @dev The deployed core's guardian-set views, used only to check the test's storage edit.
interface IWormholeGuardians {
    struct GuardianSet {
        address[] keys;
        uint32 expirationTime;
    }

    function getCurrentGuardianSetIndex() external view returns (uint32);
    function getGuardianSet(uint32 index) external view returns (GuardianSet memory);
}

/// @notice `L1Inbox` against the real Wormhole core on a copy of Ethereum mainnet, with the EEZ
///         contracts deployed into the copy. Needs `ETH_RPC_URL` (an Ethereum mainnet RPC that
///         serves block `FORK_BLOCK`); without it every test here is reported as skipped.
contract MessageInboxForkTest is MessageTestBase {
    /// @dev Wormhole core on Ethereum mainnet.
    address internal constant CORE = 0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B;
    /// @dev Guardian set 7 (19 guardians, quorum 13) is current at this block.
    uint256 internal constant FORK_BLOCK = 26_627_735;
    /// @dev Hydration's governance dispatcher, the sender of the fixture message.
    bytes32 internal constant GOVERNANCE_DISPATCHER =
        bytes32(uint256(uint160(0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0)));
    /// @dev Slot of `guardianSets` in the core's storage (after the two-slot `Provider` struct).
    uint256 internal constant GUARDIAN_SETS_SLOT = 2;

    bool internal forked;

    function setUp() public override {
        string memory rpc = vm.envOr("ETH_RPC_URL", string(""));
        forked = bytes(rpc).length != 0;
        if (forked) vm.createSelectFork(rpc, FORK_BLOCK); // first, so EEZ deploys into the copy
        super.setUp();
        if (!forked) return;
        inbox = new L1Inbox(CORE, address(rollups), L2_ROLLUP_ID, L2_CHAIN);
        app = new RecordingReceiver(address(managerL2), address(inbox));
    }

    modifier onFork() {
        vm.skip(!forked);
        _;
    }

    /// @dev A real message from Hydration, signed by 13 of the 19 real guardians. It is a
    ///      governance action, not an L2 message, so the inbox stops at the format check: every
    ///      check before it, including the real core's signature check, passed.
    function test_fork_aRealHydrationMessagePassesTheRealGuardianCheck() public onFork {
        bytes memory vaa = vm.parseBytes(vm.readLine("test/fixtures/hydration-governance-message.hex"));
        (IWormhole.VM memory parsed, bool valid, string memory reason) = IWormhole(CORE).parseAndVerifyVM(vaa);
        assertTrue(valid, reason);
        assertEq(parsed.emitterChainId, HydrationMessage.HYDRATION_WORMHOLE_CHAIN);
        assertEq(parsed.emitterAddress, GOVERNANCE_DISPATCHER);
        assertEq(parsed.consistencyLevel, HydrationMessage.FINALIZED);
        assertEq(parsed.signatures.length, 13);

        vm.expectRevert(HydrationMessage.NotAnL2Message.selector);
        inbox.relayMessage(vaa);
    }

    function test_fork_aTamperedMessageFailsTheRealGuardianCheck() public onFork {
        bytes memory vaa = vm.parseBytes(vm.readLine("test/fixtures/hydration-governance-message.hex"));
        vaa[vaa.length - 1] ^= bytes1(0x01);
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.InvalidMessage.selector, "VM signature invalid"));
        inbox.relayMessage(vaa);
    }

    function test_fork_aMessageSignedByATestKeyFailsTheRealGuardianCheck() public onFork {
        uint32 current = IWormholeGuardians(CORE).getCurrentGuardianSetIndex();
        (bytes memory vaa,) = _testSigned(current, _payload(address(app), ""));
        vm.expectRevert(abi.encodeWithSelector(IL1Inbox.InvalidMessage.selector, "no quorum"));
        inbox.relayMessage(vaa);
    }

    /// @dev The full path with the real core's verification code: the test replaces the current
    ///      guardian set with one test key in the copy's storage, signs an L2 message with it and
    ///      relays it through EEZ to the app.
    function test_fork_aMessageRelaysThroughTheRealCoreToTheL2App() public onFork {
        uint32 current = IWormholeGuardians(CORE).getCurrentGuardianSetIndex();
        _replaceGuardianSet(current, vm.addr(_testKey()));

        bytes memory data = abi.encode("through the real core");
        (bytes memory vaa, bytes32 id) = _testSigned(current, _payload(address(app), data));
        _relay(vaa, id, HYDRATION_APP, address(app), data);
        assertEq(app.lastSender(), HYDRATION_APP);
        assertEq(app.lastData(), data);
    }

    // ── Helpers ─────────────────────────────────────────────────────────────────────────────────

    function _testKey() internal pure returns (uint256) {
        return 0x7E57;
    }

    function _testSigned(uint32 guardianSet, bytes memory payload) internal returns (bytes memory, bytes32) {
        uint256[] memory keys = new uint256[](1);
        keys[0] = _testKey();
        return _signedMessage(
            keys,
            guardianSet,
            HydrationMessage.HYDRATION_WORMHOLE_CHAIN,
            HYDRATION_APP,
            HydrationMessage.FINALIZED,
            payload
        );
    }

    /// @dev Writes `guardianSets[index].keys = [guardian]`, first checking that the slot holds the
    ///      real set's key count, so a different storage layout fails here instead of passing.
    function _replaceGuardianSet(uint32 index, address guardian) internal {
        bytes32 setSlot = keccak256(abi.encode(uint256(index), GUARDIAN_SETS_SLOT));
        uint256 realCount = IWormholeGuardians(CORE).getGuardianSet(index).keys.length;
        assertEq(uint256(vm.load(CORE, setSlot)), realCount);
        assertEq(realCount, 19);

        vm.store(CORE, setSlot, bytes32(uint256(1)));
        vm.store(CORE, keccak256(abi.encode(setSlot)), bytes32(uint256(uint160(guardian))));
        address[] memory keys = IWormholeGuardians(CORE).getGuardianSet(index).keys;
        assertEq(keys.length, 1);
        assertEq(keys[0], guardian);
    }
}
