# Hydration governance and runtime upgrades

Hydration can use a timelock on L1 to authorize contract calls. What changes
depends on the contract receiving the call. Updating a verification key on the
rollup manager changes what L1 accepts. Scheduling a runtime release records
which rules should apply from a particular L2 block onward.

**Can blocks produced under the old rules still settle after that height?**
Yes. In this proof of concept, the Composer, followers, offline signer and L1
verifier do not consult the schedule. A batch that satisfies the existing
settlement checks can still settle. Publishing a release leaves the manager's
verification key unchanged.

## Where governance runs

**All three governance contracts live on L1**, the chain where EEZ settles
the rollup. L2 runs the execution rules and applications. Hydration OpenGov
on the Substrate chain is the intended source of decisions.

```text
Hydration (Substrate)       OpenGov approves an exact call
                                      |
                           relay and L1 authentication (planned)
                                      |
Settlement chain (L1)                 v
                           GovernanceExecutor <--- AuthorityRegistry
                              |       |       |
                              |       |       +--> ExecutionUpgradeSchedule
                              |       |            (release and L2 height)
                              |       +----------> Manager ProxyAdmin (separate handoff)
                              +------------------> Rollup manager (keys and threshold)

Hydration rollup (L2)      Execution rules, precompiles and application state
                           Automatic use of the L1 schedule is still pending.
```

For example, to replace an attester, OpenGov would approve the exact manager
call. A relayer would bring the decision to L1, where an adapter would check
its origin and authorization before queuing it. Today a configured L1 address
stands in for that adapter. Once the executor owns the manager, an approved
call can change its settings directly on L1. **This path must remain usable
even if L2 stops producing or settling blocks.**

