# L2 architecture and contract wiring

RollupX is a custom EEZ rollup derived from `eez-rollup0`, built on **Reth and
REVM**. It uses Ethereum accounts, Solidity and Ethereum JSON-RPC. Its rollup
machinery comes from EEZ rather than Optimism's OP Stack.

This guide describes the architecture at fork revision
`1431c93e1a896d01efed72bdf0908476f3aaa6fa`, with Core pinned to
`84a5b5207880f192a6a5896cbfe0bac5249db47f`. It is an explanatory overview;
the linked specifications own the exact execution and validation contracts.
The [block lifecycle](block-production-lifecycle.md) owns the transaction
walkthrough, timing example and execution/settlement/finality milestones.
The [Hydration inventory](../hydration.md) owns custom consensus behavior, and
the [localnet guide](localnet.md) owns local role configuration.

## Runtime components

```mermaid
flowchart TD
    U[Wallet or application] -->|Ordinary transaction| L2[L2 Reth node and sequencer]
    U -->|Cross-chain request| C[EEZ Composer]
    C <--> L2
    C <--> V[L1 execution and beacon view]
    C -->|Blocks, witnesses and settlement proposal| S[Independent proof signer]
    S -->|ECDSA attestation| C
    C -->|Ordered bundle and blobs| B[L1 builder]
    B --> R[Relay and MEV-Boost]
    R --> L1[L1 proposer and consensus]
    L1 --> E[EEZ contracts]
    E --> D[Deriver and follower replay]
    D -->|Canonical settled history| L2
```

| Component | Responsibility |
| --- | --- |
| Reth and REVM | EVM execution, state/database access, blocks, receipts, networking and Ethereum RPC |
| Sequencer and scheduler | Local block production and coordination of settlement opportunities |
| Composer | Cross-chain request admission, simulation, grouping, proving requests and L1 submission |
| L1 watcher and chain clients | Canonical L1 state/context and consensus/blob access |
| Independent proof signer | Witness-backed replay, settlement validation and public-input attestation |
| Deriver | Reconcile L2 against accepted canonical L1 commitments and published data |
| Follower | Reconstruct L2 history from canonical L1 commitments and blob data |

