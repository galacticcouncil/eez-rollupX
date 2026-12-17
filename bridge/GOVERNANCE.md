# Hydration OpenGov on the rollup

The rollup's governance runs on Ethereum (L1) in the `GovernanceExecutor` described in the
[governance guide](https://github.com/galacticcouncil/eez-rollupX/blob/0bb2275f/docs/hydration/governance.md).
It holds the rollup manager, the manager's ProxyAdmin and the runtime-upgrade schedule behind a
delay that the Technical Committee (TC) Safe can veto or skip. Two contracts here connect it to
Hydration OpenGov:

- [`GovernanceAdapter`](src/GovernanceAdapter.sol) on Ethereum is the executor's authority. It
  turns a Hydration referendum's signed message into `schedule` and `cancel` calls on the
  executor.
- [`L2GovernanceExecutor`](src/L2GovernanceExecutor.sol) on the L2 is the account that acts for
  the L1 executor there: for OpenGov, and for the TC's 30-day recovery operations. L2 contracts
  make it their owner, and it runs the calls of each operation the L1 executor delivers.

**What is built?** The L1 path: a referendum's message queues or cancels operations on the
executor, and after the delay anyone executes them on L1. Nothing is deployed, and nothing has run
through a Composer or on a test network yet.

**What is missing?** A safe way for the executor to deliver an operation to the L2. The
[draft proposal](../docs/proposals/hydration-opengov-rollup-calls.md) adds a `relayToL2` function
to the executor; that change is proposed, not agreed. Until it exists, `L2GovernanceExecutor` has
no safe caller: a delivery through the executor's current `execute` can be used up with nothing
run on the L2 ([details](#l2governanceexecutor)). The governance guide instead sends application changes on the L2 through the
[message bridge](README.md), where an L2 app checks the Hydration sender and acts at once. Through
`L2GovernanceExecutor`, an L2 change waits for the executor's delay and can be vetoed by the Safe,
like an L1 change.

## Where each part runs

```text
HYDRATION       Root referendum
                  Utility::dispatch_as(0xaa7e…aa7e2)
                    Dispatcher::dispatch_evm_call
                      GovernanceDispatcher.publish(2, GovernanceAdapter, calls)
                → HDXGOV message through Wormhole, finalized
                     |
                     |  the Wormhole guardians sign it
                     v
ETHEREUM (L1)   relayer → GovernanceAdapter.receiveMessage(signed message)
                     |  checks it, then calls only:
                     v
                GovernanceExecutor.schedule / .cancel   <--- TC Safe: veto, fast-track,
                     |                                       30-day recovery
                     |  after MIN_DELAY, anyone:
                     +--> execute      → L1 targets: rollup manager, its ProxyAdmin,
                     |                   RuntimeUpgrades, AuthorityRegistry
                     +--> relayToL2    (proposed, not in the executor)
                            |  through the EEZ proxy, sent to the Composer's L1 front
                            v
L2              L2GovernanceExecutor.executeFromL1(operationId, calls)
                     |  once per operation, all calls or none
                     v
                L2 contracts it owns: ProxyAdmins, FeeVault, apps
```

The Hydration side is whm's cross-chain governance, unchanged: the same path already queues
actions on whm's `GovernanceExecutor` on Ethereum and other chains. The message names this adapter
instead of a whm executor, and its calls are `schedule` and `cancel` calls on the rollup's
executor ([The message](#the-message)).

## Who can do what?

| Who | How | What they can do |
| --- | --- | --- |
| OpenGov (a Root referendum) | A message to the adapter | Queue an operation, which waits `MIN_DELAY` (24 hours by default). Cancel any pending operation at once, including the TC's recovery operations. |
| TC Safe | Directly on the executor | Cancel (veto) an OpenGov operation, or execute it early (fast-track). Queue its own recovery operation, which waits 30 days. |
| Anyone | The adapter and the executor | Submit a signed message to the adapter. Execute a ready operation within its 7-day window. |
| Wormhole guardians | Signing messages | A quorum (13 of 19) could forge a message. A forged `schedule` still waits and the Safe can cancel it; a forged `cancel` takes effect at once on any pending operation, OpenGov's or the Safe's. |

The delays, the veto and the fast-track are the executor's; see the
[governance guide](https://github.com/galacticcouncil/eez-rollupX/blob/0bb2275f/docs/hydration/governance.md#who-can-do-what).
The adapter adds no delay and makes no decision: it only checks where a message came from.

## The message

A referendum publishes an `HDXGOV` version 1 action, the format of whm's `GovernanceCodec`. For
this adapter its fields are:

| Field | Value |
| --- | --- |
| Magic, version | `HDXGOV`, 1 |
| Destination chain | This chain's Wormhole chain id: 2 on Ethereum. The adapter reads it from its Wormhole core. |
| Destination executor | The adapter's address |
| Governance nonce | Assigned by the dispatcher |
| Calls | 1 to 16 calls `(target, value, data)`, each with the executor as `target`, `value` 0 and `data` either `schedule(operation, data)` or `cancel(operation)` |

The executor's operation inside a `schedule` call:

| Field | Value |
| --- | --- |
| `origin` | `Governance` |
| `authorityEpoch` | The authority registry's current `epoch` |
| `nonce` | Unused for `Governance` in that epoch, and different for each operation. The referendum index serves a referendum that schedules one operation. A referendum that schedules several needs a nonce for each that no other referendum uses: a used nonce fails the whole message for good. |
| `sourceDomain` | The authority registry's current `sourceDomain`. Installed as [below](#deployment-order), that is the adapter's `SOURCE_DOMAIN`, `keccak256(abi.encode(uint16(73), dispatcher))`. |
| `target` | The L1 contract to call |
| `calldataHash` | `keccak256(data)` |

**The epoch is fixed when the referendum is written.** If a committee rotation lands before the
message is submitted, the executor refuses the `schedule` with `WrongAuthority`, and a new
referendum is needed. An authority rotation retires this adapter for good: the executor then
refuses its calls with `Unauthorized`, and later referendums go to the new authority.

**Send each `cancel` in its own message.** A message's calls succeed together or not at all, and a
`cancel` fails once its operation is no longer pending. Anyone can execute a ready operation, so
anyone can make a message that bundles its `cancel` with other calls fail for good.

## `GovernanceAdapter`

```text
relayer
   |  receiveMessage(signed message)
   v
GovernanceAdapter
   1. the guardian signatures, through the Wormhole core     InvalidMessage
   2. sent by the dispatcher on Hydration (chain 73)          UnauthorizedEmitter
   3. finalized (consistency level 202)                       NotFinalized
   4. an HDXGOV v1 payload in its one canonical encoding,     InvalidMagic, InvalidVersion,
      with whm's limits                                       InvalidCallCount, …, NonCanonicalPayload
   5. addressed to this chain and this adapter                WrongDestination
   6. not processed before                                    AlreadyProcessed
   7. the executor is deployed                                ExecutorNotDeployed
   8. every call is a zero-value schedule or cancel           CallNotAllowed
      on the executor
   |
   |  then makes the calls in order
   v
GovernanceExecutor.schedule / .cancel
```

- **All or none.** If any call fails, the whole message reverts with `CallFailed` and stays
  unprocessed, so it can be submitted again once the cause is fixed. A message whose calls can
  never succeed, for example because of a stale epoch, is simply never processed.
- **Each action is processed once.** `processed(actionId)` is keyed by whm's action id, the id
  the dispatcher reports in its `ActionPublished` event, so the two can be matched directly.
- **Anyone can submit,** with an ordinary L1 transaction. The adapter makes no cross-chain call, so
  the transaction does not need the Composer's front.
- **Fixed at deployment.** The adapter has no owner and no settings. A different Wormhole core or
  dispatcher means a new adapter, installed by an executed `rotateAuthority` operation. Rotation
  starts a new epoch, which invalidates everything already queued. A new executor needs a new
  adapter too, passed to the executor's constructor as its authority.
- **Tied to the executor's `Operation`.** The adapter allows the `schedule` and `cancel`
  selectors of the current executor, which cover every field of `Operation`. An executor with a
  different `Operation` needs an adapter built against it.

## `L2GovernanceExecutor`

```text
L1 GovernanceExecutor (relayToL2, proposed)
   |  through its EEZ proxy
   v
L2GovernanceExecutor.executeFromL1(operationId, abi.encode(Call[]))
   1. the caller is the EEZ proxy for the L1 executor          NotFromL1Governance
      (EEZL2.authorizedProxies: that address, rollup 0)
   2. the operation has not run here                          AlreadyExecuted
   3. 1 to 16 calls                                           InvalidCallCount
   |
   |  runs each call as itself, in order; one failure reverts all  CallFailed
   v
L2 contracts it owns            executed(operationId) = true, OperationExecuted,
                                returns DELIVERED
```

- **The record of what ran is on the L2.** If a transaction makes the L1 → L2 call inside a frame
  that it reverts afterwards, EEZ treats the call as a lookup: L1 receives the predicted
  `DELIVERED` and nothing runs on the L2. Only a real delivery sets `executed(operationId)`, so
  check that, not the L1 status. See the bridge's [rule 3](README.md#the-rules-for-hydration--l2-messages).
- **A failed delivery can be repeated.** If a call fails, including by running out of gas,
  nothing is recorded and the same operation can be delivered again until it expires on L1.
- **Gas is not the relayer's to choose.** A delivery relayed from L1 runs in a native L2
  transaction whose gas the node sets, at most 16,777,216. Loading the operation uses part of
  that, more for larger operations, so keep operations small. A delivery made from inside another
  cross-chain call has only the gas its caller's frame has left. A target that catches a failed
  inner call can then succeed with less effect, and the operation counts as run: don't give the
  L2 executor calls whose effect depends on the gas they get.
- **A call to an address without code succeeds and does nothing.** That includes the EEZ proxy of
  an L1 contract that has not been created yet. Create such a proxy before the operation runs:
  anyone can, with `EEZL2.getOrCreateCrossChainProxy(<L1 contract>, 0)`.
- **Value comes from its own balance.** A call's `value` is paid from the L2 executor's balance,
  which anyone can top up by sending it ETH. No ETH crosses from L1.
- **Create the L1 executor's proxy on the L2 before the first delivery:**
  `EEZL2.getOrCreateCrossChainProxy(<L1 executor>, 0)`. The Composer checks a delivery by
  simulating it with that proxy as the caller and does not create a missing one, as for the
  message inbox ([rule 1](README.md#the-rules-for-hydration--l2-messages)).
- **Handing a contract over** is an ownership transfer to the L2 executor's address. The L2
  predeploys' ProxyAdmins (EEZL2, the L1 history store and the FeeVault) belong to their genesis
  owners until those owners transfer them. The FeeVault's own owner is separate from its
  ProxyAdmin, and the FeeVault is two-step (`Ownable2Step`): a transfer only names the L2 executor
  as pending owner, until a delivered operation calls `acceptOwnership`.
  Hand nothing over before `relayToL2` exists: until then no delivery is safe (next point), and a
  ProxyAdmin transfer is one step (`Ownable`), so the old owner cannot take it back. First hand a
  throwaway ProxyAdmin to the L2 executor and back through that relay on a test network, checking
  each step at finalized blocks.
- **Do not deliver through the current executor's `execute`.** An operation whose target
  is the L2 executor's proxy on L1 would run, but `execute` marks the operation done on L1, and a
  lookup in a reverted frame can use up that one execution with nothing run on the L2. That is
  why the proposal's `relayToL2` changes no status on L1 and can be repeated.

## Walkthrough: OpenGov raises the attester threshold

This follows one L1 operation, `Rollup.setThreshold(3)` on the rollup manager, from referendum to
execution. It assumes the adapter is the executor's authority, the executor owns the manager and
at least three proof systems are registered and usable: the Composer needs three configured
members whose registrations, keys and signers work, or settlement stops at the new threshold.
Follow the [quorum procedure](../docs/runbooks/attestation-quorum.md) before raising it.

### 1. Build the operation

```text
data      = abi.encodeCall(Rollup.setThreshold, (3))
operation = (Governance, <registry's epoch>, <referendum index>, <registry's sourceDomain>,
             <rollup manager>, keccak256(data))
call      = (executor, 0, abi.encodeCall(GovernanceExecutor.schedule, (operation, data)))
```

### 2. The referendum on Hydration

```text
Root
  -> Utility::dispatch_as(
       Signed(CrossChainGovernanceAccount),
       Dispatcher::dispatch_evm_call(EVM::call(
         source = 0xaa7e0000000000000000000000000000000aa7e2,
         target = GovernanceDispatcher 0x00302167F9597b9d90Bd342311c5c4be39BF0Fa0,
         input  = publish(2, <adapter>, [call])
       ))
     )
```

After enactment, check `Utility::DispatchedAs` and the dispatcher's `ActionPublished`:
`dispatch_as` reports success even when the inner call fails.

### 3. Wormhole

Once Hydration has finalized the block, the guardians sign the message. Fetch it by chain 73, the
dispatcher as 32 bytes and the sequence in `ActionPublished`, for example from Wormholescan:
`https://api.wormholescan.io/api/v1/vaas/73/<dispatcher as 32 bytes>/<sequence>`.

### 4. Queue it on Ethereum

A relayer calls `GovernanceAdapter.receiveMessage(<signed message>)`. The executor emits
`OperationScheduled` with the full call data and its ready time, one `MIN_DELAY` later, and
`processed(<actionId>)` turns true on the adapter.

### 5. The wait

Anyone can decode the call from `OperationScheduled`. The TC Safe can cancel it, or execute it
early if it is urgent. OpenGov can cancel it with another message whose call is
`cancel(operation)`.

### 6. Execute

After the ready time and before the 7-day window closes, anyone calls
`GovernanceExecutor.execute(operation, data)`. The manager's threshold changes in that
transaction.

### An L2 change

If the executor gains the proposed `relayToL2`, an L2 change takes the same steps with an L2
operation whose data is `abi.encode(Call[])` for the L2 executor. Step 6 becomes
`relayToL2(operation, data)`, sent through the Composer's L1 front, and the check afterwards is
`executed(operationId)` on `L2GovernanceExecutor`. The [draft proposal](../docs/proposals/hydration-opengov-rollup-calls.md)
walks through one.

## Deployment order

1. `GovernanceAdapter(<Wormhole core>, <dispatcher as 32 bytes>, <executor's predicted address>)`.
   The executor does not exist yet; the adapter refuses messages until it does.
2. The executor, with the adapter as `authority`, `adapter.SOURCE_DOMAIN()` as `sourceDomain` and
   the TC Safe as `committee`. Then check that `adapter.EXECUTOR()` is the executor.
3. On the L2: `L2GovernanceExecutor(<EEZL2>, <L1 executor>)`, then the L1 executor's proxy on the
   L2 (see above).

[`DeployGovernanceAdapter`](script/DeployGovernanceAdapter.s.sol) does step 1 and
[`DeployL2GovernanceExecutor`](script/DeployL2GovernanceExecutor.s.sol) step 3, proxy included;
[the README](README.md#governance) has the commands.

On a network where the executor already exists with another authority, install the adapter with
an operation calling `AuthorityRegistry.rotateAuthority(<adapter>, adapter.SOURCE_DOMAIN())`.
Rotation starts a new epoch, so referendums written after it use the new one.
`DeployGovernanceAdapter`, given an existing executor, prints its registry and that call as
`AUTHORITY_REGISTRY` and `ROTATE_AUTHORITY_DATA`. The executor's current authority schedules the
operation; anyone executes it after the executor's `MIN_DELAY`, or the committee executes it
earlier:

```bash
EPOCH=$(cast call --rpc-url $L1_RPC $AUTHORITY_REGISTRY "epoch()(uint64)")
DOMAIN=$(cast call --rpc-url $L1_RPC $AUTHORITY_REGISTRY "sourceDomain()(bytes32)")
NONCE=1   # a Governance nonce not used in this epoch: the next call must print false
cast call --rpc-url $L1_RPC $EXECUTOR "nonceUsed(uint8,uint64,uint64)(bool)" 0 $EPOCH $NONCE
# 0 is the Governance origin.
OP="(0,$EPOCH,$NONCE,$DOMAIN,$AUTHORITY_REGISTRY,$(cast keccak $ROTATE_AUTHORITY_DATA))"
cast send --rpc-url $L1_RPC --private-key $AUTHORITY_KEY $EXECUTOR \
  "schedule((uint8,uint64,uint64,bytes32,address,bytes32),bytes)" "$OP" $ROTATE_AUTHORITY_DATA
# After MIN_DELAY, from any account:
cast send --rpc-url $L1_RPC --private-key $PK $EXECUTOR \
  "execute((uint8,uint64,uint64,bytes32,address,bytes32),bytes)" "$OP" $ROTATE_AUTHORITY_DATA
# Prints the adapter:
cast call --rpc-url $L1_RPC $AUTHORITY_REGISTRY "authority()(address)"
```

If the registry has retired the adapter's source domain, the script says so and prints no call
data.

**A domain the registry has rotated away from is never accepted again.** If the domain was
changed in between, for example by a TC recovery that installed an interim authority with its own
domain, a later adapter for the same dispatcher needs a fresh domain instead of its
`SOURCE_DOMAIN`, and operations then carry that one.

## Not built yet

- **`relayToL2`** in the executor, which the L2 executor needs. It is proposed, not agreed (see
  the proposal). It changes the executor's `Operation`, so the adapter would be rebuilt against
  it.
- **A relayer** that submits signed messages to the adapter and executes ready operations.
- **An instant emergency path on the L2.** On Hydration the TC can pause at once; here the Safe
  acts on the L2 only by fast-tracking an OpenGov operation or through its 30-day recovery.