An application change takes a different route. The separate
[Hydration message bridge](https://github.com/galacticcouncil/eez-rollupX/blob/hydration-bridge/bridge/README.md)
passes messages through an L1 inbox to an L2 receiver. The receiver must
authenticate the Hydration sender and have permission to change the app.
Passing through that inbox does not authorize a call to the L1 executor.

The planned Technical Committee (TC) multisig would be a second L1 actor.
It could veto or immediately execute an already approved governance call.
Its own proposals would wait 30 days and remain subject to a governance veto.
Fast-tracking publication of a runtime release would still leave the L2
activation height and the schedule's notice requirements in force.

## Who can do what?

For a Substrate developer, the closest analogy is a scheduled Root call.
Authority here comes from the permissions each target grants the executor.
There is no chain-wide Root origin or on-chain Wasm replacement.

| Component | Role |
| --- | --- |
| [AuthorityRegistry](../../contracts/src/governance/AuthorityRegistry.sol) | Identifies the one L1 address allowed to queue or cancel operations. This could be a multisig. |
| [GovernanceExecutor](../../contracts/src/governance/GovernanceExecutor.sol) | Enforces a delay, then calls the approved target with the exact approved arguments. It sends no ETH with the call. |
| [ExecutionUpgradeSchedule](../../contracts/src/governance/ExecutionUpgradeSchedule.sol) | Records the release assigned to each range of L2 block heights. Only the executor can change the schedule. |
| [hydration-governance](../../crates/hydration-governance/src/lib.rs) | Reads finalized L1 state and models runtime selection locally. No production binary uses it. |

The registry also stores a source identifier (`sourceDomain`) and an authority
generation (`epoch`). Rotating the authority requires a timelocked call to
`rotateAuthority`. It increments the epoch, invalidates outstanding operations
from the old epoch and retires the old address and any departed domain.
Already recorded releases remain in the schedule. Connecting Hydration OpenGov
would require an adapter that authenticates its decisions. A domain label alone
provides no such authentication.

## What the executor can change

- **Manager settings.** Once the executor owns the [rollup manager](../../eez-core-protocol/src/rollupContract/Rollup.sol),
  it can call owner functions such as `setThreshold` and `updateVerificationKey`.
  [RehearseGovernance](../../contracts/script/RehearseGovernance.s.sol) changes
  a key, rotates the authority and shows why an old queued call fails.
- **Contract implementation.** The manager's ProxyAdmin has a separate owner.
  Whoever controls it can replace the implementation outside the manager's
  operational timelock. The [proxy integration test](../../contracts/test/GovernanceProxyIntegration.t.sol)
  shows how a separate ProxyAdmin handoff brings `upgradeAndCall` under the timelock.
- **Runtime schedule.** A call to the schedule publishes a release and an L2
  height. The following example traces that call from approval to lookup.

## Walkthrough from V0 to V1 at block 1,000

[RehearseExecutionUpgrade](../../contracts/script/RehearseExecutionUpgrade.s.sol)
uses two-second L2 blocks and a simulated L1 clock. The timings and hashes
below are fixtures. The script runs entirely in Foundry.

### 1. Identify the release

The genesis release is V0. Each successor increments `runtimeVersion` by one
and must specify the previous release hash, a different release hash and a
later activation height. A release has five fields.

| Field | Meaning |
| --- | --- |
| `runtimeVersion` | Sequential identifier for the execution rules |
| `releaseHash` | Hash of the reviewed release manifest |
| `nodeArtifactHash` | Expected hash of the native node binary |
| `guestArtifactHash` | Expected hash of the program built for the proving environment |
| `programVKey` | Verification key for that program, which may be zero in the ECDSA rehearsal |

The first three hashes must be nonzero. The contract stores supplied values.
It never downloads software or checks the binary running on a machine. The
manifest should cover the full chain document because the genesis header alone
omits extra Hydration and RollupX configuration.

### 2. Queue the exact call on L1

The authority encodes `ExecutionUpgradeSchedule.schedule(V0.releaseHash, V1, 1000)`
and calls `GovernanceExecutor.schedule(operation)`. The operation includes the
target, calldata hash, epoch, source domain, single-use nonce, earliest execution
time and expiry. `hashOperation` also binds it to the L1 chain, executor, EEZ
registry and rollup.

**The two calls named `schedule` happen at different times.** At this point
only the executor has a pending operation. The script checks that
`releaseAt(1000)` still returns V0.

### 3. Execute after the delay

Anyone with the approved calldata can call `GovernanceExecutor.execute` once
`notBefore` arrives and before `expiresAt`. The executor checks the current
authority epoch, target and calldata hash. If the target reverts, the operation
can be retried until expiry. A successful call cannot be replayed.

Here the target is the schedule. It checks the predecessor and the remaining
notice **at execution time**. It computes the expected activation time as
`L2_GENESIS_TIMESTAMP + activationBlock × L2_BLOCK_SECONDS`. It does not
observe the actual L2 head. `hashUpgrade` binds the predecessor, new release,
height, deployment, L2 genesis and block interval into an upgrade ID.

| Seconds since fixture genesis | What happens |
| ---: | --- |
| 0 | The authority queues the call. The executor requires a 100-second delay. |
| 100 | The script executes the call. The 1,900 seconds remaining exceed the required 1,000 seconds of notice. |
| 500 | The original execution window closes. The recorded release remains in place. |
| 1,800 | The 200-second cancellation cutoff takes effect. Cancellation must execute strictly before this point. |
| 2,000 | Expected time of L2 block 1,000. The script checks the lookup without producing this block. |

**Cancellation depends on the stage.** Before execution, the authority can
call `GovernanceExecutor.cancel`. The nonce stays consumed. After execution,
removing the one pending release requires a new timelocked call to
`ExecutionUpgradeSchedule.cancel(upgradeId)`. It must reach the schedule more
than `CANCEL_NOTICE` seconds before activation. Historical entries stay intact.

### 4. Look up the scheduled rules

After the call succeeds, the contract can answer queries about future heights.

| L2 block | `releaseAt(block)` | Meaning |
| ---: | --- | --- |
| 999 | V0 | The schedule preserves the original release for historical lookups. |
| 1,000 | V1 | First block assigned to V1. |
| 1,001 | V1 | V1 remains scheduled until a later release. |

The script also checks that the manager still has its original verification
key. These assertions cover schedule data only.

## How Rust selects a version

The [schedule reader](../../crates/hydration-governance/src/execution_schedule.rs)
reads contract code and state at a single finalized L1 block hash using
EIP-1898 `requireCanonical`. It trusts the RPC provider. It checks deployment
addresses, contract bytecode hashes, chain identity, timing and ordered history.
Missing finality or unsupported hash reads cause an error.

Every entry, including a pending release, must exactly match a locally reviewed
`supported_releases` entry. **A matching version number with a different binary
hash fails this check.** Operators must independently verify the builds used
to prepare that list. Copying hashes from the schedule would defeat the check.

A future release may still be cancelled. The reader therefore answers only
through the last L2 block whose expected timestamp is at most
`finalized L1 timestamp + min(MIN_NOTICE, CANCEL_NOTICE)`. In the example,
a snapshot finalized at second 100 can answer through second 300, or block
150. To resolve block 1,000 it needs a snapshot finalized at second 1,800 or
later. A refresh may reflect a cancellation but cannot rewrite previously
safe history.

[RuntimeContext](../../crates/hydration-governance/src/runtime.rs) checks the
chain and block timestamp. Its `resolve` method returns one
[ExecutionVersion](../../crates/hydration-governance/src/execution_version.rs)
per block. The rehearsal recognizes V0 and V1. Publishing a snapshot with an
unknown version pauses selection even if the operator listed it. Failed
refreshes also pause selection until recovery. A caller can recheck an
`ExecutionPermit` before using a result. This state exists only in memory.
Older callers that used `resolve(...).1` should use the returned version
directly and resolve each additional height separately.

These release numbers are independent of Hydration `rulesVersion`, native
operations, history encoding, RPC validation version and signing domain.

## What production enforcement would require

The [ECDSA verifier](../../contracts/src/ECDSAProofSystem.sol) checks the
authorized attester's signature over the batch commitment. The
[registered verification key](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md)
binds the network profile. Neither identifies the executable holding the key.

A production upgrade needs consistent rule selection in the Composer, evm2,
followers and historical replay. The offline signer or ZisK guest needs
authenticated evidence of the applicable rules. L1 must enforce the authorized
proof policy for the heights covered by each batch, including batches spanning
an upgrade. Recording `programVKey` alone does none of this.

For incompatible changes today, follow the [coordinated upgrade procedure](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades).
It covers pending proofs, replacing or revoking old keys, coordinating runtime
roles and rollback limits. See the [port design](governance-port.md) for the
source revisions and compatibility boundaries.

## Local validation and rehearsal

Use Rust 1.96.0 and Foundry 1.7.1 with the pinned protocol initialized. Run
from the repository root. The two simulations need no RPC or funded accounts.

```sh
cargo +1.96.0 test --locked -p hydration-governance --all-targets
forge test --root contracts --match-contract 'GovernanceExecutorTest|ExecutionUpgradeScheduleTest|DeployGovernanceExecutorTest|DeployRuntimeGovernanceTest|GovernanceProxyIntegrationTest'
forge script --root contracts contracts/script/RehearseGovernance.s.sol:RehearseGovernance
forge script --root contracts contracts/script/RehearseExecutionUpgrade.s.sol:RehearseExecutionUpgrade
```

## Optional handoff on a fresh test network

Normal startup skips governance deployment. Read the [deployment runbook](../runbooks/chiado-deployment.md)
first. Use an initialized, registered Core manager proxy owned by the broadcasting
account. This procedure cannot migrate an older network into the offline profile.

[DeployGovernanceExecutor](../../contracts/script/DeployGovernanceExecutor.s.sol)
checks registration and ownership before transferring the manager.
[DeployRuntimeGovernance](../../contracts/script/DeployRuntimeGovernance.s.sol)
also deploys the schedule and requires `min_notice > min_delay + cancel_notice`
so there is time to cancel. Both leave ProxyAdmins, recovery roles and the
attester with their existing owners.

The [deployment wrapper](../../scripts/deploy-runtime-governance.sh) defaults
to simulation. It validates the L1 chain, registry, rollup and local reader
policy. The [genesis helper](../../crates/hydration-governance/examples/genesis_identity.rs)
derives the L2 identity and interval from the rendered genesis using the node's
loader. Prepare a public JSON configuration with these fields.

| Fields | Requirements |
| --- | --- |
| `l1_chain_id`, `manager`, `eez_registry`, `rollup_id` | Match the existing deployment. |
| `authority`, `source_domain` | Initial authority address and nonzero bytes32 domain. |
| `min_delay`, `min_notice`, `cancel_notice` | Positive intervals in seconds. |
| `genesis_release` | All five release fields above with version 0 and bytes32 hashes and key. |
| `supported_releases` | Optional local list including the exact genesis release. Defaults to genesis only. |
| `max_entries` | Optional history bound from 1 to 100,000. Defaults to 100. |

If supplied, `l2_block_seconds` and the environment variable
`EEZ_L2_BLOCK_TIME_MS` must match the rendered genesis in their respective units.
Use an external Foundry signer. Keep secrets and authenticated URLs out of
the JSON and source control.

```sh
# Set EEZ_L1_RPC_URL and CURRENT_OWNER in this shell. Simulate first.
bash scripts/deploy-runtime-governance.sh datadir/governance.json \
  datadir/genesis.json datadir/governance-pins.json --account dev-admin --sender "$CURRENT_OWNER"
```

Add `--broadcast` only for an intentional ownership transfer. Deploying the
executor, deploying the schedule and transferring ownership are three separate
transactions. If any step or the pins write fails, inspect receipts and current
ownership before retrying. The wrapper refuses to overwrite an existing pins file.

After broadcast, verify the recorded contract code hashes against the build.
Forge prints `GOVERNANCE_EXECUTOR`. The registry and schedule retain the
`CONTROLLER()` getter. The reader pins retain `controller` and
`controller_code_hash`. Use matching wrapper and Forge script revisions.

After L1 finality, inspect the schedule read-only. The last argument is the
L2 block number. Start at genesis and use a later height once it falls within
the reader's safe range.

```sh
cargo +1.96.0 run --locked -p hydration-governance --example runtime_schedule -- \
  datadir/governance-pins.json 0
```
