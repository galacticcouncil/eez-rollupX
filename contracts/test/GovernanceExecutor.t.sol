// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {RollupDeployment} from "./utils/RollupDeployment.sol";
import {OwnableUpgradeable as Ownable} from "@openzeppelin/contracts-upgradeable/access/OwnableUpgradeable.sol";
import {EEZ} from "eez-core-protocol/src/EEZ.sol";
import {Rollup} from "eez-core-protocol/src/rollupContract/Rollup.sol";
import {ECDSAProofSystem} from "../src/ECDSAProofSystem.sol";
import {AuthorityRegistry} from "../src/governance/AuthorityRegistry.sol";
import {GovernanceExecutor} from "../src/governance/GovernanceExecutor.sol";

/// @notice Real EEZ/Rollup ownership handoff, with no mocked governance permissions.
contract GovernanceExecutorTest is Test {
    address private committee;
    address private constant AUTHORITY = address(0xA11CE);
    address private constant NEXT_AUTHORITY = address(0xB0B);
    bytes32 private constant SOURCE = keccak256("alpha bootstrap authority");
    bytes32 private constant NEXT_SOURCE = keccak256("native governance adapter");
    bytes32 private constant NEW_KEY = keccak256("version two");
    uint64 private constant DELAY = 1 days;

    EEZ private eez;
    Rollup private manager;
    ECDSAProofSystem private proofSystem;
    GovernanceExecutor private executor;
    AuthorityRegistry private registry;

    function setUp() external {
        vm.warp(1_000_000);
        committee = makeAddr("TC");
        vm.etch(committee, hex"00");
        eez = RollupDeployment.deployEEZ(address(0xCAFE), address(this));
        proofSystem = new ECDSAProofSystem(address(0x51));
        address[] memory systems = new address[](1);
        systems[0] = address(proofSystem);
        bytes32[] memory keys = new bytes32[](1);
        keys[0] = bytes32(uint256(0x51));
        manager = RollupDeployment.deploy(address(eez), address(this), 1, systems, keys);
        uint64 rollupId = eez.registerRollup(address(manager), keccak256("initial root"));
        executor = new GovernanceExecutor(address(eez), rollupId, AUTHORITY, SOURCE, committee, DELAY);
        registry = executor.AUTHORITY_REGISTRY();
        manager.transferOwnership(address(executor));
    }

    function testOwnershipHandoffAndConfiguration() external view {
        assertEq(manager.owner(), address(executor));
        assertEq(registry.CONTROLLER(), address(executor));
        assertEq(registry.authority(), AUTHORITY);
        assertEq(registry.sourceDomain(), SOURCE);
        assertEq(registry.epoch(), 1);
        assertEq(executor.EEZ_REGISTRY(), address(eez));
        assertEq(executor.ROLLUP_ID(), manager.rollupId());
        assertEq(executor.MIN_DELAY(), DELAY);
    }

    function testPublicQueueAndCommitteeFastTrackExactGovernanceCall() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        bytes32 id = executor.hashOperation(op);
        uint64 ready = uint64(block.timestamp + DELAY);
        vm.expectEmit(address(executor));
        emit GovernanceExecutor.OperationScheduled(id, op.origin, op.authorityEpoch, op, data, ready, ready + 7 days);
        _schedule(op, data);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.CalldataMismatch.selector);
        executor.execute(op, hex"00");
        vm.expectEmit(address(executor));
        emit GovernanceExecutor.OperationFastTracked(id, committee);
        vm.prank(committee);
        executor.execute(op, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
        vm.warp(ready);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
    }

    function testOriginBindsProposerAndSeparatesNonces() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.schedule(op, data);
        bytes32 id = _schedule(op, data);
        op.origin = GovernanceExecutor.Origin.Committee;
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.schedule(op, data);
        vm.prank(committee);
        bytes32 recovery = executor.schedule(op, data);
        assertNotEq(recovery, id);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.NonceAlreadyUsed.selector);
        executor.schedule(op, data);
    }

    function _recovery() private returns (GovernanceExecutor.Operation memory op, bytes memory data) {
        (op, data) = _keyOperation(1);
        op.origin = GovernanceExecutor.Origin.Committee;
        vm.prank(committee);
        executor.schedule(op, data);
    }

    function testCommitteeRecoveryRequiresFullThirtyDaysEvenWithBothRoles() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _recovery();
        uint256 ready = block.timestamp + 30 days;
        vm.warp(ready - 1);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.warp(ready);
        executor.execute(op, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
    }

    function testCommitteeRecoveryExpiresAfterSevenDayGrace() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _recovery();
        vm.warp(block.timestamp + 37 days);
        vm.expectRevert(GovernanceExecutor.Expired.selector);
        executor.execute(op, data);
    }

    function testGovernanceVetoIsImmediateAndCannotBeOverridden() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _recovery();
        vm.prank(AUTHORITY);
        executor.cancel(op);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.cancel(op);
        vm.warp(block.timestamp + 30 days);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
    }

    function testCommitteeCanVetoGovernanceOrWithdrawRecoveryUntilExecution() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        vm.prank(committee);
        executor.cancel(op);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
        (op, data) = _recovery();
        vm.prank(committee);
        executor.cancel(op);
        assertEq(uint256(_status(executor.hashOperation(op))), uint256(GovernanceExecutor.Status.Cancelled));
    }

    function testOnlyDistinctCommitteeContractAndBoundedDelay() external {
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        new GovernanceExecutor(address(eez), 1, AUTHORITY, SOURCE, address(0xBAD), DELAY);
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        new GovernanceExecutor(address(eez), 1, committee, SOURCE, committee, DELAY);
        vm.expectRevert(GovernanceExecutor.InvalidConfiguration.selector);
        new GovernanceExecutor(address(eez), 1, AUTHORITY, SOURCE, committee, 23 days + 1);
        vm.prank(address(executor));
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        registry.rotateAuthority(committee, SOURCE);
    }

    function testCommitteeRotationInvalidatesBothQueuesAndRevokesOldRole() external {
        (GovernanceExecutor.Operation memory recovery, bytes memory data) = _recovery();
        (GovernanceExecutor.Operation memory old,) = _keyOperation(1);
        _schedule(old, data);
        address next = makeAddr("new TC");
        vm.etch(next, hex"00");
        bytes memory rotation = abi.encodeCall(registry.rotateCommittee, (next));
        GovernanceExecutor.Operation memory op = _operation(2, address(registry), rotation);
        _schedule(op, rotation);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, rotation);
        assertEq(registry.technicalCommittee(), next);
        assertEq(registry.epoch(), 2);
        vm.expectRevert(GovernanceExecutor.WrongAuthority.selector);
        executor.execute(recovery, data);
        vm.expectRevert(GovernanceExecutor.WrongAuthority.selector);
        executor.execute(old, data);
        (op, data) = _keyOperation(1);
        _schedule(op, data);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.cancel(op);
        vm.prank(committee);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.prank(next);
        executor.execute(op, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
    }

    function testPermissionlessExecutionAfterDelay() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        bytes32 id = _schedule(op, data);
        assertEq(uint256(_status(id)), uint256(GovernanceExecutor.Status.Scheduled));
        assertEq(manager.verificationKey(address(proofSystem)), bytes32(uint256(0x51)));
        vm.warp(block.timestamp + DELAY);
        vm.prank(address(0xF00D));
        executor.execute(op, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
        assertEq(uint256(_status(id)), uint256(GovernanceExecutor.Status.Executed));
    }

    function testFormerOwnerAndAuthorityCannotBypassDelay() external {
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, address(this)));
        manager.updateVerificationKey(address(proofSystem), NEW_KEY);
        vm.prank(AUTHORITY);
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, AUTHORITY));
        manager.setThreshold(0);
    }

    function testRejectsUnauthorizedScheduleAndCancellation() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.schedule(op, data);
        _schedule(op, data);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.cancel(op);
    }

    function testRejectsEarlyAndExpiredExecutionAtExactBoundaries() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY - 1);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
        vm.warp(1_000_000 + DELAY + 7 days);
        vm.expectRevert(GovernanceExecutor.Expired.selector);
        executor.execute(op, data);
    }

    function testExecutesImmediatelyBeforeExpiry() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY + 7 days - 1);
        executor.execute(op, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
    }

    function testCancellationIsTerminalAndNonceCannotBeReused() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        bytes32 id = _schedule(op, data);
        vm.prank(AUTHORITY);
        executor.cancel(op);
        assertEq(uint256(_status(id)), uint256(GovernanceExecutor.Status.Cancelled));
        vm.warp(block.timestamp + DELAY);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.NonceAlreadyUsed.selector);
        executor.schedule(op, data);
    }

    function testCannotCancelExecutedOperation() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, data);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.cancel(op);
    }

    function testExecutionReplayRejected() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, data);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
    }

    function testNonceCannotScheduleDifferentPayload() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        data = bytes("different payload");
        op.calldataHash = keccak256(data);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.NonceAlreadyUsed.selector);
        executor.schedule(op, data);
    }

    function testRejectsUnscheduledAndChangedOperation() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        op.nonce += 1;
        vm.expectRevert(GovernanceExecutor.NotScheduled.selector);
        executor.execute(op, data);
    }

    function testRejectsChangedCalldata() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        vm.expectRevert(GovernanceExecutor.CalldataMismatch.selector);
        executor.execute(op, abi.encodeCall(manager.setThreshold, (0)));
    }

    function testRejectsWrongEpochAndSourceDomain() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        op.authorityEpoch = 2;
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.WrongAuthority.selector);
        executor.schedule(op, data);
        op.authorityEpoch = 1;
        op.sourceDomain = NEXT_SOURCE;
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.WrongAuthority.selector);
        executor.schedule(op, data);
    }

    function _status(bytes32 id) private view returns (GovernanceExecutor.Status result) {
        (result,) = executor.entries(id);
    }

    function testQueueRejectsUnpublishedPayloadAndDerivesWindow() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        vm.expectRevert(GovernanceExecutor.CalldataMismatch.selector);
        _schedule(op, hex"00");
        bytes32 id = _schedule(op, data);
        (, uint64 ready) = executor.entries(id);
        assertEq(ready, block.timestamp + DELAY);
    }

    function testRejectsEOAAndSelfTargets() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        op.target = AUTHORITY;
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.InvalidTarget.selector);
        executor.schedule(op, data);
        op.target = address(executor);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.InvalidTarget.selector);
        executor.schedule(op, data);
    }

    function testTargetWithoutCodeCannotExecute() external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        vm.etch(op.target, hex"");
        vm.expectRevert(GovernanceExecutor.InvalidTarget.selector);
        executor.execute(op, data);
    }

    function testHashSeparatedAcrossChainsExecutorsRegistriesAndRollups() external {
        (GovernanceExecutor.Operation memory op,) = _keyOperation(1);
        bytes32 id = executor.hashOperation(op);
        vm.chainId(block.chainid + 1);
        assertNotEq(executor.hashOperation(op), id);
        vm.chainId(block.chainid - 1);
        GovernanceExecutor other = new GovernanceExecutor(address(eez), 1, AUTHORITY, SOURCE, committee, DELAY);
        assertNotEq(other.hashOperation(op), id);
        // Explicitly pin the hash preimage: registry and rollup are domain fields,
        // rather than relying on different deployed executor addresses alone.
        assertEq(id, _hashAt(op, address(eez), manager.rollupId()));
        assertNotEq(id, _hashAt(op, address(0x1234), manager.rollupId()));
        assertNotEq(id, _hashAt(op, address(eez), manager.rollupId() + 1));
    }

    function testTargetFailureRollsBackAndCanRetry() external {
        RetryTarget target = new RetryTarget();
        bytes memory data = abi.encodeCall(target.invoke, ());
        GovernanceExecutor.Operation memory op = _operation(1, address(target), data);
        bytes32 id = _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        vm.expectRevert(
            abi.encodeWithSelector(
                GovernanceExecutor.TargetCallFailed.selector, abi.encodeWithSignature("Error(string)", "try later")
            )
        );
        executor.execute(op, data);
        assertEq(uint256(_status(id)), uint256(GovernanceExecutor.Status.Scheduled));
        target.allow();
        assertEq(abi.decode(executor.execute(op, data), (uint256)), 42);
    }

    function testReentrancyCannotExecuteAnotherReadyOperation() external {
        (GovernanceExecutor.Operation memory inner, bytes memory data) = _keyOperation(1);
        _schedule(inner, data);
        ReentrantTarget target = new ReentrantTarget(executor, inner, data);
        GovernanceExecutor.Operation memory outer = _operation(2, address(target), abi.encodeCall(target.invoke, ()));
        _schedule(outer, abi.encodeCall(target.invoke, ()));
        vm.warp(block.timestamp + DELAY);
        executor.execute(outer, abi.encodeCall(target.invoke, ()));
        assertEq(target.failure(), GovernanceExecutor.ReentrantExecution.selector);
        assertEq(manager.verificationKey(address(proofSystem)), bytes32(uint256(0x51)));
        executor.execute(inner, data);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
    }

    function testRotationRequiresDelayAndInvalidatesAllOldOperations() external {
        (GovernanceExecutor.Operation memory stale, bytes memory staleData) = _keyOperation(1);
        _schedule(stale, staleData);
        bytes memory rotation = abi.encodeCall(registry.rotateAuthority, (NEXT_AUTHORITY, NEXT_SOURCE));
        GovernanceExecutor.Operation memory op = _operation(2, address(registry), rotation);
        _schedule(op, rotation);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, rotation);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, rotation);
        assertEq(registry.authority(), NEXT_AUTHORITY);
        assertEq(registry.sourceDomain(), NEXT_SOURCE);
        assertEq(registry.epoch(), 2);
        vm.expectRevert(GovernanceExecutor.WrongAuthority.selector);
        executor.execute(stale, staleData);
        vm.prank(AUTHORITY);
        vm.expectRevert(GovernanceExecutor.Unauthorized.selector);
        executor.schedule(stale, staleData);

        // Nonce 1 may be reused in epoch 2, but still requires a fresh complete delay.
        (GovernanceExecutor.Operation memory fresh, bytes memory freshData) = _keyOperation(1);
        vm.prank(NEXT_AUTHORITY);
        executor.schedule(fresh, freshData);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(fresh, freshData);
        vm.warp(block.timestamp + DELAY);
        executor.execute(fresh, freshData);
        assertEq(manager.verificationKey(address(proofSystem)), NEW_KEY);
    }

    function testDirectRotationRejectedEvenFromAuthority() external {
        vm.prank(AUTHORITY);
        vm.expectRevert(AuthorityRegistry.Unauthorized.selector);
        registry.rotateAuthority(NEXT_AUTHORITY, NEXT_SOURCE);
    }

    function testRetiredAuthorityAndDomainCannotBeReactivated() external {
        bytes memory rotation = abi.encodeCall(registry.rotateAuthority, (NEXT_AUTHORITY, NEXT_SOURCE));
        GovernanceExecutor.Operation memory op = _operation(1, address(registry), rotation);
        _schedule(op, rotation);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, rotation);
        assertTrue(registry.retiredAuthority(AUTHORITY));
        assertTrue(registry.retiredDomain(SOURCE));
        vm.prank(address(executor));
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        registry.rotateAuthority(AUTHORITY, keccak256("new label"));
        vm.prank(address(executor));
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        registry.rotateAuthority(address(0x1234), SOURCE);
    }

    function testCanRotateAdapterWithinSameSourceDomain() external {
        bytes memory rotation = abi.encodeCall(registry.rotateAuthority, (NEXT_AUTHORITY, SOURCE));
        GovernanceExecutor.Operation memory op = _operation(1, address(registry), rotation);
        _schedule(op, rotation);
        vm.warp(block.timestamp + DELAY);
        executor.execute(op, rotation);
        assertEq(registry.epoch(), 2);
        assertEq(registry.sourceDomain(), SOURCE);
        assertFalse(registry.retiredDomain(SOURCE));
        assertTrue(registry.retiredAuthority(AUTHORITY));
    }

    function testRejectsInvalidAuthorityAndConfiguration() external {
        vm.expectRevert(GovernanceExecutor.InvalidConfiguration.selector);
        new GovernanceExecutor(AUTHORITY, 1, AUTHORITY, SOURCE, committee, DELAY);
        vm.expectRevert(GovernanceExecutor.InvalidConfiguration.selector);
        new GovernanceExecutor(address(eez), 0, AUTHORITY, SOURCE, committee, DELAY);
        vm.expectRevert(GovernanceExecutor.InvalidConfiguration.selector);
        new GovernanceExecutor(address(eez), 1, AUTHORITY, SOURCE, committee, 0);
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        new GovernanceExecutor(address(eez), 1, address(0), SOURCE, committee, DELAY);
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        new GovernanceExecutor(address(eez), 1, AUTHORITY, bytes32(0), committee, DELAY);
        vm.prank(address(executor));
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        registry.rotateAuthority(address(executor), NEXT_SOURCE);
        vm.prank(address(executor));
        vm.expectRevert(AuthorityRegistry.InvalidAuthority.selector);
        registry.rotateAuthority(address(registry), NEXT_SOURCE);
    }

    function testFuzzPayloadBinding(bytes memory changedData) external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        vm.assume(keccak256(changedData) != keccak256(data));
        _schedule(op, data);
        vm.warp(block.timestamp + DELAY);
        vm.expectRevert(GovernanceExecutor.CalldataMismatch.selector);
        executor.execute(op, changedData);
    }

    function testFuzzEarlyExecution(uint64 timestamp) external {
        (GovernanceExecutor.Operation memory op, bytes memory data) = _keyOperation(1);
        _schedule(op, data);
        timestamp = uint64(bound(timestamp, block.timestamp, block.timestamp + DELAY - 1));
        vm.warp(timestamp);
        vm.expectRevert(GovernanceExecutor.NotReady.selector);
        executor.execute(op, data);
    }

    function _hashAt(
        GovernanceExecutor.Operation memory op,
        address registryAddress,
        uint64 rollupId
    )
        private
        view
        returns (bytes32)
    {
        return keccak256(abi.encode(executor.DOMAIN(), block.chainid, address(executor), registryAddress, rollupId, op));
    }

    function _schedule(GovernanceExecutor.Operation memory op, bytes memory data) private returns (bytes32) {
        vm.prank(AUTHORITY);
        return executor.schedule(op, data);
    }

    function _keyOperation(uint64 nonce)
        private
        view
        returns (GovernanceExecutor.Operation memory op, bytes memory data)
    {
        data = abi.encodeCall(manager.updateVerificationKey, (address(proofSystem), NEW_KEY));
        op = _operation(nonce, address(manager), data);
    }

    function _operation(
        uint64 nonce,
        address target,
        bytes memory data
    )
        private
        view
        returns (GovernanceExecutor.Operation memory)
    {
        return GovernanceExecutor.Operation({
            authorityEpoch: registry.epoch(),
            nonce: nonce,
            sourceDomain: registry.sourceDomain(),
            target: target,
            calldataHash: keccak256(data),
            origin: GovernanceExecutor.Origin.Governance
        });
    }
}

contract RetryTarget {
    bool private ready;

    function allow() external {
        ready = true;
    }

    function invoke() external view returns (uint256) {
        require(ready, "try later");
        return 42;
    }
}

contract ReentrantTarget {
    GovernanceExecutor private immutable executor;
    GovernanceExecutor.Operation private operation;
    bytes private data;
    bytes4 public failure;

    constructor(GovernanceExecutor governance, GovernanceExecutor.Operation memory op, bytes memory callData) {
        executor = governance;
        operation = op;
        data = callData;
    }

    function invoke() external {
        try executor.execute(operation, data) {
            revert("reentry succeeded");
        } catch (bytes memory reason) {
            failure = bytes4(reason);
            require(failure == GovernanceExecutor.ReentrantExecution.selector, "unexpected failure");
        }
    }
}
