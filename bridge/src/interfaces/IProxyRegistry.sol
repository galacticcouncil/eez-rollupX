// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @title IProxyRegistry
/// @notice The cross-chain proxy registry both EEZ managers share (`EEZBase`): the L1 registry
///         (`EEZ`) and the L2 manager (`EEZL2`) expose the same three functions.
/// @dev A bridge contract calls its remote peer through `proxy(peer, peerRollupId)` and
///      authenticates an incoming call by looking up `msg.sender` here. `authorizedProxies` is
///      written only when the manager itself creates a proxy, so a match proves the call came
///      from `peer` on `peerRollupId` through EEZ.
interface IProxyRegistry {
    function authorizedProxies(address proxy)
        external
        view
        returns (bool isProxy, address originalAddress, uint64 originalRollupId);

    function getOrCreateCrossChainProxy(
        address originalAddress,
        uint64 originalRollupId
    )
        external
        returns (address proxy);

    function computeCrossChainProxyAddress(
        address originalAddress,
        uint64 originalRollupId
    )
        external
        view
        returns (address);
}
