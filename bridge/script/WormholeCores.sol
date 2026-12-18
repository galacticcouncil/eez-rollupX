// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {IWormhole} from "../src/interfaces/IWormhole.sol";

/// @dev Core functions the scripts read besides `IWormholePublisher`. The real core and
///      `TestWormholeCore` both have them.
interface IWormholeCoreViews {
    function getCurrentGuardianSetIndex() external view returns (uint32);
    function parseAndVerifyVM(bytes calldata encodedVM)
        external
        view
        returns (IWormhole.VM memory vm, bool valid, string memory reason);
}

/// @title WormholeCores
/// @notice The real Wormhole cores the bridge uses, by EVM chain id. The scripts use it so that
///         these two chains never get the test stand-in, and the inbox on Ethereum is built on
///         the real core. Other chains with a real core, such as Ethereum testnets, are not
///         listed. Both addresses were read back on 2026-12-14: `chainId()` returns 2 and 73,
///         and guardian set 7 is current on both.
library WormholeCores {
    /// @notice Ethereum mainnet (EVM chain 1), Wormhole chain 2.
    address internal constant ETHEREUM = 0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B;
    /// @notice Hydration (EVM chain 222222), Wormhole chain 73.
    address internal constant HYDRATION = 0x3792a6d63c31941B2805181771795D9176fA82A1;

    /// @return The real core on `evmChainId`, or zero for a chain not listed here.
    function on(uint256 evmChainId) internal pure returns (address) {
        if (evmChainId == 1) return ETHEREUM;
        if (evmChainId == 222_222) return HYDRATION;
        return address(0);
    }
}
