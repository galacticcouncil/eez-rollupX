// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IProxyRegistry} from "../../src/interfaces/IProxyRegistry.sol";
import {IWormholePublisher, WORMHOLE_FINALIZED} from "../../src/interfaces/IWormholePublisher.sol";

/// @title WormholeSender
/// @notice Demo L2 contract that publishes Wormhole messages on Ethereum. Anyone can send through it.
/// @dev The messages' emitter is this contract's EEZ proxy on Ethereum, not this address.
contract WormholeSender {
    uint64 internal constant L1_ROLLUP_ID = 0;

    /// @notice The Ethereum Wormhole core's EEZ proxy on this L2.
    IWormholePublisher public immutable WORMHOLE;

    constructor(address eezL2, address wormholeOnEthereum) {
        WORMHOLE =
            IWormholePublisher(IProxyRegistry(eezL2).getOrCreateCrossChainProxy(wormholeOnEthereum, L1_ROLLUP_ID));
    }

    /// @dev Sends no fee: the Ethereum core charges none today. A typed call, never caught, so a
    ///      failure on Ethereum reverts here too.
    function send(uint32 nonce, bytes calldata payload) external returns (uint64 sequence) {
        return WORMHOLE.publishMessage(nonce, payload, WORMHOLE_FINALIZED);
    }
}
