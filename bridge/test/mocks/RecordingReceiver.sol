// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {HydrationMessageReceiver} from "../../src/HydrationMessageReceiver.sol";

/// @notice An L2 app for tests: records each message from Hydration, or refuses when told to.
contract RecordingReceiver is HydrationMessageReceiver {
    bytes32 public lastMessageId;
    bytes32 public lastSender;
    bytes public lastData;
    uint256 public received;
    bool public refusing;

    error Refused();

    constructor(address eezL2, address l1Inbox) HydrationMessageReceiver(eezL2, l1Inbox) {}

    function setRefusing(bool refuse) external {
        refusing = refuse;
    }

    function _onHydrationMessage(bytes32 messageId, bytes32 hydrationSender, bytes calldata data) internal override {
        if (refusing) revert Refused();
        lastMessageId = messageId;
        lastSender = hydrationSender;
        lastData = data;
        ++received;
    }
}
