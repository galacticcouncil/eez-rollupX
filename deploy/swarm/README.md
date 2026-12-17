# Swarm testnets

Run commands from the repository root. Requirements: Python 3, PyYAML, Docker
Swarm and a persistent amd64 data node. Localnet uses Docker; Lark uses the
Swarmpit API. Image builds are separate from deployment.

| Network | L1 / L2 IDs | Runtime services |
| --- | --- | --- |
| Localnet | 414141 / 424242 | 24, including both explorers |
| Lark | 686868 / 696969 | 25, including explorers and HTTPS gateway |

## Resource names

Use `eez-<environment>-<component>` for shared stacks and
`eez-<environment>-hydrationx[-<component>]` for the hydrationX rollup.
Swarm appends `_<service>`. Substitute `lark` for `localnet` on Lark.

| Localnet stack | Services |
| --- | --- |
| `eez-localnet-l1` | `execution`, `beacon`, `validator` |
| `eez-localnet-pbs`, `eez-localnet-builder`, `eez-localnet-boost` | Relay and databases, builder and its beacon, MEV-Boost |
| `eez-localnet-hydrationx` | `composer`, `beacon` |
| `eez-localnet-hydrationx-signers` | `signer-1` at bootstrap, then `signer-2` and `signer-3` for quorum |
| `eez-localnet-explorers` | `l1-blockscout`, `hydrationx-blockscout`, frontends, gateways, verifier and database |

Lark groups MEV-Boost with the builder. Both networks use `l1-beacon` and
`hydrationx-beacon` as distinct DNS aliases on the shared L1 overlay.
Chain data volumes include the chain ID, such as `eez-localnet-hydrationx-424242-node`.
Use lowercase `hydrationx` in resource names. Binary names, chain IDs, public
hostnames and environment variables stay unchanged.

