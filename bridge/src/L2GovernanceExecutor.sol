// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {DeliveryReceipt} from "./DeliveryReceipt.sol";
import {IProxyRegistry} from "./interfaces/IProxyRegistry.sol";

/// @title L2GovernanceExecutor
/// @notice The account that acts on the L2 for the rollup's L1 `GovernanceExecutor`: for Hydration
///         OpenGov, and for the Technical Committee's 30-day recovery operations. L2 contracts
///         make it their owner, admin or ProxyAdmin owner. It runs the calls of each operation
///         delivered to it, once.
/// @dev Accepts calls only from the EEZ proxy that represents `L1_GOVERNANCE_EXECUTOR` on
///      Ethereum. Approval, delay, veto and expiry are settled on L1 before the call arrives; this
///      contract checks only the caller, the call count and that the operation has not run.
///      The record of run operations lives here, not on L1. If a transaction makes the L1 -> L2
///      call inside a frame that it reverts afterwards, EEZ composes the call as a lookup: it
///      signs the predicted `DELIVERED` and nothing runs here. Another transaction later in the
///      same L1 block can make the identical call and consume that entry, getting `DELIVERED`
///      with nothing run. So only `executed` proves that an operation ran, and the L1 caller must
///      leave an operation deliverable again after a delivery that returned `DELIVERED`. The
///      current executor's `execute` does not: it marks the operation done on L1.
///      Has no owner and no settings. Replacing it means an operation whose calls hand each
///      contract to the new account.
contract L2GovernanceExecutor {
    uint64 internal constant L1_ROLLUP_ID = 0;
    /// @notice The most calls an operation can carry, as in a Hydration governance action.
    uint256 public constant MAX_CALLS = 16;

    struct Call {
        address target;
        uint256 value;
        bytes data;
    }

    /// @notice The EEZ manager on the L2 (`EEZL2`), which records which proxy represents whom.
    IProxyRegistry public immutable EEZ_L2;
    /// @notice The L1 governance executor whose EEZ proxy may deliver operations.
    address public immutable L1_GOVERNANCE_EXECUTOR;

    /// @notice Operations whose calls have all run here, by the id the L1 caller passed.
    mapping(bytes32 operationId => bool) public executed;

    error ZeroAddress();
    error NotFromL1Governance();
    error AlreadyExecuted(bytes32 operationId);
    error InvalidCallCount(uint256 count);
    error CallFailed(uint256 index, bytes reason);

    event OperationExecuted(bytes32 indexed operationId);

    constructor(address eezL2, address l1GovernanceExecutor) {
        if (eezL2 == address(0) || l1GovernanceExecutor == address(0)) revert ZeroAddress();
        EEZ_L2 = IProxyRegistry(eezL2);
        L1_GOVERNANCE_EXECUTOR = l1GovernanceExecutor;
    }

    /// @notice Run an operation's calls as this account, all or none.
    /// @dev A call that fails, including by running out of gas, reverts the whole delivery and the
    ///      `executed` record, so the operation can be delivered again. A target that tolerates a
    ///      failed inner call can instead succeed with less effect, and the operation then counts
    ///      as run.
    ///      Gas: a delivery relayed from L1 runs in a native L2 transaction whose gas the node
    ///      sets, at most 16,777,216 (EIP-7825), of which loading the execution table uses an
    ///      amount that grows with the size of `data`. A delivery made from inside another
    ///      cross-chain call runs with the gas its caller's frame has left.
    /// @param operationId Chosen by the L1 caller. Each id runs at most once.
    /// @param data `abi.encode(Call[])` with 1 to `MAX_CALLS` calls, run in order. A call's
    ///        `value` comes from this account's own balance. A call to an address without code
    ///        succeeds and does nothing, including an L1 contract's EEZ proxy that has not been
    ///        created yet.
    /// @return receipt `DeliveryReceipt.DELIVERED`.
    function executeFromL1(bytes32 operationId, bytes calldata data) external returns (bytes32 receipt) {
        (bool isProxy, address source, uint64 rollupId) = EEZ_L2.authorizedProxies(msg.sender);
        if (!isProxy || source != L1_GOVERNANCE_EXECUTOR || rollupId != L1_ROLLUP_ID) revert NotFromL1Governance();
        if (executed[operationId]) revert AlreadyExecuted(operationId);
        Call[] memory calls = abi.decode(data, (Call[]));
        if (calls.length == 0 || calls.length > MAX_CALLS) revert InvalidCallCount(calls.length);

        executed[operationId] = true;
        for (uint256 i; i < calls.length; ++i) {
            (bool ok, bytes memory ret) = calls[i].target.call{value: calls[i].value}(calls[i].data);
            if (!ok) revert CallFailed(i, ret);
        }
        emit OperationExecuted(operationId);
        return DeliveryReceipt.DELIVERED;
    }

    /// @notice Funds for calls that carry value.
    receive() external payable {}
}
