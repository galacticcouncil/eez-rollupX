// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {HydrationMessage} from "./HydrationMessage.sol";
import {IWormhole} from "./interfaces/IWormhole.sol";
import {IWormholePublisher} from "./interfaces/IWormholePublisher.sol";

/// @notice The part of the rollup's L1 `GovernanceExecutor` that its authority calls. The struct
///         layout matches `contracts/src/governance/GovernanceExecutor.sol` (checked at eez-rollupX
///         0bb2275f).
/// @dev Both selectors cover every field of `Operation`: `schedule` is 0x768a9041 and `cancel` is
///      0x427a98ae. An executor whose `Operation` differs needs an adapter built against it.
interface IL1GovernanceExecutor {
    enum Origin {
        Governance,
        Committee
    }

    struct Operation {
        Origin origin;
        uint64 authorityEpoch;
        uint64 nonce;
        bytes32 sourceDomain;
        address target;
        bytes32 calldataHash;
    }

    function schedule(Operation calldata operation, bytes calldata data) external returns (bytes32 operationId);

    function cancel(Operation calldata operation) external;
}

/// @title GovernanceAdapter
/// @notice Makes Hydration OpenGov the authority of the rollup's L1 `GovernanceExecutor`. A Root
///         referendum publishes an `HDXGOV` action through Hydration's `GovernanceDispatcher`
///         and Wormhole, addressed to this contract on this chain. A relayer brings the signed
///         message here, and the adapter makes the action's calls. Each call must be `schedule`
///         or `cancel` on the executor.
/// @dev Install it as the executor's authority with `SOURCE_DOMAIN` as the source domain. The
///      executor applies its own delay, committee veto and fast-track to what is scheduled here.
///      A forwarded `cancel` takes effect at once on any pending operation, the committee's
///      included, and the committee cannot block it. The adapter adds no delay.
///      Has no owner and no settings. Another core or dispatcher means a new adapter, installed
///      by an executed `rotateAuthority` operation; a new executor needs a new adapter, passed to
///      its constructor as the authority.
///      The message format is whm's `GovernanceCodec` version 1 (checked at whm 51a7bd6): this
///      contract decodes it with the same limits and accepts only the canonical encoding.
contract GovernanceAdapter {
    /// @notice First field of every governance payload: "HDXGOV".
    bytes6 internal constant MAGIC = 0x484458474f56;
    uint8 internal constant VERSION = 1;
    uint256 internal constant MAX_CALLS = 16;
    uint256 internal constant MAX_CALL_DATA_LENGTH = 32_768;
    uint256 internal constant MAX_PAYLOAD_LENGTH = 65_536;
    /// @notice Domain of whm's action id, so `processed` is keyed by the id the dispatcher's
    ///         `ActionPublished` event reports.
    bytes32 internal constant ACTION_DOMAIN = keccak256("hydration.cross-chain-governance.action.v1");

    struct Call {
        address target;
        uint256 value;
        bytes data;
    }

    /// @notice The Wormhole core on this chain; its guardian set decides which messages are signed.
    IWormhole public immutable WORMHOLE;
    /// @notice Hydration's `GovernanceDispatcher`, as Wormhole's 32-byte emitter address.
    bytes32 public immutable DISPATCHER;
    /// @notice The executor whose `schedule` and `cancel` this adapter calls.
    IL1GovernanceExecutor public immutable EXECUTOR;
    /// @notice This chain's Wormhole chain id, read from the core: what a message must name as its
    ///         destination chain.
    uint16 public immutable LOCAL_WORMHOLE_CHAIN;
    /// @notice The source domain to configure in the executor's authority registry with this
    ///         adapter: `keccak256(abi.encode(uint16(73), DISPATCHER))`. Nothing checks it: an
    ///         operation must carry whatever domain the registry holds.
    bytes32 public immutable SOURCE_DOMAIN;

    /// @notice Actions whose calls have been made, by whm's action id. Set only together with
    ///         every call succeeding: a message that fails stays unprocessed and can be submitted
    ///         again.
    mapping(bytes32 actionId => bool) public processed;

    error ZeroAddress();
    error InvalidDispatcher();
    error InvalidLocalChain(uint16 chainId);
    /// @param reason The reason the Wormhole core returned, e.g. "VM signature invalid".
    error InvalidMessage(string reason);
    error UnauthorizedEmitter(uint16 emitterChainId, bytes32 emitterAddress);
    error NotFinalized(uint8 consistencyLevel);
    error WrongDestination(uint16 destinationChain, address destinationExecutor);
    error AlreadyProcessed(bytes32 actionId);
    /// @notice The executor's address has no code yet, so a call to it would succeed doing nothing.
    error ExecutorNotDeployed();
    /// @notice Call `index` is not a zero-value `schedule` or `cancel` on the executor.
    error CallNotAllowed(uint256 index);
    error CallFailed(uint256 index, bytes reason);
    error PayloadTooLarge(uint256 length);
    error InvalidMagic(bytes6 magic);
    error InvalidVersion(uint8 version);
    error InvalidGovernanceNonce();
    error InvalidCallCount(uint256 count);
    error InvalidCallTarget(uint256 index);
    error CallDataTooLarge(uint256 index, uint256 length);
    error NonCanonicalPayload();

    /// @notice An action's calls were all made.
    event ActionProcessed(bytes32 indexed actionId, bytes32 indexed vaaHash, uint64 governanceNonce);

    /// @param executor May be a predicted address with no code yet; `receiveMessage` refuses to
    ///        run until it is deployed.
    constructor(address wormhole, bytes32 dispatcher, address executor) {
        if (wormhole == address(0) || executor == address(0)) revert ZeroAddress();
        // A Wormhole emitter address is an EVM address left-padded with zeros.
        if (dispatcher == bytes32(0) || uint256(dispatcher) >> 160 != 0) revert InvalidDispatcher();
        uint16 localChain = IWormholePublisher(wormhole).chainId();
        if (localChain == 0 || localChain == HydrationMessage.HYDRATION_WORMHOLE_CHAIN) {
            revert InvalidLocalChain(localChain);
        }
        WORMHOLE = IWormhole(wormhole);
        DISPATCHER = dispatcher;
        EXECUTOR = IL1GovernanceExecutor(executor);
        LOCAL_WORMHOLE_CHAIN = localChain;
        SOURCE_DOMAIN = keccak256(abi.encode(HydrationMessage.HYDRATION_WORMHOLE_CHAIN, dispatcher));
    }

    /// @notice Check a signed governance message and make its calls on the executor, all or none.
    /// @dev Checks, in order: guardian signatures, the dispatcher on Hydration as the emitter, the
    ///      finalized consistency level, the payload format, this adapter on this chain as the
    ///      destination, and that the action is unprocessed. Every call is checked before the
    ///      first one is made. Anyone can submit; the executor sees this adapter as the caller.
    /// @return actionId whm's id for the action, as the dispatcher's `ActionPublished` reports it.
    function receiveMessage(bytes calldata vaa) external returns (bytes32 actionId) {
        (IWormhole.VM memory vm, bool valid, string memory reason) = WORMHOLE.parseAndVerifyVM(vaa);
        if (!valid) revert InvalidMessage(reason);
        if (vm.emitterChainId != HydrationMessage.HYDRATION_WORMHOLE_CHAIN || vm.emitterAddress != DISPATCHER) {
            revert UnauthorizedEmitter(vm.emitterChainId, vm.emitterAddress);
        }
        if (vm.consistencyLevel != HydrationMessage.FINALIZED) revert NotFinalized(vm.consistencyLevel);

        (uint16 destinationChain, address destinationExecutor, uint64 governanceNonce, Call[] memory calls) =
            _decode(vm.payload);
        if (destinationChain != LOCAL_WORMHOLE_CHAIN || destinationExecutor != address(this)) {
            revert WrongDestination(destinationChain, destinationExecutor);
        }

        actionId = keccak256(abi.encode(ACTION_DOMAIN, vm.emitterChainId, vm.emitterAddress, keccak256(vm.payload)));
        if (processed[actionId]) revert AlreadyProcessed(actionId);
        if (address(EXECUTOR).code.length == 0) revert ExecutorNotDeployed();
        for (uint256 i; i < calls.length; ++i) {
            if (!_isExecutorCall(calls[i])) revert CallNotAllowed(i);
        }

        processed[actionId] = true;
        for (uint256 i; i < calls.length; ++i) {
            (bool ok, bytes memory ret) = address(EXECUTOR).call(calls[i].data);
            if (!ok) revert CallFailed(i, ret);
        }
        emit ActionProcessed(actionId, vm.hash, governanceNonce);
    }

    /// @dev whm's `GovernanceCodec.decode`: the same field order, limits and canonical-encoding
    ///      check. The destination is checked by the caller.
    function _decode(bytes memory payload)
        private
        pure
        returns (uint16 destinationChain, address destinationExecutor, uint64 governanceNonce, Call[] memory calls)
    {
        if (payload.length > MAX_PAYLOAD_LENGTH) {
            revert PayloadTooLarge(payload.length);
        }
        bytes6 magic;
        uint8 version;
        (magic, version, destinationChain, destinationExecutor, governanceNonce, calls) =
            abi.decode(payload, (bytes6, uint8, uint16, address, uint64, Call[]));
        if (magic != MAGIC) revert InvalidMagic(magic);
        if (version != VERSION) revert InvalidVersion(version);
        if (governanceNonce == 0) revert InvalidGovernanceNonce();
        uint256 count = calls.length;
        if (count == 0 || count > MAX_CALLS) revert InvalidCallCount(count);
        for (uint256 i; i < count; ++i) {
            if (calls[i].target == address(0)) revert InvalidCallTarget(i);
            if (calls[i].data.length > MAX_CALL_DATA_LENGTH) revert CallDataTooLarge(i, calls[i].data.length);
        }
        bytes memory canonical =
            abi.encode(MAGIC, VERSION, destinationChain, destinationExecutor, governanceNonce, calls);
        if (keccak256(canonical) != keccak256(payload)) revert NonCanonicalPayload();
    }

    function _isExecutorCall(Call memory call) private view returns (bool) {
        if (call.target != address(EXECUTOR) || call.value != 0 || call.data.length < 4) return false;
        // The length check above makes the cast read the selector.
        // forge-lint: disable-next-line(unsafe-typecast)
        bytes4 selector = bytes4(call.data);
        return selector == IL1GovernanceExecutor.schedule.selector || selector == IL1GovernanceExecutor.cancel.selector;
    }
}
