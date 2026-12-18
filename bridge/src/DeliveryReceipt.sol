// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @title DeliveryReceipt
/// @notice The value a bridge contract returns to prove that a cross-chain call was delivered, and
///         the rule for how the sending contract checks it.
///
/// @dev Why a receipt is needed. A cross-chain call goes through an EEZ proxy, and it can look
///      successful without the far side having done anything:
///        - A call to a proxy address that was never created, for example because a peer address
///          is wrong, succeeds in the EVM and returns no data.
///        - If any frame between the sender and the proxy catches the far-side revert, the
///          Composer composes the transaction as lookup-only: it settles on L1 with no far-side
///          delivery. A message could then look relayed with nothing delivered.
///
///      Both halves of the defence live here:
///        1. Every function that receives a cross-chain call, such as
///           `HydrationMessageReceiver.onHydrationMessage`, returns `DELIVERED` on every success
///           branch.
///        2. The sending contract requires `DELIVERED` back and never wraps the proxy call in
///           try/catch. A missing or wrong return, or a revert, reverts its whole transaction.
///           `callAndCheck` does both.
///
///      What a receipt does not prove. When a transaction makes a call inside a frame that it
///      reverts afterwards, EEZ composes the call as a lookup: the receipt is predicted and
///      signed, and nothing is applied on the far side. Another transaction later in the same L1
///      block can make the identical call and consume that leftover entry, getting `DELIVERED`
///      with nothing delivered. So a receipt rules out the two failures above but is not proof of
///      delivery. Keep the permanent "done" record on the receiving side, as
///      `HydrationMessageReceiver.delivered` does.
///
///      This is a bridge convention, not an EEZ protocol constant: EEZ composes on whether the
///      call reverts, not on what it returns. The same pattern appears in ERC-721's
///      `onERC721Received` and ERC-1271's `isValidSignature`, which call their value "magic".
library DeliveryReceipt {
    /// @notice The receipt. A hash of a bridge-specific name, so no ordinary ABI return equals it.
    ///         The `v0` suffix versions the convention; change it if the receipt's meaning changes.
    bytes32 internal constant DELIVERED = keccak256("eez.hydration.bridge.delivered.v0");

    /// @notice The cross-chain call returned without the receipt. Reverting, never catching, is
    ///         the rule.
    error MissingDeliveryReceipt();

    /// @notice Require that a proxy call's raw return data is exactly the receipt.
    /// @dev A 32-byte return that is not `DELIVERED`, or a return of any other length, fails.
    function check(bytes memory ret) internal pure {
        // The cast reads the first 32 bytes; the length test before it makes that the whole return.
        // forge-lint: disable-next-line(unsafe-typecast)
        if (ret.length != 32 || bytes32(ret) != DELIVERED) {
            revert MissingDeliveryReceipt();
        }
    }

    /// @notice Call a remote peer through its EEZ proxy, re-throw any revert unchanged and require
    ///         the receipt back.
    /// @dev The only sanctioned way for a bridge contract to make a cross-chain call. Because a call
    ///      to a proxy address that was never created succeeds with empty data, `check` also
    ///      rejects a missing proxy.
    function callAndCheck(address proxy, bytes memory data) internal {
        (bool ok, bytes memory ret) = proxy.call(data);
        if (!ok) {
            assembly ("memory-safe") {
                revert(add(ret, 0x20), mload(ret))
            }
        }
        check(ret);
    }
}
