// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Test} from "forge-std/Test.sol";
import {DeliveryReceipt} from "../../src/DeliveryReceipt.sol";

contract DeliveryReceiptTest is Test {
    function test_receipt_is_namespaced_and_nonzero() public pure {
        assertEq(DeliveryReceipt.DELIVERED, keccak256("eez.hydration.bridge.delivered.v0"));
        assertTrue(DeliveryReceipt.DELIVERED != bytes32(0));
    }

    function test_check_accepts_the_receipt() public pure {
        DeliveryReceipt.check(abi.encode(DeliveryReceipt.DELIVERED));
    }

    function test_check_rejects_an_empty_success() public {
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        this.checkExternal("");
    }

    function test_check_rejects_a_wrong_word() public {
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        this.checkExternal(abi.encode(keccak256("not the receipt")));
    }

    function test_check_rejects_a_non_word_length() public {
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        this.checkExternal(hex"deadbeef");
    }

    /// Pins the length half of the check: the first word is the receipt, so only the
    /// length comparison can reject this.
    function test_check_rejects_the_receipt_followed_by_more_bytes() public {
        vm.expectRevert(DeliveryReceipt.MissingDeliveryReceipt.selector);
        this.checkExternal(abi.encodePacked(DeliveryReceipt.DELIVERED, uint8(0)));
    }

    /// External wrapper so `vm.expectRevert` sees the revert across a call boundary.
    function checkExternal(bytes memory ret) external pure {
        DeliveryReceipt.check(ret);
    }
}