**Existing installations** use the [previous operator scripts](https://github.com/galacticcouncil/hydrationX/tree/ee500b31/deploy/swarm)
until replaced. Localnet reset recognizes the old names and creates fresh state.
There is no in-place rename. Keep the existing Lark state in `~/.config/eez-lark-1/`
with its original checkout. Never copy it into the new operator directory.

## Run, check and stop

For an installed localnet:

```sh
sudo bash scripts/localnet.sh up
sudo bash scripts/localnet.sh status-all
sudo bash scripts/localnet.sh check-all
sudo bash scripts/localnet.sh check-explorers
sudo bash scripts/localnet.sh down
```

`up`/`down` preserve installed images, configuration, keys and data. Checks print a
one-shot job name; require `Complete` with exit 0:

```sh
sudo docker service ps JOB_NAME --no-trunc
sudo docker service logs --tail 100 JOB_NAME
```

Checks cover genesis, L1 progress/finality, retained canonical PBS delivery, L2
readiness and explorer indexing. A running container alone does not establish
settlement. Pending request queues are in memory; unsettled work may need
resubmission after restart. Coordinate lifecycle and fixture-wallet operations.

To exercise a fresh PBS delivery explicitly:

```sh
sudo env EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE bash scripts/localnet.sh probe-pbs
sudo bash scripts/localnet.sh check-pbs
```

The probe spends 0.01 test ETH and records its signed transaction. Inspect
inconclusive jobs before retrying. `EEZ_LOCALNET_WAIT_SECONDS` controls lifecycle
waits (default 180 seconds).

### Log retention

Localnet and Lark keep three 20 MiB Docker log files per runtime task.
Reth, rbuilder and Lighthouse disable their separate background log files.
Read localnet logs with `sudo docker service logs --tail 100 SERVICE` and
Lark logs through Swarmpit. Existing tasks keep their installed arguments
until updated. Changing retention leaves old files on persistent volumes.

## Reset the whole localnet

```sh
bash scripts/governance/prepare-swarm-governance.sh
sudo bash scripts/localnet.sh reset        # preview owned resources
sudo bash scripts/localnet.sh reset --yes  # erase and provision fresh state
```

Reset recreates L1, PBS, rollup contracts, Hydration L2, 2-of-3 attestation,
[L1 governance](#l1-governance) and both explorers. It destroys localnet chain/database state and keys. Installed images
and explorer access settings are reused; unrelated services and caches are left
alone. Use `down`/`up` to preserve the chain.

For first-time setup, run the preparation command above and select all five images explicitly:

```sh
sudo env EEZ_LOCALNET_NODE_IMAGE=YOUR_NODE_IMAGE \
  EEZ_LOCALNET_SIGNER_IMAGE=YOUR_SIGNER_IMAGE EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE \
  EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  bash scripts/localnet.sh reset --yes
```

Images must exist locally. The data node needs `platform.data=true`. Default
explorer access is overlay-only; configure private host access as described below
before selecting `EEZ_LOCALNET_EXPLORER_ACCESS=private-host`.

## Finish interrupted localnet setup

Run `sudo bash scripts/localnet.sh resume` with the original five image selections
when provisioning was interrupted. It reuses original volumes, credentials,
submitted jobs and transaction journals. Failed or ambiguous operations stop for
inspection; resume never regenerates credentials or blindly repeats broadcasts.

## L1 governance

Run `bash scripts/governance/prepare-swarm-governance.sh` as the operator before first
setup or after changing contracts. It needs the initialized Core submodule,
Foundry 1.7.1, Rust 1.96.0 and curl. It builds the contracts and Rust reader
and verifies the pinned Safe 1.4.1 archive. Localnet needs Linux and Python
3.12+ to reach its private RPCs.

Localnet reset and resume install governance after settlement quorum setup.
On an existing localnet use `sudo bash scripts/localnet.sh enable-governance`.
On Lark run the following after [exposing the RPCs](#lark-public-endpoints).

```sh
python3 scripts/lark-swarmpit.py enable-governance --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

The installer funds the authority with 1 L1 test ETH from the deployer,
deploys a separate 2-of-3 committee Safe and the governance contracts, then
exercises fast-track and veto with a read-only manager call. Localnet also
waits for normal execution. To pause here, use `stage-governance` in place
of `enable-governance`. **Enabling transfers the rollup manager and its own ProxyAdmin to
the L1 executor in two transactions.** Reserve the deployer until both complete.
The registry and EEZL2 ProxyAdmins keep their configured owners. Both default
to the deployer, who can still upgrade those implementations.

| Network | Governance delay | Release notice | Cancellation notice |
| --- | --- | --- | --- |
| Localnet | 120 seconds | 1 hour | 30 minutes |
| Lark | 24 hours | 7 days | 1 hour |

Committee proposals wait 30 days. Mature calls have a seven-day execution
window. The [V0 release](../../docs/hydration/governance.md#how-localnet-and-lark-identify-v0)
records the installed build. Runtime enforcement and OpenGov authentication
are pending.

Check ownership, committee, release and canonical settlement on the target network.
Recheck after the next batch if `settled_after_handoff` is false.

```sh
sudo bash scripts/localnet.sh check-governance
python3 scripts/lark-swarmpit.py check-governance --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

Localnet uses public fixture indices 11 (authority) and 12–14 (committee).
Its records are under `artifacts/localnet/governance/<genesis-file-sha256>/`.
Lark generates four separate wallets under `~/.config/eez-lark/` and keeps
records in its `governance/` subdirectory. One operator initially controls
all four wallets. Back up the entire directory privately, including the saved
genesis, signed `deployment.json` journal and reader `pins.json`. After an
interruption inspect receipts and both owners, then rerun `enable-governance`
with the same inputs before resuming setup. Never recreate a lost journal.

## Operational funding

The [shared policy](common/funding.json) gives both testnets these L1 reserves:

| Role | Test ETH |
| --- | ---: |
| Builder | 200,000 |
| Settlement poster | 600,000 |
| Deployer | 1,000 |

Localnet's treasury and poster share an account, retaining over the poster target
after builder funding. Lark uses separate private roles. L2 roles retain their
genesis prefunds; signers and infrastructure services have no gas expenses.

The budget covers five years of 366 days at one batch per 12-second L1 slot,
16,777,216 transaction gas and six blobs per batch, with 2-gwei execution/blob
fee caps and a 0.01-ETH builder subsidy. Recalculate before raising these limits
or adding spending. Funding does not guarantee storage capacity or uptime.

```sh
sudo bash scripts/localnet.sh fund-reserves
python3 scripts/lark-swarmpit.py fund-reserves \
  --url "$LARK_SWARMPIT_URL" --cast /path/to/pinned/cast
```

Replenishment records exact signed bytes and canonical receipts. It pauses the
builder so incoming funds cannot be auctioned back to the proposer. Localnet
also pauses Composer to avoid racing its shared treasury/poster nonce. Previous
replica targets are restored. Daily `up`/`resume` never repeat these transfers.

## Services and interfaces

| Services | Purpose |
| --- | --- |
| L1 execution, beacon, validator | Private Ethereum PoS chain |
| Relay API, housekeeper, PostgreSQL, Redis | Builder bids and proposer delivery |
| Builder execution, builder beacon, MEV-Boost | Ordered private bundles into L1 |
| Beacon peer manager | Reconnect the three genesis-bound consensus views |
| L2 Composer and dedicated L1 beacon | L2 production, cross-chain work and settlement |
| Three proof signers | Independent execution and 2-of-3 ECDSA attestation |
| Two explorer backends/frontends/gateways | L1 and L2 browsing |
| Explorer PostgreSQL and verifier | Isolated indexes and Solidity verification |
| Lark HTTPS gateway | Existing Traefik routing to EEZ endpoints |

Relay and explorer storage belongs to the stack; shared platform PostgreSQL is
not used. The peer manager has no signing secrets, Docker socket or published
ports. Co-located signers and single-node storage provide no host redundancy.
See [the architecture guide](../../docs/hydration/l2-architecture.md) for the
production and settlement lifecycle and deployed contracts.

Internal ports: execution RPC `8545`, L1/L2 Composer fronts `18999`/`18998`, L2 node
RPC/debug `18688`, signer gRPC `50061`. Application clients use Composer fronts;
explorer traces use the node RPC. Engine and signer interfaces stay private.

### Settlement attestation

Both testnets require two independent signatures from three configured signers.
One unavailable signer still permits settlement; two halt settlement while L2
production can continue. This changes proof authorization, not contract ownership.
Setup enables quorum automatically. To finish a pre-existing singleton rollout:

```sh
sudo --preserve-env=EEZ_LOCALNET_DEPLOY_IMAGE,EEZ_LOCALNET_NODE_IMAGE,EEZ_LOCALNET_SIGNER_IMAGE bash scripts/localnet.sh enable-quorum
python3 scripts/lark-swarmpit.py enable-quorum \
  --url "$LARK_SWARMPIT_URL" --cast /path/to/pinned/cast
```

Retain existing keys, deployment checksums and signed journals. The controller
checks all signer capabilities before activating the threshold and qualifies
settlement both normally and with signer 3 stopped. Each check maps the canary's
L2 receipt block to its exact L1 post and verifies the canonical receipt and signer
assignments. Retrying this read-only check keeps the signed canary. Never lower
the threshold automatically for recovery.
See [the quorum runbook](../../docs/runbooks/attestation-quorum.md).

## Fees and counter canary

Localnet setup enables synthetic fee quotes and verifies an increment of
Hydration's counter precompile at `0x0000000000000000000000000000000000000800`
through canonical settlement. Lark uses its own role accounts and pricing.
The [counter canary](common/stacks/l2-canary.yml) and
[fee overlay](common/stacks/l2-fees.yml) are shared templates; normal `up` preserves
installed settings.

## Explorers

Reset installs both explorers. Check them with `check-explorers`. For separate
installation after L2 deployment:

```sh
sudo bash scripts/localnet.sh explorer-prepare
sudo env EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  bash scripts/localnet.sh explorer-start
```

For private host access, reserve unused ports 18110 (L2) and 18112 (L1) and install
the firewall helper before publishing:

```sh
sudo install -m 0755 deploy/swarm/localnet/access/explorer-private-ports.sh /usr/local/sbin/eez-explorer-private-ports
sudo install -m 0644 deploy/swarm/localnet/access/explorer-private-ports.service /etc/systemd/system/eez-explorer-private-ports.service
sudo systemctl daemon-reload
sudo systemctl enable --now eez-explorer-private-ports.service
```

Then use `EEZ_LOCALNET_EXPLORER_ACCESS=private-host` with reset/resume or
`explorer-start`. From your workstation:

```sh
ssh -N -L 18110:127.0.0.1:18110 -L 18112:127.0.0.1:18112 USER@SERVER
```

Open `http://localhost:18110` or `http://localhost:18112`. Compare explorer records
against canonical RPC. L2 confirmation counts alone do not prove L1 settlement.
Historical internal-call indexing remains enabled and requires a node capable of
reconstructing authenticated L1 evidence after restart.

## Cross-chain validation

Run on a healthy localnet with quorum and application fees enabled in both
directions. Both modes deploy contracts and spend fixture funds. Stop any
other workloads using the same accounts. Build the [validation image](common/checks/Dockerfile.validation)
once per revision using the matching deployment image.

```sh
tag="eez-localnet-validation:$(git rev-parse --short HEAD)"
sudo docker build --build-arg DEPLOY_IMAGE="${EEZ_LOCALNET_DEPLOY_IMAGE:?Select the matching deploy image}" \
  -f deploy/swarm/common/checks/Dockerfile.validation -t "$tag" .
sudo env EEZ_LOCALNET_VALIDATION_IMAGE="$tag" bash scripts/localnet.sh validate smoke
```

`smoke` runs `counter`, `counterL2` and `nestedCounter`. For the full pinned
Core suite plus inbound, outbound, mixed, mixed-pure and state-chaining checks,
use the same image and allow several hours.

```sh
sudo env EEZ_LOCALNET_VALIDATION_IMAGE="$tag" bash scripts/localnet.sh validate extended
```

The job checks both chain IDs and the Core pin before topping up fixture account
2 from the local poster. The target is 5 ETH for smoke or 100 ETH plus 1 ETH per
scenario for extended. Both modes verify receipts, causal links and canonical
blob evidence. Extended also requires every discovered scenario to pass.

The command waits for the task and prints its service and evidence volume names.
Inspect `sudo docker service logs SERVICE` and `protocol-e2e/summary.json` in
that volume. Preserve failed runs before retrying. Each run has separate evidence
and reuses compiler caches for Core `84a5b520`. Extended streams selected Composer
and signer events through a read-only mount. The job has no Docker socket.

[Kurtosis](../../testing/kurtosis/README.md) still runs the release suite.
Builder refunds, follower replay and restart recovery have separate exercises.

## Lark bootstrap

Store the Swarmpit token in `~/.config/lark-swarmpit-token` with mode `600`.
Operator state defaults to `~/.config/eez-lark/` outside Git. Set
`LARK_SWARMPIT_URL` to the HTTPS origin and select `LARK_DATA_NODE` from inventory.
Initial provisioning requires one active amd64 manager for persistent local volumes.

```sh
python3 scripts/lark-swarmpit.py inspect --url "$LARK_SWARMPIT_URL"
sudo bash deploy/swarm/lark/scripts/tools.sh /tmp/eez-lark-tools
python3 scripts/lark-swarmpit.py bootstrap-l1 \
  --url "$LARK_SWARMPIT_URL" --node-id "$LARK_DATA_NODE" \
  --validator-tool /tmp/eez-lark-tools/eth2-val-tools
sudo bash deploy/swarm/lark/scripts/tools.sh /tmp/eez-lark-tools "$EEZ_DEPLOY_TOOL_IMAGE"
python3 scripts/lark-swarmpit.py bootstrap-pbs \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

The tool script extracts verified binaries from existing pinned images. Bootstrap
creates only `eez-lark-*`, generates private credentials and genesis, waits for
L1 finality, then funds/qualifies PBS. First finality can take 30 minutes;
`--timeout` defaults to 3600 seconds. Interrupted CLI calls leave submitted jobs
running. Preserve state and inspect ambiguous results before resuming.

## Activate the Lark rollup

Use an images JSON containing `node`, `signer`, `deploy`, `explorer_backend` and
`explorer_frontend` GHCR digests. Runtime images must match the original schema-2
manifest, checkout revision, Core pin and Cargo.lock. Packages must allow
anonymous pulls. CI release promotion follows the
[release runbook](../../docs/runbooks/public-release.md).

Manual staging builds require a clean committed checkout and GHCR publishing
access. Authenticate through Docker's private credential configuration; never put
a token on the command line:

```sh
sudo bash deploy/swarm/common/build-images.sh \
  ghcr.io/your-account/eez-lark /absolute/path/to/new-build-output
```

Node and signer share `Dockerfile.runtime`. Builds use bounded resources and
unique staging tags; release/latest tags are untouched. Retain the output manifest
and archive. After an interrupted push, resume without rebuilding:

```sh
sudo python3 deploy/swarm/common/publish-images.py /absolute/path/to/build-output/manifest.json
```

Put the manifest and five image references in the private operator directory:

```sh
python3 scripts/lark-swarmpit.py verify-rollup-images \
  --images ~/.config/eez-lark/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark/runtime-manifest.json
python3 scripts/lark-swarmpit.py bootstrap-rollup \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast \
  --images ~/.config/eez-lark/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark/runtime-manifest.json
```

Bootstrap generates independent role wallets and database/session credentials,
funds roles, deploys contracts, starts L2/explorers/quorum, and verifies a settled
counter increment. It reuses existing files and journals. Initial L2 role prefunds
are 1,000,000 test ETH each. Registry inspection needs Docker CLI/Buildx but no
local daemon. Manual publication is not CI qualification; live checks still apply.

## Prepare the Lark rollup bundle

For offline inspection, use [the public input example](lark/rollup.example.json)
with `prepare-rollup --inputs FILE`. This renders a bundle without generating keys
or deploying. Normal `bootstrap-rollup` constructs its own public inputs from
private role files; do not put credentials in the public example.

## Lark public endpoints

```sh
python3 scripts/lark-swarmpit.py expose --url "$LARK_SWARMPIT_URL"
```

| HTTPS hostname | Target |
| --- | --- |
| `rpc.eez.lark.hydration.cloud` | L2 Composer, chain 696969 |
| `rpc-l1.eez.lark.hydration.cloud` | L1 Composer, chain 686868 |
| `explorer.eez.lark.hydration.cloud` | L2 explorer |
| `explorer-l1.eez.lark.hydration.cloud` | L1 explorer |

DNS must already point to Lark. The EEZ gateway joins the existing `gateway`
overlay and uses Traefik's `websecure`/`myresolver` configuration. It rejects
hostname collisions and leaves shared routes unchanged. RPC supports JSON-RPC POST
over HTTPS. Explorer API and WebSocket URLs follow the page origin. The Lark
profile keeps `trace` for Blockscout and omits HTTP `debug`, so neither Composer
front registers `eez_executionWitnessByBlockHash`. Composer traces L2 submissions
in-process using the node's shared tracing quota. The embedded L1 retains its
private trace endpoint. Localnet retains the witness method
for validation. Repeating `expose` checks both public RPCs again. Finish setup
with [L1 governance](#l1-governance).

Older Composers require HTTP debug for L2 submission routing. Upgrade Composer
before disabling HTTP debug. Verify an ordinary signed transfer through the
public L2 RPC and confirm its inclusion and settlement. A head check alone
cannot detect a routing failure.

Existing stacks retain their installed launcher. An image-only update or a
restart will not apply the new RPC profile. Reconcile the Composer launcher
and environment with the deployment before treating an older gateway as
qualified. Keep Engine and signer transports internal.

## Lark operation

```sh
python3 scripts/lark-swarmpit.py status --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py down --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py up --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py check --url "$LARK_SWARMPIT_URL"
```

The controller checks saved definitions and live fingerprints before changes;
reconcile intentional Swarmpit edits first. Use the same state directory and
current helper throughout. Stop/start preserves data. Lark has no automatic reset.

Remove completed setup/check jobs and unused recorded configs periodically:

```sh
python3 scripts/lark-swarmpit.py cleanup --url "$LARK_SWARMPIT_URL"         # preview
python3 scripts/lark-swarmpit.py cleanup --url "$LARK_SWARMPIT_URL" --apply
```

Cleanup preserves runtime services, failed/incomplete jobs, rollback configs,
secrets and volumes. It backs up operator state and archives completed job
identities and task outcomes before removal. Archived jobs cannot be resubmitted;
run a fresh check/probe instead. Keep the updated helper and state together;
older helpers do not understand archived jobs. Transaction journals stay intact.

For a compatible RPC-only node update, use its matching source checkout and
schema-2 published manifest. Existing signer/deployment images are retained:

```sh
python3 scripts/lark-swarmpit.py upgrade-node --url "$LARK_SWARMPIT_URL" \
  --image ghcr.io/OWNER/NODE@sha256:DIGEST --runtime-manifest /path/to/manifest.json
```

The update changes only Composer's image and operational fee caps. Retain the old
image/manifest for rollback. Execution-rule or validation-identity changes require
the coordinated upgrade procedure, not this RPC-only path.

## Shared Ethereum test wallets

[Public Ethereum fixtures](common/fixtures/ethereum-wallets.json) use derivation
`m/44'/60'/0'/0/i`, indices 0–2. Explicitly fund them on both Lark chains:

```sh
python3 scripts/lark-swarmpit.py fund-test-wallets \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

Each receives 10,000 test ETH per chain. Repeats reconcile the same six transfers;
spent balances are not automatically refilled. Private operational keys stay
separate. These known-key accounts are for testnets only.

## Credentials and recovery

Local signing keys are public fixtures. Lark generates private role mnemonics,
validator/BLS keys and builder credentials. Both use random database passwords,
Engine JWTs and explorer session secrets. Keep operator directories at `700`, files
at `600`, outside Git. Services mount only their required Swarm secrets. Treasury
transactions are signed on the operator machine; remote jobs receive signed bytes.

Preserve genesis, validator slashing data, JWTs, PBS bindings, deployment checksums,
wallets and paired databases together. Do not overwrite live databases or restore
an old operator-state backup over newer services. Shared platform backups do not
cover these isolated databases; test paired restoration before destructive recovery.

For stalled settlement, check builder reserves, L1/embedded heads and beacon peers:

```sh
sudo bash scripts/localnet.sh check-peers
sudo bash scripts/localnet.sh repair-peers
python3 scripts/lark-swarmpit.py diagnose --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py repair-l1-sync --url "$LARK_SWARMPIT_URL"
```

Peer repair preserves identities and data. Use it after manually re-rendering
beacon/builder stacks. `restart-builder` targets builder execution only;
`probe-pbs --cast PATH` exercises a fresh private bundle. Inspect signed journals
after uncertain outcomes rather than selecting new nonces.

Logs rotate at 20 MB × 3 files per task. Check task containers/build caches
separately; never prune chain/witness data to reclaim routine disk usage. Complete
backup restoration, independent follower replay and ZisK proving need their own
qualification; basic readiness checks do not establish them.

## Source layout and compatibility

| Path | Purpose |
| --- | --- |
| `common/stacks/` | Shared service definitions and overlays |
| `common/checks/`, `common/rollup/` | Shared probes, settlement and quorum payloads |
| `common/pbs/`, `common/explorers/` | Shared service policy/startup |
| `common/funding.json` | Reserve targets, fee cap and subsidy budget |
| `localnet/network.yml`, `lark/network.yml` | Identities, placement and enabled components |
| `localnet/`, `lark/` | Docker/Swarmpit adapters, credentials and tests |

Render templates through the loader; normal commands do this automatically:

```sh
python3 scripts/render-swarm.py localnet relay > /tmp/eez-relay.json
sudo docker stack config -c /tmp/eez-relay.json
python3 -m unittest discover -s deploy/swarm/common/tests -v
python3 -m unittest discover -s deploy/swarm/localnet/tests -v
python3 -m unittest discover -s deploy/swarm/lark/tests -v
```

Use pinned Foundry 1.7.1 on `PATH` for native signing checks. Identity/genesis changes
require a fresh network; source refactoring alone requires no reset or migration.
