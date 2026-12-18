# Swarm testnets

**Using Lark?** [Connect a wallet or app](../../README.md#connect-to-lark).
The commands below are for operators. Run them from the repository root.

| Network | L1 / L2 IDs | First installation | Routine use |
| --- | --- | --- | --- |
| Localnet | 414141 / 424242 | [Provision 24 services](#reset-the-whole-localnet) | [Start and check](#run-check-and-stop) · [Explorers](#explorers) · [Validate](#cross-chain-validation) |
| Lark | 686868 / 696969 | [Bootstrap 25 services](#lark-bootstrap) | [Operate](#lark-operation) · [Public endpoints](#lark-public-endpoints) · [Wallets](#shared-ethereum-test-wallets) |

Both networks need Python 3, PyYAML, Docker Swarm and a persistent amd64 node.
Fresh setups use OpenSSL on the operator host to issue [signer certificates](../../docs/runbooks/attestation-quorum.md).
Use matching node, signer and deploy images. Existing plaintext stacks need a
coordinated switch to mutual TLS before using these binaries.
They run the same [core services](#services-and-interfaces). Lark adds an HTTPS gateway.
[Governance](#l1-governance), [reserves](#operational-funding) and
[recovery](#credentials-and-recovery) apply to both.

For public Ethereum, see [Sepolia L1 sync](#sepolia-l1-sync). This prepares
the execution and consensus databases independently of rollup deployment.

## Run, check and stop

Start an installed localnet and check the services.

```sh
sudo bash scripts/localnet.sh up
sudo bash scripts/localnet.sh status-all
sudo bash scripts/localnet.sh check-all
sudo bash scripts/localnet.sh check-explorers
sudo bash scripts/localnet.sh check-governance
```

Stop with `sudo bash scripts/localnet.sh down`. Images, keys and data persist.
Queues are in memory, so unsettled transactions may need resubmission.

| Task | Command |
| --- | --- |
| Verify a printed job completed with exit 0 | `sudo docker service ps JOB_NAME --no-trunc` |
| Read task logs | `sudo docker service logs --tail 100 JOB_NAME` |
| Check the last private bundle | `sudo bash scripts/localnet.sh check-pbs` |
| Probe a fresh bundle (spends 0.01 test ETH) | `sudo env EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE bash scripts/localnet.sh probe-pbs` |

## Reset the whole localnet

**Reset deletes localnet chain data, databases and keys.** It provisions both
chains, deploys the contracts, enables 2-of-3 settlement and L1 governance, and
starts both explorers. Use `down` and `up` for a normal restart.

Label the data node `platform.data=true` and prepare the [governance artifacts](#l1-governance).
Preview the resources before proceeding.

```sh
bash scripts/governance/prepare-swarm-governance.sh
sudo bash scripts/localnet.sh reset
```

For an installed network, `sudo bash scripts/localnet.sh reset --yes` reuses
the selected images and explorer access settings. For a first installation,
supply all five images. They must already exist locally. The default explorer
access is overlay-only. Set up [private host access](#explorers) before enabling it.

```sh
sudo env EEZ_LOCALNET_NODE_IMAGE=YOUR_NODE_IMAGE \
  EEZ_LOCALNET_SIGNER_IMAGE=YOUR_SIGNER_IMAGE EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE \
  EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  bash scripts/localnet.sh reset --yes
```

If setup stops, inspect the failed job. Run `sudo bash scripts/localnet.sh resume`
with the same image selections to keep the volumes, credentials and transaction journals.

## Explorers

Localnet reset installs both Blockscout instances. Use
`sudo bash scripts/localnet.sh check-explorers` to check indexing.
Lark exposes both explorers through the [HTTPS gateway](#lark-public-endpoints).

For private host access, reserve ports 18110 (L2) and 18112 (L1). Install
the firewall helper before publishing.

```sh
sudo install -m 0755 deploy/swarm/localnet/access/explorer-private-ports.sh /usr/local/sbin/eez-explorer-private-ports
sudo install -m 0644 deploy/swarm/localnet/access/explorer-private-ports.service /etc/systemd/system/eez-explorer-private-ports.service
sudo systemctl daemon-reload
sudo systemctl enable --now eez-explorer-private-ports.service
```

Then use `EEZ_LOCALNET_EXPLORER_ACCESS=private-host` with reset/resume or
`explorer-start`. Open the tunnel from your workstation.

```sh
ssh -N -L 18110:127.0.0.1:18110 -L 18112:127.0.0.1:18112 USER@SERVER
```

Open [L2](http://localhost:18110) or [L1](http://localhost:18112).
Check [canonical settlement](../../README.md#l1l2-settlement-correlation-rpc)
separately from explorer confirmation counts.

## Cross-chain validation

Use a healthy localnet with quorum and application fees enabled in both
directions. Both modes deploy contracts and spend fixture funds. Pause other
workloads using the same accounts. Build the [validation image](common/checks/Dockerfile.validation)
once per revision with the matching deployment image.

```sh
tag="eez-localnet-validation:$(git rev-parse --short HEAD)"
sudo docker build --build-arg DEPLOY_IMAGE="${EEZ_LOCALNET_DEPLOY_IMAGE:?Select the matching deploy image}" \
  -f deploy/swarm/common/checks/Dockerfile.validation -t "$tag" .
sudo env EEZ_LOCALNET_VALIDATION_IMAGE="$tag" bash scripts/localnet.sh validate smoke
```

`smoke` runs counter and nested cross-chain calls. Substitute `extended` for the
full pinned Core suite, inbound, outbound, mixed and state-chaining scenarios.
Allow several hours. The runner checks chain IDs and the Core pin before topping
up fixture account 2 from the poster (5 ETH for smoke, 100 ETH plus 1 per scenario
for extended).

Both modes check receipts, causal links and canonical blob evidence. Inspect
the printed service logs and `protocol-e2e/summary.json` in the evidence volume.
Preserve failed runs before retrying. Builder refunds, independent follower replay
and restart recovery have separate [Kurtosis tests](../../testing/kurtosis/README.md).

## Lark operation

Use the operator checkout and its matching state under `~/.config/eez-lark/`.
Set `LARK_SWARMPIT_URL` to the direct HTTPS origin. The [private operator guide](https://github.com/galacticcouncil/garden/tree/main/eez/tesnet)
lists the admin URL and access requirements.

```sh
python3 scripts/lark-swarmpit.py status --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py check --url "$LARK_SWARMPIT_URL"
```

`status` reports replicas. `check` runs readiness jobs and checks the public
endpoints. Use [check-governance](#l1-governance) to confirm the L1 commitment.

| Task | Replace `status` with |
| --- | --- |
| Stop or start the full EEZ stack, preserving data | `down` or `up` |
| Preview completed jobs and unused configs | `cleanup` |
| Remove reviewed jobs and configs, preserving volumes, secrets and rollback configs | `cleanup --apply` |
| Inspect stalled settlement | `diagnose` |

Reconcile manual changes in Swarmpit before running the controller. Repeat
the checks after startup. Lark has no automatic reset.

`cleanup --apply` backs up operator state and archives completed jobs. Run a
fresh check instead of resubmitting an archived job. Keep the matching helper
with the updated state because older versions cannot read the archive.

### Compatible node updates

Use the matching source checkout and published schema-2 manifest. Retain the
previous image and manifest for rollback. This updates Composer and fee caps
only. Execution or validation rule changes need a coordinated upgrade.

```sh
python3 scripts/lark-swarmpit.py upgrade-node --url "$LARK_SWARMPIT_URL" \
  --image ghcr.io/OWNER/NODE@sha256:DIGEST --runtime-manifest /path/to/manifest.json
```

## Shared Ethereum test wallets

Lark uses **22 independent test wallets**. The private
[Garden account list](https://github.com/galacticcouncil/garden/tree/main/eez/tesnet/accounts)
records assignments, initial funding and import instructions. Each person uses
the same address on both chains. Keep operator accounts separate.

`fund-test-wallets` funds three [public fixtures](common/fixtures/ethereum-wallets.json).
It cannot replenish the team wallets. Anyone with the fixture mnemonic can
spend those balances.

## Lark bootstrap

Only use this procedure for a new network. For a running installation use
[Lark operation](#lark-operation). Provision L1 and the builder/relay first,
then [activate L2](#activate-the-lark-rollup), [expose the gateway](#lark-public-endpoints)
and [enable governance](#l1-governance).

Store the API token at `~/.config/lark-swarmpit-token` with mode `600`.
Set `LARK_SWARMPIT_URL` to the direct HTTPS origin. Select one active amd64
manager with persistent local storage from the inventory.

```sh
python3 scripts/lark-swarmpit.py inspect --url "$LARK_SWARMPIT_URL"
```

Set `LARK_DATA_NODE` to the selected node ID and `EEZ_DEPLOY_TOOL_IMAGE` to
the digest-pinned deploy image available locally. The helper extracts and
verifies the validator generator and Foundry's `cast`.

```sh
sudo bash deploy/swarm/lark/scripts/tools.sh /tmp/eez-lark-tools "$EEZ_DEPLOY_TOOL_IMAGE"
python3 scripts/lark-swarmpit.py bootstrap-l1 \
  --url "$LARK_SWARMPIT_URL" --node-id "$LARK_DATA_NODE" \
  --validator-tool /tmp/eez-lark-tools/eth2-val-tools
python3 scripts/lark-swarmpit.py bootstrap-pbs \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

First L1 finality can take 30 minutes. The default timeout is one hour.
Interrupted commands leave submitted jobs running. Preserve operator state
and inspect the jobs before resuming.

## Activate the Lark rollup

Prepare `~/.config/eez-lark/rollup-images.json` with digest-pinned GHCR references
for `node`, `signer`, `deploy`, `explorer_backend` and `explorer_frontend`.
All five must allow anonymous pulls. Save the original schema-2 manifest as
`runtime-manifest.json` beside it. Check the source revision, Core pin and
Cargo.lock with Docker Buildx before provisioning.

```sh
python3 scripts/lark-swarmpit.py verify-rollup-images \
  --images ~/.config/eez-lark/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark/runtime-manifest.json
python3 scripts/lark-swarmpit.py bootstrap-rollup \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast \
  --images ~/.config/eez-lark/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark/runtime-manifest.json
```

Bootstrap creates role accounts and database credentials, deploys contracts,
starts L2, signers and explorers, and verifies a settled counter increment.
Preview the bundle offline with `prepare-rollup --inputs FILE` and the
[public example](lark/rollup.example.json).

### Manual staging images

If images are needed, build from a clean committed checkout before bootstrap.
Authenticate Docker to GHCR privately. Keep the output manifest and archive.

```sh
sudo bash deploy/swarm/common/build-images.sh \
  ghcr.io/your-account/eez-lark /absolute/path/to/new-build-output
```

Resume an interrupted push with
`sudo python3 deploy/swarm/common/publish-images.py /absolute/path/to/new-build-output/manifest.json`.
For CI promotion follow the [release runbook](../../docs/runbooks/public-release.md).

## Lark public endpoints

See [Connect to Lark](../../README.md#connect-to-lark) for both RPCs and explorers.
Point all four DNS names at the existing Traefik ingress before exposing the gateway.

```sh
python3 scripts/lark-swarmpit.py expose --url "$LARK_SWARMPIT_URL"
```

The gateway joins the `gateway` overlay using `websecure` and `myresolver`.
It rejects hostname collisions. Applications use JSON-RPC POST over HTTPS.
Explorer APIs and WebSockets follow the page origin.

Composer needs internal `debug_traceCall` to route wallet submissions.
The public fronts reject `debug_*`. The [Nginx filter](common/access/rpc.js)
rejects any request or batch containing `eez_executionWitnessByBlockHash`.

On older installations, install the gateway filter **before** enabling internal
HTTP debug. Check for `-32601` and `Method disabled on public RPC` on both chains.
Repeat `expose` to verify the installed routes. Send an ordinary L2 transfer
and confirm [settlement on L1](../../README.md#l1l2-settlement-correlation-rpc).
Finish fresh installations with [L1 governance](#l1-governance).

## Services and interfaces

| Stack suffix | Purpose |
| --- | --- |
| `l1` | Execution client, beacon and validator for the private Ethereum chain |
| `pbs` | Relay API and housekeeper with their own PostgreSQL and Redis |
| `builder`, `boost` | Builder execution, builder beacon and MEV-Boost for ordered L1 bundles |
| `peers` | Reconnect the three beacon nodes |
| `hydrationx` | Composer and its L1 beacon for L2 execution and settlement |
| `hydrationx-signers` | Three independent signers replay each batch |
| `explorers` | Two Blockscout instances, gateways, verifier and dedicated PostgreSQL |
| `access` | Lark only. HTTPS gateway to both RPCs and explorers |

Prefix stacks with `eez-localnet-` or `eez-lark-`. Swarm appends `_<service>`,
for example `eez-lark-hydrationx_composer`. Lark groups MEV-Boost with the builder.
The relay and explorers each run their own PostgreSQL within the network.
Co-located services provide no host redundancy.

Internal ports are `8545` for L1 execution, `18999` and `18998` for L1 and L2
Composer fronts, `18688` for L2 node tracing and `50061` for signer gRPC.
Keep Engine and signer interfaces private.

### Settlement attestation

Both testnets require two of three ECDSA signatures. Setup tests settlement
with all signers and again with signer 3 stopped. Losing two signers halts
settlement even if L2 continues producing blocks. See the [quorum runbook](../../docs/runbooks/attestation-quorum.md)
before changing signer membership.

## Fees and counter canary

Setup increments Hydration's counter at `0x0000000000000000000000000000000000000800`
and verifies its L1 settlement. Localnet uses [synthetic fee quotes](common/stacks/l2-fees.yml).
Lark uses separate role accounts and pricing.

## L1 governance

Prepare the contracts, Rust reader and pinned Safe 1.4.1 artifacts before
installation or verification. Use the initialized Core submodule, Foundry
1.7.1, Rust 1.96.0 and curl. Localnet also needs Linux and Python 3.12+.

```sh
bash scripts/governance/prepare-swarm-governance.sh
```

Localnet reset and resume install governance automatically. On Lark, after
[exposing the RPCs](#lark-public-endpoints), run the installer once.

```sh
python3 scripts/lark-swarmpit.py enable-governance --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

The installer funds the authority, deploys a separate 2-of-3 committee Safe,
then tests fast-track and veto. Use `stage-governance` to pause before handoff.
**Enabling transfers the manager and its own ProxyAdmin to the L1 executor in
two transactions.** Reserve the deployer until both complete. The registry and
EEZL2 ProxyAdmins retain their configured owners, normally the deployer.

| Network | Governance delay | Release notice | Cancellation notice |
| --- | --- | --- | --- |
| Localnet | 120 seconds | 1 hour | 30 minutes |
| Lark | 24 hours | 7 days | 1 hour |

Committee proposals wait 30 days. Mature calls have a seven-day execution window.
[V0](../../docs/hydration/governance.md#how-localnet-and-lark-identify-v0) records
the installed build. Runtime enforcement and OpenGov authentication are pending.

| Network | Verify ownership, committee, release and settlement |
| --- | --- |
| Localnet | `sudo bash scripts/localnet.sh check-governance` |
| Lark | `python3 scripts/lark-swarmpit.py check-governance --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast` |

Recheck after the next batch if `settled_after_handoff` is false. If interrupted,
inspect both owners and receipts, then resume with the original journal.
Localnet uses public fixture indices 11–14 and stores its records under
`artifacts/localnet/governance/`. One operator initially controls all four Lark
wallets. Back up `~/.config/eez-lark/` privately, including `governance/`.

## Operational funding

The [reserve policy](common/funding.json) targets 600,000 L1 test ETH for the
poster, 200,000 for the builder and 1,000 for the deployer. Localnet combines
treasury and poster. Lark keeps those roles separate.

The five-year estimate assumes one batch per 12-second slot, 16,777,216 gas,
six blobs, 2-gwei fee caps and a 0.01-ETH builder subsidy per batch.
Recalculate before increasing limits. Storage and uptime need separate planning.

Replenishment briefly pauses the builder and, on localnet, Composer.
Use `sudo bash scripts/localnet.sh fund-reserves` on localnet or the following on Lark.

```sh
python3 scripts/lark-swarmpit.py fund-reserves --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

## Credentials and recovery

Keep operator directories outside Git at mode `700` and files at `600`.
Services mount only their required Swarm secrets. Localnet uses public test keys.
Lark generates private role keys. Keep legacy `eez-lark-1` state separate.

Back up genesis, validator slashing data, JWTs, PBS bindings, deployment checksums,
wallets and paired databases together. Shared platform backups exclude these
databases. Test restores in isolation. Never overwrite live state with an old
journal or submit a replacement while a transaction's outcome is unknown.

For stalled settlement, compare L1 and embedded heads, check builder reserves
and inspect beacon peers. Repair only confirmed peer loss.

| Network | Diagnose | Repair |
| --- | --- | --- |
| Localnet | `sudo bash scripts/localnet.sh check-peers` | `sudo bash scripts/localnet.sh repair-peers` |
| Lark | `python3 scripts/lark-swarmpit.py diagnose --url "$LARK_SWARMPIT_URL"` | `python3 scripts/lark-swarmpit.py repair-l1-sync --url "$LARK_SWARMPIT_URL"` |

Docker keeps three 20 MiB logs per runtime task. Use Swarmpit on Lark and
`sudo docker service logs --tail 100 SERVICE` on localnet. Preserve chain and witness data.

## Sepolia L1 sync

The [sync stack](sepolia/sync.yml) runs Reth 2.11.0 and Lighthouse 8.3.3 on
Sepolia (11155111). There is no validator, signer, funded wallet or L2 in this
stack. It publishes no ports. Both clients use outbound peers.

Select an active amd64 Linux manager in Swarmpit with persistent storage.
Set `X_SWARMPIT_URL` to the direct HTTPS origin and `X_DATA_NODE` to its node ID.
Keep the API token at `~/.config/x-swarmpit-token` (mode 600). Back up the
private `~/.config/eez-sepolia/` operator directory (mode 700).

```sh
python3 scripts/sepolia-swarmpit.py render --node-id "$X_DATA_NODE" | docker stack config -c -
python3 scripts/sepolia-swarmpit.py bootstrap --node-id "$X_DATA_NODE"
python3 scripts/sepolia-swarmpit.py status
python3 scripts/sepolia-swarmpit.py check
```

`status` lists task states. `check` runs a disposable job on the private overlay.
Exit 20 means both clients have peers and are still syncing. When Reth reports
a pipeline checkpoint, the command prints the stage and height rounded down
to 500,000 blocks. This measures progress within that stage. Exit 0 requires
a recent head, finality past the pruning boundary and a non-optimistic beacon.
Inspect any other failure in Swarmpit before retrying.

Reth prunes bodies, receipts and transaction lookups before block 12,300,000.
The [disk guard](sepolia/sync.sh) stops clients below 256 GiB free. For a
controlled stop, scale beacon then execution to zero in Swarmpit and wait for
both tasks to exit. Restart in reverse order with the same volumes and JWT.
Never mount the execution database in Composer while standalone Reth is running.
If a write is inconclusive, compare `sync.json` with the live resources before
retrying. Preserve both volumes.

Before deploying L2, qualify a [version 11](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md)
Composer and signer set. Confirm a Sepolia builder accepts and includes
timestamp-pinned `eth_sendBundle` requests with EIP-7594 blob sidecars.
Composer uses this path even when a batch contains only the settlement transaction.
Keep standalone Reth running until the builder is ready.
Version 9 rejects headers from block 11,856,337 onward. See the
[Ethereum node requirements](../../docs/runbooks/ethereum-node.md).

### Sepolia contract preparation

The [preparation script](sepolia/contracts.py) deploys the EEZ implementation
and three ECDSA verifiers. It leaves the registry proxy, manager, genesis and
rollup registration for after sync. These four contracts alone cannot settle.

Use Foundry 1.7.1 with the pinned Core submodule initialized. Under
`~/.config/eez-sepolia/`, use separate private mnemonic files named
`mnemonic` (funded deployer) and `poster-mnemonic`. Keep files at mode 600.
Set `DEPLOYER` to the deployer's public address. The first command creates
three private attester mnemonics and estimates gas. Back up the directory
before the second command, which spends Sepolia ETH.

```sh
python3 deploy/swarm/sepolia/contracts.py --deployer "$DEPLOYER"
python3 deploy/swarm/sepolia/contracts.py --deployer "$DEPLOYER" --broadcast
```

Keep the deployer idle during deployment. Resume with the same files and
revision. Each signed transaction is saved before submission. The script
verifies its receipt, runtime and immutable address at the inclusion block.
If an RPC is behind, repeat the first command to check without sending.

Core v0.1.0 needs a new registry implementation. Keep the previous journal
and use the address recorded in `contract-registry-implementation-v0.1.0.json`
for the new proxy. Existing verifiers can be reused after the script checks
their creation bytes, receipts, code and signer addresses.

## Source layout and compatibility

Core v0.1.0 needs fresh L1 contracts, regenerated L2 genesis and matching
Composer, signer, follower and quorum tooling at RPC validation version 11.
Keep existing networks on their original images and scripts. An image update
alone cannot migrate a chain or replay old settlement calldata. See the
[compatibility rules](../../crates/eez-control-rpc/VALIDATION_IDENTITY.md#core-v010).

| Path | Purpose |
| --- | --- |
| `common/stacks/` | Shared service definitions and overlays |
| `common/checks/`, `common/rollup/` | Shared probes, settlement and quorum payloads |
| `common/pbs/`, `common/explorers/` | Shared service policy/startup |
| `common/access/` | Lark HTTPS routing and RPC filter |
| `common/funding.json` | Reserve targets, fee cap and subsidy budget |
| `localnet/network.yml`, `lark/network.yml` | Identities, placement and enabled components |
| `localnet/`, `lark/` | Docker/Swarmpit adapters, credentials and tests |
| `sepolia/` | Private L1 sync stack and readiness probe |

To check a template or run the Swarm tests, use the commands below.

```sh
python3 scripts/render-swarm.py localnet relay > /tmp/eez-relay.json
sudo docker stack config -c /tmp/eez-relay.json
python3 -m unittest discover -s deploy/swarm/common/tests -v
python3 -m unittest discover -s deploy/swarm/localnet/tests -v
python3 -m unittest discover -s deploy/swarm/lark/tests -v
python3 -m unittest discover -s deploy/swarm/sepolia/tests -v
node deploy/swarm/lark/tests/gateway.test.mjs
```

Use Foundry 1.7.1 on `PATH` for native signing checks. Changes to network
identity or genesis require a fresh network.
