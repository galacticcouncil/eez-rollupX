// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {MessageToWormholeTest} from "../integration/MessageToWormhole.t.sol";

/// @notice `MessageToWormholeTest` against the real Wormhole core on a copy of Ethereum mainnet,
///         with the EEZ contracts deployed into the copy. Needs `ETH_RPC_URL` (an Ethereum mainnet
///         RPC that serves block `FORK_BLOCK`); without it `setUp` skips the suite, and Forge
///         reports a single skipped `setUp()`.
/// @dev Shows that the deployed core accepts the call from an EEZ proxy and emits the message; it
///      cannot show the guardians signing it.
contract MessageToWormholeForkTest is MessageToWormholeTest {
    /// @dev Wormhole core on Ethereum mainnet.
    address internal constant CORE = 0x98f3c9e6E3fAce36bAAd05FE09d375Ef1464288B;
    uint256 internal constant FORK_BLOCK = 26_627_735;

    function setUp() public override {
        string memory rpc = vm.envOr("ETH_RPC_URL", string(""));
        vm.skip(bytes(rpc).length == 0);
        vm.createSelectFork(rpc, FORK_BLOCK); // first, so EEZ deploys into the copy
        super.setUp();
        assertEq(wormhole.messageFee(), 0, "the senders here pay no fee");
    }

    function _deployWormhole() internal pure override returns (address) {
        return CORE;
    }
}
