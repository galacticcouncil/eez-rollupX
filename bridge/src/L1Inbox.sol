// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {DeliveryReceipt} from "./DeliveryReceipt.sol";
import {HydrationMessage} from "./HydrationMessage.sol";
import {IHydrationMessageReceiver, IL1Inbox} from "./interfaces/IMessaging.sol";
import {IProxyRegistry} from "./interfaces/IProxyRegistry.sol";
import {IWormhole} from "./interfaces/IWormhole.sol";

/// @title L1Inbox
/// @notice Delivers messages from Hydration to contracts on our L2. Hydration contracts publish
///         them through Wormhole (see `HydrationMessage`); a relayer brings each signed message
///         here, through the Composer's L1 front.
/// @dev Has no owner, no settings and no storage: everything it trusts is fixed at deployment.
contract L1Inbox is IL1Inbox {
    /// @notice The Wormhole core on this chain; its guardian set decides which messages are signed.
    IWormhole public immutable WORMHOLE;
    /// @notice The EEZ manager on this chain, which creates and records cross-chain proxies.
    IProxyRegistry public immutable EEZ;
    /// @notice Our L2's EEZ rollup ID, used to reach its contracts through proxies.
    uint64 public immutable L2_ROLLUP_ID;
    /// @notice Our L2's EVM chain ID, which a message must name as its destination.
    uint256 public immutable L2_CHAIN_ID;

    constructor(address wormhole, address eez, uint64 l2RollupId, uint256 l2ChainId) {
        if (wormhole == address(0) || eez == address(0)) revert ZeroAddress();
        if (l2RollupId == 0) revert InvalidRollupId();
        if (l2ChainId == 0) revert InvalidChainId();
        WORMHOLE = IWormhole(wormhole);
        EEZ = IProxyRegistry(eez);
        L2_ROLLUP_ID = l2RollupId;
        L2_CHAIN_ID = l2ChainId;
    }

    /// @inheritdoc IL1Inbox
    /// @dev Checks, in order: guardian signatures, Hydration as the source chain, the finalized
    ///      consistency level, the message format and our L2 as the destination. Then calls
    ///      `target.onHydrationMessage(id, sender, data)` on the L2 and requires the delivery
    ///      receipt, so a target without the receiver function, or one that fails or has already
    ///      accepted the message, makes the whole relay revert.
    ///
    ///      Why no "already relayed" record here: a receipt on L1 does not prove an L2 delivery.
    ///      If a transaction relays a message inside a frame that it reverts afterwards, EEZ
    ///      composes that call as a lookup: it signs the predicted receipt and applies nothing on
    ///      L2. Another transaction later in the same L1 block can make the identical call and
    ///      consume that leftover entry, which returns the receipt with nothing delivered. A
    ///      record set here would then block the message for good. The L2 receiver's record is
    ///      written only by a real delivery, so it is the once-only check.
    function relayMessage(bytes calldata vaa) external returns (bytes32 messageId) {
        (IWormhole.VM memory vm, bool valid, string memory reason) = WORMHOLE.parseAndVerifyVM(vaa);
        if (!valid) revert InvalidMessage(reason);
        if (vm.emitterChainId != HydrationMessage.HYDRATION_WORMHOLE_CHAIN) revert WrongSourceChain(vm.emitterChainId);
        if (vm.consistencyLevel != HydrationMessage.FINALIZED) revert NotFinalized(vm.consistencyLevel);

        (uint256 l2ChainId, address target, bytes memory data) = HydrationMessage.decode(vm.payload);
        if (l2ChainId != L2_CHAIN_ID) revert WrongDestination(l2ChainId);

        messageId = vm.hash;
        address proxy = EEZ.getOrCreateCrossChainProxy(target, L2_ROLLUP_ID);
        DeliveryReceipt.callAndCheck(
            proxy, abi.encodeCall(IHydrationMessageReceiver.onHydrationMessage, (messageId, vm.emitterAddress, data))
        );
        emit MessageRelayed(messageId, vm.emitterAddress, target);
    }
}