Composer, the sequencer and the L2 execution engine run together inside the
same `eez-node` process. The sequencer orders transactions and produces blocks;
Composer coordinates cross-chain work and settlement of both ordinary and
cross-chain activity. The proof signer is a separate process/service. These
rows describe logical responsibilities, not separate service requirements. See the
[production launcher](../../crates/eez-node/src/lib.rs) and
[Swarm service topology](../../deploy/swarm/README.md#services-and-interfaces).
Composer fronts serve cross-chain admission, all `eez_*` methods and wallet
discovery. Regular node RPC serves standard `debug_*` calls; see the
[discovery contract](../proposals/composer-wallet-discovery.md).

Ordinary L2 production follows the local clock and can continue while L1,
proving or settlement is unavailable. A local receipt precedes canonical L1
settlement, and speculative execution may be replaced during reconciliation.
The [history/offline-proving contract](../proposals/l1-origin-and-offline-proving.md)
defines that separation. L1 consensus supplies settlement finality.

## Cross-chain execution

Composer simulates combined L1/L2 execution before settlement. The EVM on one
chain does not directly execute against another chain's live database. Instead,
EEZ prepares matching execution tables and commitments for both sides.

For an L2-origin call:

1. An L2 application calls a local proxy representing an L1 contract.
2. Composer prepares the cross-chain execution and the result used on L2.
3. The signer validates the proposed L2 execution and settlement payload.
4. At L1 settlement, EEZ executes the corresponding L1 calls and checks the
   recorded cross-chain observations against the committed rolling hash.
5. The deriver reconciles the actually consumed effects with L2 history.

L1-origin calls use an L1 proxy representing an L2 contract. Composer prepares
the corresponding L2 effects and the result that the L1 call will observe.
Supported calls can include static reads, nested calls and callbacks. The
signer accepts a narrower profile than Core; its
[supported profile](../../crates/eez-proof-signer/SPEC.md#1-purpose-and-supported-profile)
defines the boundary.

A `CrossChainProxy` represents one remote address and rollup ID. Its deterministic
address also depends on the local EEZ manager and proxy creation code. When it
calls a local target on behalf of a remote source, the target sees the proxy as
`msg.sender`; applications must authenticate that remote identity through the
correct deployment.

Execution tables describe incoming calls and expected outgoing calls. Rolling
hashes bind recorded call observations and outcomes; starting rollup commitments
bind execution to the required history. These checks have defined limits and
do not replace proof-system trust. The pinned
[Core specification](../../eez-core-protocol/docs/CORE_PROTOCOL_SPEC.md) and
[call-pattern limits](../../eez-core-protocol/docs/CALL_PATTERN_LIMITS.md)
describe the exact guarantees.

L2 native transaction type `0x45` carries privileged cross-chain operations
under the reserved system identity. Type `0x46` records authenticated L1 history.
Neither requires an operator system-account signing key. See the
[native transaction profile](../proposals/native-system-transactions.md) and
[history contract](../../contracts/L1_HISTORY_SPEC.md).

Live cross-chain proposals bind the intended L1 parent and timestamp. Composer
submits an ordered bundle to an L1 builder, then the relay/MEV-Boost path connects
the candidate block to the L1 proposer. Historical ordinary catch-up uses a
separate explicit recent-anchor mode. A failed live attempt cannot simply become
historical mode. Builder acknowledgement and a posting receipt do not establish
completion of every effect: partial consumption is supported. The
[settlement ownership contract](../../crates/eez-control-rpc/SPEC.md#8-settlement-ownership-after-submission)
owns reconciliation and request disposition.

## What the blobs publish

Composer publishes a compact binary replay record in EIP-4844 blobs. The native
profile contains one leading rollup-operations message, followed by complete
cross-chain semantic transactions when present, and an end-of-blob-stream marker.
It uses the pinned
[EEZ blob format](../../eez-core-protocol/docs/blobs/BLOB_FORMAT_SPEC.md);
this fork's native profile puts the complete stream into blobs with no calldata
tail.

| Published data | Contents |
| --- | --- |
| Ordinary L2 operations | Exact transaction bytes, including signatures for signed transactions; per-block transaction counts; beneficiaries and `extraData`; compact empty-block and repeated-metadata runs |
| Recorded L1 history | Native `0x46` history-update transactions in the ordinary prefix |
| Cross-chain semantics | Originating transaction data, call identities, calldata and value, return/revert data, and transaction, nesting and rollback markers |

The operations payload currently uses V1, while historical V0 remains readable;
the enclosing standardized EEZ stream remains version `00`. Cross-chain native
transactions and paired outbound user transactions are reconstructed from the
authenticated semantic stream rather than duplicated in the ordinary column.
The [native profile](../proposals/native-system-transactions.md#direct-v0-wire-contract)
and [operations codec](../../crates/eez-payload-codec/src/v0.rs) define this split.

A follower combines these published inputs with genesis, prior state, protocol
rules and canonical L1 context to reconstruct execution. Blobs do not contain a
full database snapshot or the signer's execution witnesses. Execution computes
the resulting state, receipts and logs. The attestation and settlement entries
are supplied through the L1 settlement transaction, whose public inputs bind
the selected blob hashes. Blob publication supplies replay data; contract
verification and canonical consumption establish settlement.

## Attestation and authority

The current backend is **ECDSA attestation**. `eez-proof-signer` independently
replays blocks from witnesses, checks the configured execution and settlement
rules, recomputes the public-input hash and signs it. The signer has no chain
RPC provider; Composer supplies the evidence required by the
[signer specification](../../crates/eez-proof-signer/SPEC.md).

The attestation flow is:

1. Composer sends the proposed block window, execution witnesses, L1-header
   evidence and settlement payload to the signer.
2. The signer independently validates execution, applicable Hydration rules,
   blob encoding, commitments and settlement effects, then recomputes the hash
   it authorizes. It does not blindly sign a Composer-supplied hash.
3. Composer includes the resulting 65-byte ECDSA signature in the L1 batch's
   proofs array.
4. EEZ recomputes the public-input hash from the submitted batch and calls
   `ECDSAProofSystem`, which checks recovery against the authorized attester.
5. Entry consumption checks starting rollup commitments and executes applicable
   effects. The deriver observes canonical consumption; L1 consensus determines
   later finality.

The public-input hash binds full mutable/static entries, selected blob hashes,
batch calldata, rollup-specific L1 context and the per-proof-system rollup/key
accumulator. Core can optionally bind the submitter; the current signer profile
does not support sender binding. The signature does not cover every transaction
argument: for example, Core's immediate-versus-queued dispatch counts are outside
the public input. See the exact
[multi-prover construction](../../eez-core-protocol/docs/MULTI_PROVER_SPEC.md) and
the fork's [ECDSA verifier](../../contracts/src/ECDSAProofSystem.sol).

An attestation authorizes a particular validated settlement hash. It does not
establish future inclusion, canonicality, finality or complete consumption of
every cross-chain effect. The
[signer guarantees](../../crates/eez-proof-signer/SPEC.md#11-what-the-signature-does-not-establish)
describe the precise limits.

The on-chain ECDSA verifier checks authorization of that hash. The attester is
trusted to perform validation; the signature is not an on-chain proof of the
execution trace. This deployment has neither an Optimism-style fault-proof path
nor a wired ZisK execution-proof path. The Hydration ZisK adapter exists, but
the real guest/prover and production integration remain outside this deployment.
A compromised attester key can authorize false claims within the remaining
on-chain checks. Separating the signer process from Composer does not create
independent organizational control of their keys.

The recorded deployment uses one attester. Core supports proof-system thresholds;
the fork's [attestation quorum procedure](../runbooks/attestation-quorum.md)
defines explicit multi-attester operation with separate verifier/key members.
Trust independence depends on who controls those members, not their process count.

Administrative authority also belongs in this model. ProxyAdmin owners can
replace contract implementations. The Core Rollup owner controls proof-system
membership, keys and threshold, and can call its root-replacement escape hatch
subject to registry restrictions. See
[Core Rollup](../../eez-core-protocol/src/rollupContract/Rollup.sol) and the
[manager/key upgrade policy](../runbooks/chiado-deployment.md#rollup-manager-and-coordinated-upgrades).

## Contract inventory

The [deployment script](../../scripts/deploy.sh) broadcasts the L1 infrastructure
and registers the rollup with its genesis block commitment:

| L1 contract | Role |
| --- | --- |
| Core `EEZ` registry/dispatcher | Register rollups, track commitments and ETH accounting, verify batches and dispatch cross-chain effects |
| Core `Rollup` manager | Configure this rollup's allowed proof systems, keys and threshold; supply the L1 context binding |
| Fork `ECDSAProofSystem` | Verify the authorized attester's signature over the batch public-input hash |
| EEZ and Rollup implementations, proxies and ProxyAdmins | Upgradeable instances and their separate upgrade authority |

The configured verification key binds the network profile and deployment
identities into Core's public inputs. Registration does not attest the signer
binary or every genesis JSON field. The RPC validation identity additionally
binds the complete chain document; see
[validation identity](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md).

The following L2 infrastructure is installed **in genesis**, including proxy
storage and administration, rather than broadcast as ordinary deployment
transactions:

| L2 contract | Public proxy address | Role |
| --- | --- | --- |
| `EEZL2` | `0x4B2760F84B83d6b3829E30A7573B0172B6d6402C` | L2-side cross-chain execution tables, calls and proxy management |
| `L1BlockhashContract` | `0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee0077` | Authenticated imported L1 number/hash pairs |
| `FeeVault` | `0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee0078` | Accumulate ordinary L2 base fees for treasury withdrawal |

Each proxy has an implementation and dedicated ProxyAdmin. The
[genesis generator](../../scripts/update-eezl2-genesis.sh) owns the fixed account
layout; the [history specification](../../contracts/L1_HISTORY_SPEC.md) and
[treasury runbook](../runbooks/fee-vault.md) own their behavior and upgrades.
Priority fees go to the block beneficiary selected by the producer.

Cross-chain identity proxies are created as integrations need them. Bridges,
tokens, oracle/PEPL applications and test probes are application deployments;
they are not implied by enabling the base rollup or its Hydration roles.
The counter at `0x0000000000000000000000000000000000000800` is an engine
precompile, not a Solidity deployment. The
[Hydration inventory](../hydration.md#activation-and-compatibility-contract)
defines its genesis activation and matching executor/signer rules.

## Networks and deployment records

| Environment | Settlement L1 chain ID | L2 chain ID |
| --- | --- | --- |
| Localnet | 414141 | 424242 |
| Lark staging | 686868 | 696969 |
| Chiado | 10200 | Selected per deployment |

Lark staging uses a separate private Ethereum PoS L1. The Hydration Lark chain
is not its settlement chain. Network selection is documented in the
[network index](../../deploy/networks/README.md); deployment operations and
qualification remain in the [Swarm guide](../../deploy/swarm/README.md).

The recorded Lark bootstrap used runtime revision `6b788a9e` and the Core pin
above, deploying EEZ, the ECDSA proof system and unchanged Core Rollup manager,
then registering rollup ID 1. The inventory records counter settlement and
L2/explorer readiness; this overview makes no fresh live-health or broader
cross-chain/recovery qualification claim.

L1 addresses vary per deployment. Use its generated `deployments.env` for the
registry, manager, proof system, implementation/admin addresses and rollup ID.
Use the accompanying generated genesis and profile for L2 bindings. Preserve
those records together; an address from a previous network or a base fixture
does not identify the active deployment.
