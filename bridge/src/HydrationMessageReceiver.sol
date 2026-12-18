// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {DeliveryReceipt} from "./DeliveryReceipt.sol";
import {IHydrationMessageReceiver} from "./interfaces/IMessaging.sol";
import {IProxyRegistry} from "./interfaces/IProxyRegistry.sol";

/// @title HydrationMessageReceiver
/// @notice Base for an L2 contract that receives messages from Hydration. It accepts a call only
///         from the EEZ proxy that represents `L1_INBOX` on Ethereum, accepts each message once,
///         then hands the message to `_onHydrationMessage` and returns the delivery receipt.
/// @dev The once-only record lives here, not in `L1Inbox`, because only a real delivery reaches
///      this function (see `L1Inbox.relayMessage`). A contract that implements
///      `IHydrationMessageReceiver` without this base must keep the same record.
///      The inheriting contract must still check `hydrationSender`: any Hydration contract can
///      send a message to any L2 contract.
abstract contract HydrationMessageReceiver is IHydrationMessageReceiver {
    uint64 internal constant L1_ROLLUP_ID = 0;

    /// @notice The EEZ manager on the L2 (`EEZL2`), which records which proxy represents whom.
    IProxyRegistry public immutable EEZ_L2;
    /// @notice The `L1Inbox` on Ethereum that this contract accepts messages from.
    address public immutable L1_INBOX;

    /// @inheritdoc IHydrationMessageReceiver
    mapping(bytes32 messageId => bool) public delivered;

    error ZeroAddress();
    error NotFromL1Inbox();
    error AlreadyDelivered(bytes32 messageId);

    constructor(address eezL2, address l1Inbox) {
        if (eezL2 == address(0) || l1Inbox == address(0)) revert ZeroAddress();
        EEZ_L2 = IProxyRegistry(eezL2);
        L1_INBOX = l1Inbox;
    }

    /// @inheritdoc IHydrationMessageReceiver
    function onHydrationMessage(
        bytes32 messageId,
        bytes32 hydrationSender,
        bytes calldata data
    )
        external
        returns (bytes32)
    {
        (bool isProxy, address source, uint64 rollupId) = EEZ_L2.authorizedProxies(msg.sender);
        if (!isProxy || source != L1_INBOX || rollupId != L1_ROLLUP_ID) revert NotFromL1Inbox();
        if (delivered[messageId]) revert AlreadyDelivered(messageId);
        delivered[messageId] = true;
        _onHydrationMessage(messageId, hydrationSender, data);
        return DeliveryReceipt.DELIVERED;
    }

    /// @notice Handle a message. Reverting rejects it: the relay reverts, the message stays
    ///         undelivered and can be relayed again later.
    function _onHydrationMessage(bytes32 messageId, bytes32 hydrationSender, bytes calldata data) internal virtual;
}
