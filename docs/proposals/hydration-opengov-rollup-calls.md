# Hydration OpenGov calls on the rollup: L1 link and L2 calls

| Field | Value |
| --- | --- |
| Design status | Draft. Not accepted. It changes the L1 `GovernanceExecutor` from [PR #2](https://github.com/galacticcouncil/eez-rollupX/pull/2), so it needs that PR's author and the rollup owner to agree. |
| Date | 2026-12-15 |
| Source baseline | `galacticcouncil/eez-rollupX`: branch `gov` at `d2b7b134` (PR #2, L1 governance) and branch `hydration-bridge` at `70a07c2a` (PR #5, Hydration message bridge). `galacticcouncil/whm` `master` at `51a7bd6` (cross-chain governance). |
| Protocol baseline | `eez-core-protocol` at `84a5b520` |
| Related work | [L1 governance guide](https://github.com/galacticcouncil/eez-rollupX/blob/d2b7b134bdc324fdb2ef392179af478fcb1394ae/docs/hydration/governance.md), [L1 `GovernanceExecutor`](https://github.com/galacticcouncil/eez-rollupX/blob/d2b7b134bdc324fdb2ef392179af478fcb1394ae/contracts/src/governance/GovernanceExecutor.sol), [whm governance specification](https://github.com/galacticcouncil/whm/blob/51a7bd6865fff4d8e9bc5ea967519451328d2588/docs/governance/spec.md), [Hydration message bridge](../../bridge/README.md), core rule [lookups are never delivered](../../eez-core-protocol/docs/CORE_PROTOCOL_SPEC.md#prover-constraints), [`CAVEATS.md`](../../eez-core-protocol/docs/CAVEATS.md) |

## Problem and scope

The rollup's L1 governance (PR #2) holds the rollup manager, its ProxyAdmin and the runtime
upgrade schedule behind a `GovernanceExecutor`. Governance calls wait `MIN_DELAY`; the Technical
Committee (TC) can cancel them or run them early, and can queue its own recovery calls, which wait
30 days. Hydration OpenGov is meant to be the source of decisions, but the link is not built: a
configured L1 address stands in as the executor's `authority`.

Hydration OpenGov already reaches other EVM chains. A Root referendum makes the fixed account
`0xaa7e…aa7e2` call `GovernanceDispatcher.publish` on Hydration, which publishes an `HDXGOV`
message through Wormhole. whm's `GovernanceExecutor` on each destination checks it and queues its
calls behind a 24-hour delay that the TC Safe can veto or skip.

Two pieces are missing for the rollup:

1. **The L1 link.** A referendum on Hydration must be able to queue and cancel operations on the L1
   executor.
2. **Calls on the L2.** An approved operation must be able to run calls on the L2 with authority,
   as Root's dispatches act for governance on Hydration. L2 contracts give that authority to one
   L2 account, as Hydration gives roles to its fixed governance accounts.

Decisions already made:

- The rollup's L1 governance is the PR #2 executor.
- Its committee is the TC Safe `0xD557AeAf1e0cB3D226BfF3B7a10C2cdA9dA081E7` (4 of 7), the same
  Safe that is the vetoer on whm's executors.

Non-goals: changing whm's contracts or the Hydration runtime; Wormhole on the L2; messages from the
L2 to Hydration; nodes reading the runtime schedule automatically (still pending in PR #2); an
instant emergency path on the L2 (see open decisions).

## Requirements and acceptance

| ID | Required behavior or invariant | Acceptance check |
| --- | --- | --- |
| G1 | Only an `HDXGOV` version 1 message that is validly signed, from Wormhole chain 73 and the dispatcher, at consistency level 202, addressed to this chain's Wormhole ID and this adapter, and not used before, reaches the executor as its `authority`. | One-EVM tests reject each mismatch. Fork test: the real dispatcher message in `bridge/test/fixtures/hydration-governance-message.hex` (nonce 6, addressed to HyperEVM) passes the real core's signature check and the adapter rejects it as the wrong destination. |
| G2 | The adapter forwards only zero-value calls to the executor's `schedule` and `cancel`. All calls of a message succeed or none do; a failed message stays unused and can be submitted again. | Tests: another target, another selector, nonzero value, one failing call among several. |
| G3 | Operations queued by OpenGov wait `MIN_DELAY`, the Safe can cancel them or run them early, and anyone can run them afterwards for 7 days. This holds for L1 and L2 operations alike. | Executor tests for both kinds: too early, Safe early run, cancel, expiry. |
| G4 | The Safe's recovery operations wait 30 days. OpenGov can cancel one with a single message, and the Safe cannot block that cancellation. | Test: Safe queues recovery; an OpenGov message cancels it at once; no Safe action prevents it. |
| G5 | An L2 operation's calls run on the L2 at most once, as the L2 governance executor, all or nothing. | Tests: a second relay reverts; a failing call changes nothing and the relay can be repeated. |
| G6 | A relay that is not applied on the L2 never uses up an L2 operation. | One-EVM test: a lookup-only entry used by another relay, as `test_relay_aLookupEntryConsumedByAnotherRelayDoesNotBurnTheMessage` does for `L1Inbox`; the L2 record stays unset and the next relay delivers. |
| G7 | An `L1Call` operation cannot target an EEZ cross-chain proxy. L2 effects are meant to go only through `relayToL2`. Limit: the executor cannot see an L1 target that itself calls an L2 proxy, which would be marked done on L1 like a direct call. Referendum authors must not route L2 effects through `L1Call` operations. | Test: an `L1Call` operation whose target is a proxy is refused at `schedule`. (`schedule` already refuses a target without code, so a proxy created later cannot become a target.) |
| G8 | `relayToL2` changes no operation status and emits no event that reads as delivery. Its only writes are the reentrancy flag and, on the first relay, the creation of the target's EEZ proxy. The L2 executor's record and event are the only evidence of delivery. | Test: the L1 entry stays `Scheduled` after delivery; review of events. |
| G9 | The L2 governance executor accepts calls only from the L1 executor's EEZ proxy on the L2 (source the L1 executor, rollup 0). | Tests: another L1 contract's proxy, another rollup's proxy, a direct call. |
| G10 | Cancellation, authority rotation and expiry stop an L2 operation before delivery, as they stop an L1 operation. | Tests for each. |
| G11 | The Composer behaviour the design rests on is reproduced: for a front transaction that reverts the frame around an L1 → L2 call, the Composer posts a lookup-only entry that a direct transaction later in the same L1 block can use. | A process or live run with the Composer. Until then the evidence is the [core rule](../../eez-core-protocol/docs/CORE_PROTOCOL_SPEC.md#prover-constraints), a reading of the Composer code and the one-EVM regression named in G6. |
| G12 | An L2 operation carries 1 to 16 calls, as `HDXGOV` does, so it fits in an L2 block. | Boundary tests at 0, 16 and 17 calls. |

## Design and alternatives

### Flow

```text
Hydration   Root referendum
              Utility::dispatch_as(0xaa7e…aa7e2)
                → Dispatcher::dispatch_evm_call(GovernanceDispatcher.publish(
                    2, GovernanceAdapter, [ (GovernanceExecutor, 0, schedule(op, data)) ]))
              → HDXGOV message through Wormhole (finalized, guardians sign)

Ethereum    relayer → GovernanceAdapter.receiveMessage(vaa)        checks (G1, G2)
              → GovernanceExecutor.schedule(op, data)               wait starts (G3)
                 TC Safe: cancel or run early · OpenGov: cancel
            after the wait, anyone:
              L1 operation → execute(op, data)       → target.call(data)
              L2 operation → relayToL2(op, data)     through the Composer front
                 → EEZ proxy → L2

L2          L2GovernanceExecutor.executeFromL1(operationId, data)  once (G5)
              → each call as the governance account
```

During the wait the operation exists only on L1: the executor stores its ID, status and ready time,
and `OperationScheduled` carries the full call data for anyone to read. Nothing is pending on the
L2, so a cancelled operation leaves nothing there.

### Hydration (unchanged)

Referendums use the path whm's governance already uses: Root, `Utility::dispatch_as` with the fixed
account `0xaa7e…aa7e2`, `Dispatcher::dispatch_evm_call`, and `GovernanceDispatcher.publish` at
`0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0`, with destination chain 2 (Ethereum) and the adapter
as the destination executor. Each referendum chooses its operation fields:

- `authorityEpoch` is the registry's current epoch. If an authority rotation lands before the
  message is queued, the message can never be queued and a new referendum is needed.
- `nonce` must be unused for the origin and epoch. Using the referendum index gives each
  referendum its own.

### `GovernanceAdapter` (new, Ethereum)

The executor's `authority`. It has no owner and no settings.

- Constructor: the Wormhole core, the dispatcher's 32-byte emitter address and the executor.
- `receiveMessage(bytes vaa)`: checks G1, decodes `HDXGOV` version 1 exactly as whm's
  `GovernanceCodec` does (re-encode and compare), marks the message hash used and makes each call,
  reverting the whole message if one fails. It accepts only the calls in G2.
- The executor's `sourceDomain` is `keccak256(abi.encode(uint16(73), dispatcherEmitter))`.
- Moving to another core or dispatcher means a new adapter, installed by an executed
  `rotateAuthority` operation. The executor stays.

### `GovernanceExecutor` (PR #2, changed)

```solidity
enum Kind { L1Call, L2Calls }

struct Operation {
    Kind kind;               // new
    Origin origin;
    uint64 authorityEpoch;
    uint64 nonce;
    bytes32 sourceDomain;
    address target;          // L1Call: an L1 contract. L2Calls: the L2 contract to deliver to.
    bytes32 calldataHash;
}
```

- `schedule`
  - `L1Call`: as today, and the target must not be an EEZ cross-chain proxy (G7).
  - `L2Calls`: the target is an L2 address, so there is no code check. `data` is
    `abi.encode(Call[])` with `Call { address target; uint256 value; bytes data; }` and 1 to 16
    calls (G12).
- `execute`: refuses `L2Calls` operations.
- `relayToL2(Operation op, bytes data)` (new): the same gates as `execute` (scheduled, current
  epoch, ready or a Safe early run, not expired) and the same reentrancy guard. It changes no
  operation status and emits no event of its own (G8):

```solidity
function relayToL2(Operation calldata op, bytes calldata data) external {
    bytes32 operationId = _pending(op);                 // scheduled, epoch, not expired
    if (op.kind != Kind.L2Calls) revert WrongKind();
    _checkReadyOrCommitteeEarlyRun(op, operationId);    // as in execute
    if (keccak256(data) != op.calldataHash) revert CalldataMismatch();
    address proxy = IProxyRegistry(EEZ_REGISTRY).getOrCreateCrossChainProxy(op.target, ROLLUP_ID);
    DeliveryReceipt.callAndCheck(
        proxy, abi.encodeCall(IL2GovernanceExecutor.executeFromL1, (operationId, data))
    );
}
```

- `DOMAIN` becomes `HYDRATION_EEZ_GOVERNANCE_V3`, because `Operation` and its event change.
- `EEZ_REGISTRY` and `ROLLUP_ID` stay, because `ExecutionUpgradeSchedule` reads them through
  `CONTROLLER`.

Relaying needs no L1 record. A relay is applied on the L2 only in the same L1 transaction that
passed these gates, so the L1 expiry check also bounds the L2. A relay that the reverted-frame
case turns into a lookup changes nothing on either side and can be repeated.

### `L2GovernanceExecutor` (new, L2)

The account that acts for OpenGov on the L2.

```solidity
struct Call { address target; uint256 value; bytes data; }   // shared with the L1 executor

contract L2GovernanceExecutor {
    IProxyRegistry public immutable EEZ_L2;
    address public immutable L1_GOVERNANCE_EXECUTOR;
    mapping(bytes32 operationId => bool) public executed;

    function executeFromL1(bytes32 operationId, bytes calldata data) external returns (bytes32) {
        (bool isProxy, address source, uint64 rollupId) = EEZ_L2.authorizedProxies(msg.sender);
        if (!isProxy || source != L1_GOVERNANCE_EXECUTOR || rollupId != 0) revert NotFromL1Governance();
        if (executed[operationId]) revert AlreadyExecuted(operationId);
        executed[operationId] = true;
        Call[] memory calls = abi.decode(data, (Call[]));
        for (uint256 i; i < calls.length; ++i) {
            (bool ok, bytes memory ret) = calls[i].target.call{value: calls[i].value}(calls[i].data);
            if (!ok) revert CallFailed(i, ret);     // undoes the record too
        }
        emit OperationExecuted(operationId);
        return DeliveryReceipt.DELIVERED;
    }

    receive() external payable {}
}
```

- It has no owner and no settings. L2 contracts make it their owner, admin or ProxyAdmin owner.
  Replacing it means an operation whose calls hand each contract to the new account.
- A call's `value` comes from this account's own L2 balance. No ETH crosses from L1, and the L1
  executor still forwards none.
- The L2 predeploys' ProxyAdmins (EEZL2, the L1 history store and the FeeVault) belong at genesis
  to an upgrade owner and a treasury owner (see `scripts/update-eezl2-genesis.sh`). Transferring
  them to this account puts their upgrades under OpenGov.

### Deployment order and addresses

1. The adapter, with the executor's predicted address (the deploy script knows the deployer's next
   nonce).
2. The executor, with the adapter as `authority`, the TC Safe as committee and the derived
   `sourceDomain`. The script checks both addresses afterwards.
3. The runtime schedule, as today.
4. On the L2: `L2GovernanceExecutor` with the L1 executor's address, then
   `EEZL2.createCrossChainProxy(L1 executor, 0)`. The Composer simulates an L1 → L2 call without
   creating the caller's proxy, so the proxy must exist before the first relay (see the
   [bridge README](../../bridge/README.md)).
5. The PR #2 handoff of the manager and its ProxyAdmin to the executor, unchanged.

### Trust

- **OpenGov Root** decides; only Root can act as `0xaa7e…aa7e2`.
- **Wormhole guardians** (13 of 19 on Hydration's set) attest messages. A guardian quorum could
  forge a `schedule`, which still waits and which the Safe can cancel. It could also forge a
  `cancel`, which takes effect at once and could repeatedly cancel the Safe's recovery operations.
  whm's executors trust the guardians the same way, although there every forged action waits
  24 hours.
- **The TC Safe** can cancel and run early OpenGov operations, and queue its own recovery.
- **EEZ**: the attesters, and the manager owner (this executor after the handoff).
- **The Composer and relayers** only for liveness: they cannot change or skip an operation.

### Alternatives

| Alternative | Why not |
| --- | --- |
| whm's existing Ethereum executor as `authority`, no adapter | Two delays in a row. An OpenGov cancellation of a Safe recovery would itself queue in whm's executor, where the Safe can veto it: whm protects only cancellations of its own recovery actions (`_isTechnicalCommitteeVeto` requires the target to be that executor). G4 fails. |
| A new whm executor instance owning the manager instead of PR #2's executor | Not pursued: PR #2's executor is the chosen L1 governance. |
| The executor calls L2 contracts through their EEZ proxies with `execute` | `execute` marks the operation done on L1. A front transaction that reverts the frame around the call leaves an entry that a direct transaction later in the same block uses: the operation is marked done and nothing runs on the L2. Anyone who can place both transactions can repeat this for every L2 operation. |
| A separate L1 relay contract that the executor approves messages in | Works, but adds a contract and a second approval step with its own storage. `relayToL2` gives the same result inside the executor. |
| `0xaa7e…aa7e2` publishes an `L1Inbox` message directly | No new contracts, but no delay, no veto and no recovery, and it gives that account a role whm's specification keeps it from holding. |

## Walkthrough: OpenGov changes a setting on the L2

Suppose the FeeVault predeploy on the L2 is owned by `L2GovernanceExecutor`. OpenGov sets its
minimum withdrawal.

1. **The referendum on Hydration.** Its call, from inside out:
   - L2 call: `FeeVault.setMinWithdrawalAmount(1 ether)`.
   - `data = abi.encode([Call(FeeVault, 0, that calldata)])`.
   - Operation: `kind = L2Calls`, `origin = Governance`, the current epoch, nonce = referendum
     index, `sourceDomain` as above, `target = L2GovernanceExecutor`,
     `calldataHash = keccak256(data)`.
   - Executor call: `GovernanceExecutor.schedule(op, data)`.
   - Dispatcher call: `publish(2, GovernanceAdapter, [(GovernanceExecutor, 0, schedule(op, data))])`,
     reached through `dispatch_as` and `dispatch_evm_call`.

   After enactment, check `Utility::DispatchedAs` and `ActionPublished`: `dispatch_as` reports
   success even when the inner call fails.
2. **Wormhole.** Once Hydration has finalized the block, the guardians sign the message. It can be
   fetched by chain 73, the dispatcher and the sequence in `ActionPublished`.
3. **Queueing on Ethereum.** A relayer calls `GovernanceAdapter.receiveMessage(vaa)`. The
   executor emits `OperationScheduled` with the full `data`; the ready time is one `MIN_DELAY`
   later.
4. **The wait, on Ethereum only.** Anyone can decode the call from the event. The Safe can cancel
   it, or call `relayToL2` early for an urgent change. OpenGov can cancel it with another message.
5. **Delivery.** After the ready time, anyone calls `relayToL2(op, data)` through the Composer's L1
   front. The L2 executor runs the call; the FeeVault's minimum changes in the same transaction.
6. **Confirming.** On the L2, `executed(operationId)` is true and `OperationExecuted` was emitted.
   The L1 entry stays `Scheduled`, so do not read L1 status as delivery. If the relay failed, or
   was turned into a lookup, repeat it until the operation expires 7 days after its ready time.

### Runtime upgrades

Runtime upgrades use the L1 path and need nothing new beyond the adapter. They work even while the
L2 is stopped. A referendum queues an `L1Call` operation whose target is `ExecutionUpgradeSchedule`
and whose data is `schedule(previousReleaseHash, release, activationBlock)`, as in the PR #2 guide.
Steps 1–4 are the same; step 5 is `execute`. A verification-key change for a new release is
another `L1Call` to the manager.

The activation height is fixed inside the referendum, and the schedule checks the notice when the
operation executes: the activation time must be at least `MIN_NOTICE` after that moment. So the
referendum's voting and enactment, the guardians' signing, queueing, `MIN_DELAY` and `MIN_NOTICE`
must all fit before the activation height. If they do not, the operation can never execute and a
new referendum is needed.

Removing a published release has the same shape. `ExecutionUpgradeSchedule.cancel(upgradeId)` is
itself an operation that a new referendum must queue, and it must execute more than
`CANCEL_NOTICE` before activation. The Safe's early run skips only `MIN_DELAY`, not the referendum.
The PR #2 rule `min_notice > 2 × min_delay + cancel_notice` covers the two L1 delays; its guide
says to add time for voting, which with OpenGov is a whole referendum on the chosen track.
`MIN_NOTICE` has to be set with that in mind.

Two more limits come from PR #2, not from this proposal. The Composer, followers, signer and L1
verifier do not read the schedule yet, so publishing a release records the decision without
switching the rules. Upgrading the L2 predeploys through `L2GovernanceExecutor` works once their
ProxyAdmins are transferred to it, but upgrading `EEZL2` from inside a call that `EEZL2` itself is
delivering is untested.

## Compatibility and recovery

- **Executor ABI.** `Operation`, `hashOperation`, `OperationScheduled` and `DOMAIN` change, and the
  new functions change the bytecode. PR #2's executor has no production deployment; any test
  deployment is replaced, not migrated.
- **Affected PR #2 consumers:**
  - deploy scripts and the wrapper: `DeployGovernanceExecutor`, `DeployRuntimeGovernance`,
    `scripts/deploy-runtime-governance.sh`, `scripts/ci/tests/test_governance_deploy.py`;
  - the rehearsal scripts and the executor tests;
  - the Rust reader's pins: `controller_code_hash` changes, so pins are regenerated;
  - `docs/hydration/governance.md`.
- **PR #5 is unaffected.** `L1Inbox` and its deployment on Lark stay as they are.
- **Recovery.**
  - A failed adapter call leaves the message unused and it can be submitted again; a stale epoch
    or a used nonce needs a new referendum.
  - A failed or lookup relay can be repeated until expiry.
  - An expired L2 operation never runs; OpenGov queues a new one.
  - Replacing the adapter is a `rotateAuthority` operation. That starts a new epoch and invalidates
    everything queued.

## Validation plan

Each check runs locally: CI on this fork runs only CodeQL.

- **One-EVM integration tests** in `bridge/` cover G1–G10 and G12, with `BridgeIntegrationBase`
  playing the Composer and prover. `_postLookupOnlyEntry` builds the reverted-frame entry for G6.
  The positive path uses an `HDXGOV` message signed by a test guardian on `TestWormholeCore`.
- **Executor unit tests** (PR #2's suite) cover the new kind, the proxy refusals and the
  `relayToL2` gates.
- **A fork test** uses the real dispatcher message for G1's format and signature checks.
- **G11** needs the Composer: a process test, or a Lark run with explicit approval of the
  transactions.
- **A Lark rehearsal** uses `TestWormholeCore` as the core and a test key signing as a stand-in
  dispatcher emitter, since Lark has no dispatcher and no guardians. It needs approval of each
  deployment and transaction.

## Implementation and follow-up

Nothing is implemented. Open decisions:

1. Agreement on the executor changes from the PR #2 author.
2. Where the adapter and the L2 executor live: PR #2's `contracts/` or `bridge/`.
3. An instant emergency path on the L2. Hydration's TC can pause at once without a referendum; here
   the Safe acts on the L2 only by running an OpenGov operation early or through its 30-day
   recovery. One option is the Safe's own EEZ proxy as a pauser on chosen L2 contracts.
4. Hosting the relayer jobs (submit messages to the adapter, execute and relay ready operations)
   in whm's `agents/relayer`, which needs the whm owners' agreement.
5. Whether L2 calls may carry value from the L2 executor's balance.
6. Gas for the L2 call. Relaying is permissionless, so the operation or the relayer has to set
   enough gas for the whole batch. A relay with too little gas should only fail, with nothing
   recorded on the L2; this needs a test, including calls whose behaviour depends on the gas they
   receive.
