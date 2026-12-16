// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

/// @notice L1 governance authority and distinct Technical Committee multisig.
/// @dev Either rotation invalidates pending calls from both roles. Source
/// authentication belongs to the governance authority, not this registry.
contract AuthorityRegistry {
    address public immutable CONTROLLER;
    address public authority;
    address public technicalCommittee;
    bytes32 public sourceDomain;
    uint64 public epoch = 1;
    mapping(address retired => bool) public retiredAuthority;
    mapping(bytes32 retired => bool) public retiredDomain;

    error Unauthorized();
    error InvalidAuthority();

    event AuthorityActivated(uint64 indexed epoch, address indexed authority, bytes32 sourceDomain);

    event CommitteeActivated(uint64 indexed epoch, address indexed committee);

    constructor(address executor, address initialAuthority, bytes32 initialDomain, address committee) {
        if (executor == address(0)) revert InvalidAuthority();
        CONTROLLER = executor;
        _validate(initialAuthority, initialDomain);
        authority = initialAuthority;
        sourceDomain = initialDomain;
        _validateCommittee(committee);
        technicalCommittee = committee;
        emit AuthorityActivated(epoch, initialAuthority, initialDomain);
        emit CommitteeActivated(epoch, committee);
    }

    /// @notice Schedule this through CONTROLLER with the same delay as other Root operations.
    function rotateAuthority(address nextAuthority, bytes32 nextDomain) external {
        if (msg.sender != CONTROLLER) revert Unauthorized();
        _validate(nextAuthority, nextDomain);
        retiredAuthority[authority] = true;
        if (nextDomain != sourceDomain) retiredDomain[sourceDomain] = true;
        ++epoch;
        authority = nextAuthority;
        sourceDomain = nextDomain;
        emit AuthorityActivated(epoch, nextAuthority, nextDomain);
    }

    /// @notice Committee changes also require an executed governance or recovery operation.
    function rotateCommittee(address nextCommittee) external {
        if (msg.sender != CONTROLLER) revert Unauthorized();
        _validateCommittee(nextCommittee);
        retiredAuthority[technicalCommittee] = true;
        technicalCommittee = nextCommittee;
        emit CommitteeActivated(++epoch, nextCommittee);
    }

    function _validateCommittee(address candidate) private view {
        _validate(candidate, sourceDomain);
        if (candidate.code.length == 0) revert InvalidAuthority();
    }

    function _validate(address candidate, bytes32 domain) private view {
        if (
            candidate == address(0) || candidate == CONTROLLER || candidate == address(this) || candidate == authority
                || candidate == technicalCommittee || retiredAuthority[candidate] || domain == bytes32(0)
                || retiredDomain[domain]
        ) {
            revert InvalidAuthority();
        }
    }
}
