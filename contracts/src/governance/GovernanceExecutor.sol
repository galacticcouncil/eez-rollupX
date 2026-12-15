// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {AuthorityRegistry} from "./AuthorityRegistry.sol";

/// @notice Timelocked L1 calls from governance or the Technical Committee.
/// @dev Only the committee can accelerate an exact call queued by governance.
/// Neither role can accelerate committee recovery. No ETH is forwarded.
contract GovernanceExecutor {
    enum Origin {
        Governance,
        Committee
    }

    struct Operation {
        Origin origin;
        uint64 authorityEpoch;
        uint64 nonce;
        bytes32 sourceDomain;
        address target;
        bytes32 calldataHash;
    }

    enum Status {
        Unset,
        Scheduled,
        Cancelled,
        Executed
    }

    struct Entry {
        Status status;
        uint64 notBefore;
    }

    bytes32 public constant DOMAIN = keccak256("HYDRATION_EEZ_GOVERNANCE_V2");
    uint64 public constant COMMITTEE_DELAY = 30 days;
    uint64 public constant EXECUTION_GRACE_PERIOD = 7 days;
    address public immutable EEZ_REGISTRY;
    uint64 public immutable ROLLUP_ID;
    uint64 public immutable MIN_DELAY;
    AuthorityRegistry public immutable AUTHORITY_REGISTRY;

    mapping(bytes32 operationId => Entry) public entries;
    mapping(Origin origin => mapping(uint64 epoch => mapping(uint64 nonce => bool used))) public nonceUsed;
    bool private executing;

    error InvalidConfiguration();
    error Unauthorized();
    error WrongAuthority();
    error InvalidTarget();
    error NonceAlreadyUsed();
    error NotScheduled();
    error NotReady();
    error Expired();
    error CalldataMismatch();
    error ReentrantExecution();
    error TargetCallFailed(bytes reason);

    event OperationScheduled(
        bytes32 indexed operationId,
        Origin indexed origin,
        uint64 indexed epoch,
        Operation operation,
        bytes data,
        uint64 notBefore,
        uint64 expiresAt
    );
    event OperationCancelled(bytes32 indexed operationId, address indexed cancelledBy);
    event OperationFastTracked(bytes32 indexed operationId, address indexed committee);
    event OperationExecuted(bytes32 indexed operationId);

    constructor(
        address eezRegistry,
        uint64 rollupId,
        address authority,
        bytes32 sourceDomain,
        address committee,
        uint64 minDelay
    ) {
        if (
            eezRegistry.code.length == 0 || rollupId == 0 || minDelay == 0
                || minDelay > COMMITTEE_DELAY - EXECUTION_GRACE_PERIOD
        ) revert InvalidConfiguration();
        EEZ_REGISTRY = eezRegistry;
        ROLLUP_ID = rollupId;
        MIN_DELAY = minDelay;
        AUTHORITY_REGISTRY = new AuthorityRegistry(address(this), authority, sourceDomain, committee);
    }

    /// @notice Each origin has its own nonce space within the current epoch.
    function hashOperation(Operation memory operation) public view returns (bytes32) {
        return keccak256(abi.encode(DOMAIN, block.chainid, address(this), EEZ_REGISTRY, ROLLUP_ID, operation));
    }

    /// @notice Publish the exact payload and start the review period on L1 inclusion.
    function schedule(Operation calldata operation, bytes calldata data) external returns (bytes32 operationId) {
        bool recovery = operation.origin == Origin.Committee;
        address proposer = recovery ? AUTHORITY_REGISTRY.technicalCommittee() : AUTHORITY_REGISTRY.authority();
        if (msg.sender != proposer) revert Unauthorized();
        _checkEpoch(operation);
        if (operation.target == address(this) || operation.target.code.length == 0) revert InvalidTarget();
        if (keccak256(data) != operation.calldataHash) revert CalldataMismatch();
        if (nonceUsed[operation.origin][operation.authorityEpoch][operation.nonce]) revert NonceAlreadyUsed();
        nonceUsed[operation.origin][operation.authorityEpoch][operation.nonce] = true;
        operationId = hashOperation(operation);
        uint64 ready = uint64(block.timestamp) + (recovery ? COMMITTEE_DELAY : MIN_DELAY);
        entries[operationId] = Entry(Status.Scheduled, ready);
        emit OperationScheduled(
            operationId,
            operation.origin,
            operation.authorityEpoch,
            operation,
            data,
            ready,
            ready + EXECUTION_GRACE_PERIOD
        );
    }

    /// @notice Either role can withdraw its own call or veto the other role's pending call.
    /// @dev Cancellation has no target call and never enters the queue. The committee
    /// cannot veto a governance cancellation. The nonce stays consumed.
    function cancel(Operation calldata operation) external {
        if (msg.sender != AUTHORITY_REGISTRY.authority() && msg.sender != AUTHORITY_REGISTRY.technicalCommittee()) {
            revert Unauthorized();
        }
        bytes32 operationId = _pending(operation);
        entries[operationId].status = Status.Cancelled;
        emit OperationCancelled(operationId, msg.sender);
    }

    /// @notice Permissionless at maturity. An early committee execution consumes
    /// the original governance operation in the same transaction.
    function execute(Operation calldata operation, bytes calldata data) external returns (bytes memory result) {
        if (executing) revert ReentrantExecution();
        bytes32 operationId = _pending(operation);
        if (block.timestamp < entries[operationId].notBefore) {
            if (operation.origin != Origin.Governance || msg.sender != AUTHORITY_REGISTRY.technicalCommittee()) {
                revert NotReady();
            }
            emit OperationFastTracked(operationId, msg.sender);
        }
        if (keccak256(data) != operation.calldataHash) revert CalldataMismatch();
        if (operation.target.code.length == 0) revert InvalidTarget();

        entries[operationId].status = Status.Executed;
        executing = true;
        (bool success, bytes memory output) = operation.target.call(data);
        if (!success) revert TargetCallFailed(output);
        executing = false;
        emit OperationExecuted(operationId);
        return output;
    }

    function _pending(Operation calldata operation) private view returns (bytes32 operationId) {
        _checkEpoch(operation);
        operationId = hashOperation(operation);
        Entry storage entry = entries[operationId];
        if (entry.status != Status.Scheduled) revert NotScheduled();
        if (block.timestamp >= entry.notBefore + EXECUTION_GRACE_PERIOD) revert Expired();
    }

    function _checkEpoch(Operation calldata operation) private view {
        if (
            operation.authorityEpoch != AUTHORITY_REGISTRY.epoch()
                || operation.sourceDomain != AUTHORITY_REGISTRY.sourceDomain()
        ) revert WrongAuthority();
    }
}
