# Swarm testnets

Run commands from the repository root. Python 3 with PyYAML and Docker Swarm are
required. Local deployment uses Docker; Lark deployment uses the Swarmpit API.
Image building/testing is separate from deployment.

| Network | L1 / L2 | Available |
| --- | --- | --- |
| Localnet | 414141 / 424242 | Full stack, contracts, 2-of-3 ECDSA attestation, both explorers |
| Lark | 686868 / 696969 | Full stack, contracts, 2-of-3 ECDSA attestation, both explorers; optional HTTPS gateway |

Localnet runs the full stack on L1 **414141** and L2 **424242**:

- L1 execution client, beacon node and validator.
- PBS relay API and housekeeper, with their own PostgreSQL and Redis.
- Builder execution client, builder beacon node and MEV-Boost.
- Beacon peer manager to reconnect the three private consensus nodes.
- L2 Composer, three independent ECDSA proof signers and a dedicated L1 beacon node.
- L1 and L2 Blockscout explorers: two backends, frontends and gateways, a shared
  source verifier and stack-owned explorer PostgreSQL.

That is **24 runtime services**, plus one-shot genesis, funding, contract deployment
and validation jobs. Setup deploys the rollup contracts and enables the Hydration
L2 genesis profile. `up` resumes the components already installed.

## Run, check and stop

For an installed localnet:

```sh
sudo bash scripts/localnet.sh up
sudo bash scripts/localnet.sh status-all
sudo bash scripts/localnet.sh check-all
sudo bash scripts/localnet.sh check-explorers
sudo bash scripts/localnet.sh down
```

`up` resumes installed images, configuration and fee settings. It does not rebuild,
regenerate genesis, deploy contracts or fund wallets. `down` preserves all state.
Both wait for task completion in dependency order. Unsettled request queues are
in memory; clients may need to resubmit after restart.

Checks print a finite job name. Require `Complete` with exit 0:

```sh
sudo docker service ps JOB_NAME --no-trunc
sudo docker service logs --tail 100 JOB_NAME
```

Checks bind L1 execution/consensus to expected genesis, require advancement/finality,
validate PBS and inspect L2 deployment checksums, counter and safe head. Explorer
checks require working APIs and indexed blocks. They do not establish independent
follower replay, ZisK proving, durable queues or tested backup restoration.

PBS checks require a retained canonical-delivery proof. Reset creates it. For an
existing installation without `/pbs/canary.json`, select its matching deployment
image and explicitly send one 0.01 test-ETH private bundle:

```sh
sudo env EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE bash scripts/localnet.sh probe-pbs
sudo bash scripts/localnet.sh check-pbs
```

The probe waits for builder readiness, journals signed bytes before submission and
submits to one target block. Partial journals fail closed; missed targets are not
automatically retried. Successful inclusion saves the proof in the PBS volume.
Read-only checks require the expected builder identity/coinbase, canonical receipt,
relay delivery, matching execution heads and validator registrations. An idle
builder need not produce empty bids; retained proof does not prove a fresh delivery.

`start`/`stop` control L1 only; `l2-start`/`l2-stop` control L2;
`explorer-stop` controls explorers. Use `up`/`down` for the whole installed network.
`EEZ_LOCALNET_WAIT_SECONDS` sets lifecycle timeouts (default 180, range 1–9999).
After a timeout inspect the reported task before retrying. Do not run concurrent
setup/lifecycle operations or share validator keys/writable datadirs.

Setup binds the three persistent beacon peer identities after L2 starts, so a
canonical beacon with a new task IP can reconnect to its existing peers.
The peer-manager Swarm service checks these genesis-bound identities every 30
seconds and refreshes Lighthouse's managed peer connections using current ENRs.
It also refreshes registrations after a beacon restarts. Its budget is 0.25 CPU
and 128 MiB; it has no signing secrets, Docker socket or published ports.
Peer trust controls connection retention, not block or proof validation.
`up`/`down` retain these installed arguments. After manually re-rendering the L1
or builder stack, run `sudo bash scripts/localnet.sh repair-peers` to restore the
mesh. The command reads genesis-bound identities and updates only the two owned
Lighthouse service commands; it preserves keys, datadirs and other arguments.

## Finish interrupted localnet setup

`up` starts installed services. To finish provisioning after an interrupted reset,
use the same five image selections as that reset and run:

```sh
sudo env EEZ_LOCALNET_NODE_IMAGE=YOUR_NODE_IMAGE \
  EEZ_LOCALNET_SIGNER_IMAGE=YOUR_SIGNER_IMAGE EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE \
  EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_ACCESS=private-host bash scripts/localnet.sh resume
```

Use `overlay` access when private host explorer ports are not configured. Resume
requires the existing L1 preparation, all localnet volumes and original secrets.
It shares the setup lock, creates missing stacks and checks submitted jobs instead
of repeating funding, private bundles or contract deployments. Failed or uncertain
jobs stop progress for inspection. Installed stack definitions are preserved;
partial stacks are rejected. It never resets the chains or generates replacement
credentials. Stop/start an already installed stack with `down`/`up`.

## Reset the whole localnet

Preview first, then explicitly erase and recreate the local network:

```sh
sudo bash scripts/localnet.sh reset
sudo bash scripts/localnet.sh reset --yes
```

Reset deletes current local chains, validators, relay/explorer databases, caches
and localnet secrets. It generates fresh state, deploys the pinned Core/rollup
contracts, funds the builder with 200,000 fixture ETH, proves a PBS delivery, starts L2
with synthetic fee quotes, increments the fresh native counter and starts both
explorers. It does not remove unrelated services, images, caches or saved evidence.
Erased state has no rollback; use `down`/`up` to retain the chain.

Both networks use the [shared five-year funding policy](common/funding.json):
200,000 test ETH for the builder, 600,000 for the L1 settlement poster, and 1,000
for the deployer. Localnet's treasury and poster share a fixture account; after
funding the builder it retains more than the poster target. Lark uses separate
private roles. Signers, validators, Redis, PostgreSQL and explorers need no gas
wallet. L2 block production and native history updates charge no account fees;
L2 role accounts retain their genesis prefunds.

The reserves cover five years of 366 days, one batch every 12-second L1 slot,
the current 16,777,216 transaction gas / six-blob limits and the configured
2-gwei execution/blob fee caps. The builder subsidy is **0.01 test ETH** per
winning block, with payout-gas headroom. New fork rules, higher fee caps, larger
subsidies or additional spending require recalculating the budget. This is a
funding budget, not a storage-retention or uptime guarantee.

Replenish an existing installation explicitly:

```sh
sudo bash scripts/localnet.sh fund-reserves
python3 scripts/lark-swarmpit.py fund-reserves \
  --url https://swarmpit.lark.hydration.cloud --cast /path/to/pinned/cast
```

Funding journals retain exact signed bytes and reconcile canonical receipts.
The builder is paused while its top-up lands so it cannot auction the incoming
funds back to the proposer. Localnet also pauses Composer to avoid racing its
shared treasury/poster nonce; both services return to their previous replica
targets. `up` and `resume` never repeat these transfers automatically. If L1
produces empty blocks while settlement stalls, inspect the builder balance and
payout errors.

Requires a single-node Swarm with `platform.data=true` on the data node. Images
must already exist locally. Reset infers node/signer/deploy/backend/frontend images
and private-host explorer access from installed services. For a fresh installation
or missing services, select all five explicitly:

```sh
sudo env EEZ_LOCALNET_NODE_IMAGE=YOUR_NODE_IMAGE \
  EEZ_LOCALNET_SIGNER_IMAGE=YOUR_SIGNER_IMAGE EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE \
  EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  bash scripts/localnet.sh reset --yes
```

The pinned upstream builder image must also exist locally:

```sh
sudo docker pull ethpandaops/reth-rbuilder@sha256:916ba84da2690e3e368f57da5b0c73bfd919b452de8b95f64895846e0f3a8308
```

Reset checks images and ownership before deleting state. Initial finality can take
30 minutes or more. `EEZ_LOCALNET_SETUP_WAIT_SECONDS` controls each phase's timeout
(default 3600, range 1–9999). Failed jobs remain for inspection. No automatic retry
of uncertain funding or contract broadcasts is allowed; inspect receipts/state.
For another full reset after partial setup, supply missing image selections again.

Source builds use [Dockerfile.runtime](../../Dockerfile.runtime),
[Dockerfile.signer](../../Dockerfile.signer) and the
[deployment tooling image](../../testing/kurtosis/Dockerfile.deploy), with matching
source/protocol revisions. Build sequentially to bound memory. Explorer image
sources are documented [beside their assets](../explorers/README.md). Public release
artifacts follow the [release procedure](../../docs/runbooks/public-release.md).

## Services and interfaces

| Services | Purpose |
| --- | --- |
| Execution, beacon, validator | Canonical PoS L1; validators propose through MEV-Boost |
| Relay PostgreSQL, Redis | Stack-contained durable relay records and fast coordination |
| Relay housekeeper, API | Duties/database migrations; receive bids and deliver winning payloads |
| Builder execution, builder beacon | Separate chain views/datadirs used to construct payloads |
| Beacon peer manager | Refresh known peers and their current addresses after disconnects/restarts |
| MEV-Boost | Connect proposer to relay bids and payloads |
| Composer, three proof signers, L2 beacon | L2 execution/cross-chain scheduling, 2-of-3 ECDSA attestation and L1 consensus access |
| Explorer PostgreSQL, two backends/frontends/gateways, verifier | Index both chains and provide browser/API/source-verification access |

Localnet and fully bootstrapped Lark each have 24 runtime services with both explorers.
Lark's optional public-access gateway brings its total to 25.
PostgreSQL/Redis belong to each stack, never the shared server database. All data
services use external volumes and stop-first updates on the selected data node.
Local L1 has 64 validators, 12-second slots and Fulu/BPO1 from genesis.

Contract deployment binds genesis to the selected network, deploys pinned Core
contracts and registers rollup 1. A persistent start marker prevents blind
rebroadcast after partial failure. Runtime startup verifies deployment checksums.
[Hydration configuration](../../docs/hydration/localnet.md) owns genesis hooks;
[L2 architecture and lifecycle](../../docs/hydration/l2-architecture.md) explains execution.

On local overlay `eez-localnet_l1`:

| Endpoint | Purpose |
| --- | --- |
| `execution:8545` / `beacon:5052` | L1 execution / consensus RPC |
| `eez-node:18688` | Standard L2 RPC, including `debug_*` |
| `eez-node:18999` / `eez-node:18998` | L1 / L2 cross-chain fronts; `eez_*` on Composer fronts |
| `eez-proof-signer:50061` | Internal prover gRPC |
| `eez-proof-signer-2:50061`, `eez-proof-signer-3:50061` | Independent quorum members, internal gRPC |
| `eez-beacon:5252` | Dedicated L1 beacon API |

Embedded L1 RPC is loopback-only inside Composer at `127.0.0.1:18545`.
No chain administrative/RPC host ports are published.

### Settlement attestation

Both full-stack profiles require **two of three** independent ECDSA signers.
Each signer re-executes the batch with its own key and registered verifier/vkey;
Core verifies the signatures and enforces threshold two on-chain. One unavailable
signer permits settlement; two unavailable signers halt settlement while local
block production can continue. This is settlement attestation, not a multisig
change to contract ownership. Co-located signers do not provide host redundancy.

Fresh setup first synchronizes the embedded L1 with the singleton deployment,
then registers the two additional verifiers, publishes the explicit roster and
waits for all signer endpoints, then checks all three capabilities against a
validation identity derived from the checksummed local genesis and deployment
bindings before activating threshold two. The shared probe follows the portable
validation-identity vectors; signer startup logs are not an activation authority.
Qualification settles a new counter transaction, repeats with signer 3 stopped,
checks the actual batch proof assignments and restores the signer. Signer keys
need no ETH. Localnet uses public fixture indices 1, 8 and 9; Lark retains signer
1 and generates two private wallets and separate Swarm secrets.

Existing installations can run the same resumable upgrade:

```sh
# Use the deployment/node/signer image selections from the original setup.
sudo --preserve-env=EEZ_LOCALNET_DEPLOY_IMAGE,EEZ_LOCALNET_NODE_IMAGE,EEZ_LOCALNET_SIGNER_IMAGE bash scripts/localnet.sh enable-quorum
python3 scripts/lark-swarmpit.py enable-quorum \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

The upgrade preserves genesis, state, manager and signer 1. Exact signed admin
transactions are journaled before submission. Inspect failed or inconclusive jobs;
do not delete journals or replace keys/nonces to force a retry. Lark journals and
mnemonics stay under its private state directory; local fixture journals are in
`artifacts/localnet/attestation/`, keyed by the network profile. A singleton
rollback requires a deliberate owner-authorized threshold change; see the
[quorum contract and upgrade order](../../docs/runbooks/attestation-quorum.md).

Validation predicates require a successful single Swarm task, including their
canonical chain and batch checks, even when Swarmpit's log endpoint is unavailable.
Where Lark HTTPS access is provisioned, the operator can reconcile exact signed
transaction hashes through its genesis-bound RPC fronts. Private bootstrap keeps
using overlay jobs. Neither path selects a replacement nonce after uncertainty.
Use the current lifecycle helper to manage the additional signer/peer roles;
older helpers do not know those roles. Genesis and historical batch decoding are
unchanged, and stopping the peer service does not change on-chain proof policy.

## Fees and counter canary

`l2-start` applies the fee-disabled base; ordinary L2 gas fees remain. Whole reset
enables synthetic application fee quotes in both directions. To apply that profile
manually, keep the same installed images:

```sh
definition="$(python3 scripts/render-swarm.py localnet l2 l2-fees)"
sudo env EEZ_LOCALNET_NODE_IMAGE=YOUR_NODE_IMAGE EEZ_LOCALNET_SIGNER_IMAGE=YOUR_SIGNER_IMAGE \
  docker stack deploy --detach=true --resolve-image never -c - eez-localnet-l2 <<< "$definition"
```

This restarts Composer. Wait for rollout/catch-up and reconcile unsettled requests.
The profile assumes test ETH parity, zero fixed costs/risk, 20% profit allowance
and 90% L1 refund request. It is not Lark pricing. Daily `up` preserves it;
`l2-start` deliberately reapplies the base without reversing historical fees.

A finite counter exercise spends fixture gas and verifies canonical settlement:

```sh
definition="$(python3 scripts/render-swarm.py localnet l2-canary)"
sudo env EEZ_LOCALNET_DEPLOY_IMAGE=YOUR_DEPLOY_IMAGE docker stack deploy --detach=true \
  --resolve-image never -c - eez-localnet-l2-canary <<< "$definition"
sudo docker service ps eez-localnet-l2-canary_canary --no-trunc
sudo docker service logs --tail 100 eez-localnet-l2-canary_canary
```

Require `Complete`/exit 0 and `PASS`. Reset includes this exercise. An unchanged
stack deploy does not rerun it; an intentional new run uses
`sudo docker service update --force --detach=true eez-localnet-l2-canary_canary`.

## Explorers

Reset installs both explorers. To install them separately after L2 deployment:

```sh
sudo bash scripts/localnet.sh explorer-prepare
sudo env EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE \
  bash scripts/localnet.sh explorer-start
```

The default is overlay-only access. For private-host access, install the firewall
helper before publishing ports; this changes host firewall configuration:

```sh
sudo install -m 0755 deploy/swarm/localnet/access/explorer-private-ports.sh /usr/local/sbin/eez-explorer-private-ports
sudo install -m 0644 deploy/swarm/localnet/access/explorer-private-ports.service /etc/systemd/system/eez-explorer-private-ports.service
sudo systemctl daemon-reload
sudo systemctl enable --now eez-explorer-private-ports.service
sudo env EEZ_LOCALNET_BLOCKSCOUT_IMAGE=YOUR_BACKEND_IMAGE \
  EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE=YOUR_FRONTEND_IMAGE EEZ_LOCALNET_EXPLORER_ACCESS=private-host \
  bash scripts/localnet.sh explorer-start
```

The helper reserves local ports 18110 (L2) and 18112 (L1). Check they are free first.
Tunnel from your workstation:

```sh
ssh -N -L 18110:127.0.0.1:18110 -L 18112:127.0.0.1:18112 USER@SERVER
```

Open `http://localhost:18110` or `http://localhost:18112`; inspect `/api/v2/stats`
and run `check-explorers` above. Compare indexed heads/receipts to canonical RPC.
For permanent tailnet access, inspect `tailscale serve status` and preserve all
existing routes. Add private routes only on free ports; never enable public Funnel.
Solidity source verification is enabled; Vyper is disabled for the pinned verifier.

## Cross-chain validation

Requires healthy L1/PBS/L2 and application fees enabled in both directions. Select
an existing validation image matching deployed contracts, protocol and checkout.
The finite Swarm job spends fixture gas and deploys test contracts. It exercises
`counter`, `counterL2` and `nestedCounter`, with execution/state-table assertions
and independent canonical receipt, causal, KZG/blob and native-semantics checks.

```sh
sudo docker volume create eez-localnet-protocol-84a5b520-out
sudo docker volume create eez-localnet-protocol-84a5b520-cache
stamp=$(date -u +%y%m%d%H%M)
evidence="eez-localnet-validation-$stamp"
sudo docker volume create "$evidence"
definition="$(python3 scripts/render-swarm.py localnet cross-chain)"
sudo env EEZ_LOCALNET_VALIDATION_IMAGE=YOUR_VALIDATION_IMAGE \
  "EEZ_LOCALNET_VALIDATION_VOLUME=$evidence" "EEZ_LOCALNET_CHECKOUT=$PWD" \
  docker stack deploy --detach=true --resolve-image never -c - "eez-localnet-validation-$stamp" <<< "$definition"
sudo docker service ps "eez-localnet-validation-${stamp}_check" --no-trunc
sudo docker service logs -f "eez-localnet-validation-${stamp}_check"
```

Require `Complete`/exit 0 and passing `protocol-e2e/summary.json` in the evidence
volume. Retain failures before retrying. Use a unique evidence volume per run and
never run workloads sharing funding accounts concurrently. Cache names above bind
Core pin `84a5b520`; update template/cache names for another pin.

The [validation image](common/checks/Dockerfile.validation) inherits a matching
deployment-tool image and adds independent verifier tools plus GNU awk. Build only
when needed. The job mounts deployment/Git metadata read-only, with no node data,
Docker socket or published ports. These three scenarios do not qualify the full
protocol suite, builder refunds, follower replay, crash recovery or ZisK proving.
Store run evidence outside Git.

## Lark bootstrap

Store the user-supplied API key in `~/.config/lark-swarmpit-token` (mode `600`).
Set `LARK_SWARMPIT_URL` to the HTTPS origin and select `LARK_DATA_NODE` from inventory.
Initial provisioning requires a single active amd64 manager, since the Swarmpit
volume API creates local volumes there. No unrelated services or node labels change.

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

The tool script extracts verified binaries from pinned existing images; it does
not build images or start the extraction container. The deployment-tool image
must contain pinned Foundry 1.7.1. Bootstrap uses fresh genesis/credentials, provisions
only `eez-lark-1-*`, waits for first finality, adds isolated relay storage, funds the
fresh builder with 1000 test ETH and proves a private bundle reached canonical L1.
The builder uses a 0.01 test-ETH subsidy and private peer discovery; no public peer
ports open. Local fixture keys/genesis and synthetic fee pricing are unsupported.

State defaults to `~/.config/eez-lark-1/`; `--state-dir` may select another directory
outside Git. Confirmed submissions resume from saved state. Partial genesis,
resource collisions, missing ownership state and ambiguous POSTs fail closed.
Initial finality can take 30 minutes; `--timeout` defaults to 3600 seconds per phase.
Interrupting the CLI leaves submitted jobs running. Inspect retained jobs before
recovery; never regenerate credentials or blindly retry broadcasts.

## Prepare the Lark rollup bundle

The existing Lark L1/PBS stays in place. Its rollup bundle reuses the shared L2,
deployment and explorer templates, with L1 **686868** / L2 **696969**, the selected
data node, isolated storage and private role-secret references.

Copy [the public input example](lark/rollup.example.json) into the private operator
configuration directory and fill in the existing preparation receipt/node ID,
five tested image digests, role addresses and explicit L2 prefunds:

```sh
install -m 0600 deploy/swarm/lark/rollup.example.json ~/.config/eez-lark-1/rollup-inputs.json
# Fill the placeholders before running:
python3 scripts/lark-swarmpit.py prepare-rollup \
  --inputs ~/.config/eez-lark-1/rollup-inputs.json > /tmp/eez-lark-rollup-bundle.json
```

Use the exact `receipt` returned by `status`; its genesis hashes/time are checked
against the remote prepared metadata before any contract broadcast. Deployment,
posting, attestation, oracle-updater and keeper roles must be distinct private
accounts. The L1 funding treasury remains separate. Treasury owner/recipient may
reuse a declared private role. Prefunds use declared addresses and positive decimal
wei strings; fund the roles needed for initial L2 transactions. Public localnet
fixtures and system/predeploy addresses are rejected.

The command is **offline preparation only**. It emits three stack definitions,
content-addressed public configs, the Hydration-enabled genesis base, image
references, and required secret/volume names. It never reads an API token,
generates credentials, writes operator state, submits transactions or deploys
services. Explicit inputs determine output; ambient image variables are ignored.
Image digests are assertions until independently verified; the bundle reports
qualification/deployment as incomplete. The example deliberately contains invalid
placeholders.

| Secret | Consumers and contents |
| --- | --- |
| `eez-lark-1-deployer-env` | Finite deployment job: exactly `EEZ_DEPLOY_KEY`, `EEZ_L1_POSTER_KEY`, `EEZ_PROOF_SIGNER_KEY`, one `NAME=0x…` line each; private keys must derive the declared deployer/poster/attester. |
| `eez-lark-1-node-env` | Composer only: posting key and approved node settings. |
| `eez-lark-1-signer-env` | Signer only: attestation key and approved signer settings. |
| Explorer database/session secrets | Stack-contained PostgreSQL initialization and the corresponding explorer backend. |

The deployment job uses the existing pinned Core deployment tooling and a finalized
L1 anchor. It verifies prepared-genesis identity, genesis-base checksum and credential
addresses before claiming an empty deployment volume. Failed/partial broadcasts
retain that claim and cannot be automatically repeated. Successful output includes
public deployment checksums; runtime services mount it read-only.

The private-Ethereum runtime selector remains upstream `EEZ_L1_CHAIN=devnet` for
both networks; this is independent of the localnet deployment name.

## Activate the Lark rollup

Use the five GHCR digests in an images JSON object with `node`, `signer`, `deploy`,
`explorer_backend` and `explorer_frontend` keys. The first three must match the
original schema-2 manifest from a runtime build at this checkout's revision and
Core pin. Keep that manifest unchanged. Production releases follow the
[artifact/release procedure](../../docs/runbooks/public-release.md). Lark also
supports the manual staging build below, without GitHub CI. A manifest records
image identity; it does not prove that CI passed. Moving tags and unpublished
runtime candidates are rejected.

For manual Lark builds, authenticate Docker to GHCR, then run from a clean checkout:

```sh
sudo bash deploy/swarm/common/build-images.sh \
  ghcr.io/your-account/eez-lark /absolute/path/to/new-build-output
```

Use a namespace where your account can publish; organization policy may restrict
classic PAT access. The registry prefix is a command argument, not a profile or
application setting. Authenticate with a classic PAT carrying `write:packages`;
the token is needed only by the publisher, never by Lark services. Use the Docker
credential configuration belonging to the command's user, or pass its private
directory with `sudo env DOCKER_CONFIG=...`. Never pass token values on the command
line. The command builds node, signer and deployment images from
committed sources, sequentially with a six-CPU/24-GiB cap, then pushes unique
`manual-<UTC timestamp>-<commit>` tags. It does not change release or `latest` tags.
Its `manifest.json` explicitly records `build_method: manual` and pending live
qualification. The accompanying binary archive contains the five shipping
executables/helpers; it is not a CI native-test payload. Retain the output and
build log. A failed push may leave earlier images in GHCR; it never deploys them.
The local manifest is saved before publication. After resolving registry access,
resume with the same Docker credential configuration, without rebuilding:

```sh
sudo python3 deploy/swarm/common/publish-images.py /absolute/path/to/build-output/manifest.json
```

The publisher checks all three image IDs, source labels and the binary archive
before uploading. The manifest stays unpublished until all three pushes succeed.
Set the packages' visibility to public in GitHub before anonymous verification.

Copy the resulting manifest to the private operator directory and put its three
digest references, plus the two explorer digests, in `rollup-images.json`. GHCR
packages must allow anonymous pulls before the verifier below will accept them.
Manual builds skip hosted CI; bootstrap's receipt, settlement and readiness checks
still run. Full cross-chain/blob and recovery qualification remain separate.

Verify availability before provisioning:

```sh
python3 scripts/lark-swarmpit.py verify-rollup-images \
  --images ~/.config/eez-lark-1/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark-1/runtime-manifest.json
```

Requires Docker CLI/Buildx, but no local Docker daemon. Registry inspection uses
an empty temporary credential configuration; it checks digest, linux/amd64 and,
for runtime images, revision/source/protocol/profile labels. It downloads image
metadata only, and does not push images or change package visibility.

After L1/PBS is running and qualified, use the pinned Foundry tool:

```sh
python3 scripts/lark-swarmpit.py bootstrap-rollup \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast \
  --images ~/.config/eez-lark-1/rollup-images.json \
  --runtime-manifest ~/.config/eez-lark-1/runtime-manifest.json
```

The command runs image checks again before creating credentials. It claims only
unused EEZ names, backs up operation state, generates seven independent role
wallets/mnemonics and explorer passwords in the private state directory, then
constructs the bundle from their public addresses. Private values stay out of
public configs and host command arguments. Existing wallet files are reused and
checked; they are never silently replaced. Each private L2 role receives 1,000,000
test ETH in fresh genesis. The existing L1 treasury funds the separate deployer
and poster with 1,000 test ETH each, using recorded, locally signed transactions.
The treasury mnemonic never goes to a remote job.

Bootstrap uploads only owned configs/secrets, deploys contracts once, starts L2
and both explorers through the common dependency engine, then submits one signed
counter increment. It requires the exact receipt/effect and canonical L1 registry
commitment advancement before accepting L2/explorer readiness. A lost response,
failed one-shot job or partial contract broadcast stops the sequence and retains
its state. Rerun with the same inputs/checkout to observe confirmed submissions;
an inconclusive POST is never blindly retried. Do not delete claims or create
replacement transactions as a recovery shortcut.

Images are published separately from this command. No deployment has been qualified
merely because these scripts/tests pass. Access remains overlay-only until the
gateway below is installed. Full cross-chain/blob exercises and paired
backup/restore need their own live qualification.

## Lark public endpoints

After successful bootstrap, install the EEZ gateway:

```sh
python3 scripts/lark-swarmpit.py expose --url "$LARK_SWARMPIT_URL"
```

| HTTPS endpoint | Target |
| --- | --- |
| `rpc.eez.lark.hydration.cloud` | L2 Composer front; chain 696969 |
| `rpc-l1.eez.lark.hydration.cloud` | L1 Composer front; chain 686868 |
| `explorer.eez.lark.hydration.cloud` | L2 explorer |
| `explorer-l1.eez.lark.hydration.cloud` | L1 explorer |

DNS must already point to Lark. Hostnames live in `lark/network.yml`. One pinned
Nginx service joins the existing `gateway` overlay and EEZ's private overlays;
only this gateway receives Traefik labels. It uses the existing `websecure`
entrypoint and `myresolver` TLS resolver without changing shared Traefik or DNS.
RPC supports JSON-RPC POST over HTTPS, including Composer discovery/cross-chain
methods. Raw node debug RPC, Engine and signer transports stay internal.
Explorer browser API/WebSocket URLs follow the HTTPS page origin.

The command refuses hostname collisions, saves a private state backup and upgrades
operator state to schema 4. Older helpers must reject this extended lifecycle;
never restore a schema-3 backup while the gateway exists. `up` starts access last,
`down` stops it first, and `check` verifies trusted HTTPS, both chain IDs/Composer
fronts, RPC heads no more than 60 seconds old, explorer indexing and browser-origin settings. Initial TLS readiness is
retried for up to three minutes. No registry credentials are mounted on the gateway.

## Shared Ethereum test wallets

Lark uses the first three standard Anvil/Hardhat accounts for shared testing.
Import this **public development mnemonic** into a test-only wallet:

```text
test test test test test test test test test test test junk
```

Importing the phrase into MetaMask and adding two more accounts gives the three
wallets below. For scripts, use `m/44'/60'/0'/0/i`, replacing `i` with 0, 1 or 2:

| Index | Address |
| --- | --- |
| 0 | `0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266` |
| 1 | `0x70997970c51812dc3a010c7d01b50e0d17dc79c8` |
| 2 | `0x3c44cdddb6a900fa2b585dd299e03d12fa4293bc` |

The public fixture is [ethereum-wallets.json](common/fixtures/ethereum-wallets.json).
Fund each account once with **10,000 test ETH on both Lark chains**:

```sh
python3 scripts/lark-swarmpit.py fund-test-wallets \
  --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

The command verifies derivation and network/operational identities, signs offline,
records each transaction before submission and confirms canonical receipts. Reruns
resume the same six transactions; they do not top up spent balances. Funding uses
the private L1 treasury and L2 poster; operational keys are never shared. These
known-key accounts are for disposable development funds, not the Gnosis deployment.
No genesis change, reset or service restart is needed.

## Lark operation

Use the same target and state directory for every command:

```sh
python3 scripts/lark-swarmpit.py status --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py down --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py up --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py check --url "$LARK_SWARMPIT_URL"
```

Stop/start retain configuration, keys and volumes. The controller checks saved
Swarmpit definitions and live configuration fingerprints before replica changes;
reconcile intentional UI changes first. L1/PBS-only state remains schema 2. Rollup bootstrap upgrades to schema 3, so older
helpers reject it rather than stopping only ten services. Upgrade the operator
helper before bootstrapping; keep schema 3 while L2/explorers exist. Never restore
the pre-rollup schema-2 or pre-PBS schema-1 backup over an installed extended stack.
An unfinished rollup bootstrap must be reconciled before `up`/`down`. L1-only start/stop
refuse once PBS exists. There is no automatic destructive Lark reset.

To restart builder execution alone, or explicitly exercise a new start cycle:

```sh
python3 scripts/lark-swarmpit.py restart-builder --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py check --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py probe-pbs --url "$LARK_SWARMPIT_URL" --cast /tmp/eez-lark-tools/cast
```

`restart-builder` waits for the old execution writer; other services remain running.
`probe-pbs` signs one 0.01 test-ETH transfer per full start cycle. Repeats retain the
same bytes/proof; a no-op `up` creates no new cycle. `check` is read-only and uses
retained delivery evidence. `diagnose` reports public heads/peers; retain output
outside Git because it contains private-network addresses. `retry-canary` permits
one recovery only after a confirmed pre-submission readiness timeout, retaining
signed bytes and the original failure. Uncertain/submitted failures need diagnosis.

For stale L1 RPC/history or settlement progress, inspect the private beacon mesh
and apply the guarded discovery repair:

```sh
python3 scripts/lark-swarmpit.py diagnose --url "$LARK_SWARMPIT_URL"
python3 scripts/lark-swarmpit.py repair-l1-sync --url "$LARK_SWARMPIT_URL"
```

The repair backs up operator state, binds the existing canonical peer identity,
and advertises each Docker task's own address plus UDP discovery port 9000, avoiding
service-VIP discovery and self-service DNS resolution during startup. Canonical and
builder beacons also dial the other two bound identities through private service DNS
on startup. The dedicated beacon uses the canonical signed ENR and saved DNS peer.
Fresh Lark bootstrap configures and qualifies this layout automatically. Both
networks share the consensus launchers and default task-address/UDP settings.
`EEZ_BEACON_BOOTSTRAP_ENR` takes precedence over a saved `/pbs/beacon-enr.txt`;
without either, the saved direct peer supports older installations. An explicitly
empty/invalid override or saved ENR is rejected. Lark supplies the qualified PBS ENR
as an override; fresh localnet PBS preparation saves it on the PBS volume.

Configuration transitions are stop-first and recorded before submission. A lost
reply is reconciled against the exact saved intent, never blindly resubmitted.
The command preserves data, keys, genesis, images and contracts; it checks beacon
connectivity, L1 replica catch-up, L2 readiness and public endpoint freshness.
Keep its state backup private, and do not restore the older configuration record
over the updated services. Container “running” status alone does not establish sync.

Remaining Lark work: staging fee policy; full cross-chain/blob
exercises and independent follower replay; complete-stack restart and paired
backup/restore validation. ECDSA is the initial backend; ZisK/governance are separate work.

## Credentials and recovery

Local blockchain signing keys/mnemonic are public fixtures; Lark generates a fresh
mnemonic, builder wallet and BLS keys. Both generate random database passwords and
Engine JWTs. Local also generates random explorer database/session secrets.
Lark uses Python's cryptographic randomness, pinned mnemonic tooling and Foundry
wallet generation. Its private files are plaintext with directory `700`/files
`600`, outside Git; back them up securely alongside operation state.

Required credentials become Swarm secrets; services mount only their needed files
under `/run/secrets/`. Database launchers read passwords inside tasks. Relay uses a
restricted non-superuser database login, not the PostgreSQL administrator. Builder
signing configuration mounts only on builder execution. Validator keystores and
password files live on its persistent volume. Lark treasury transactions are signed
locally; remote jobs receive signed bytes. The API token stays with the operator. Rollup role mnemonics and wallet JSON files
remain owner-private on the operator machine; back up both alongside state. The
finite contract-deployment job temporarily receives the deployment/posting/signing
keys required by existing deployment tooling; runtime node/signer secrets stay separate.
Public metadata/configs must contain no private keys or passwords.

Down/up reuse credentials. Local reset replaces them; Lark has no automatic key
rotation. Replacing a secret does not change a password in an existing database.
Preserve genesis, validator slashing state, JWTs, PBS keys/bindings, deployment
bindings and paired databases together. Do not restore over live shared services.
The host's shared PostgreSQL backup job does not cover these stack-owned databases.
For relay logical backups, stop relay writers, use PostgreSQL 17 `pg_dump -Fc
--no-owner --no-acl` in an owned task, and store output privately. Test restoration
with `pg_restore --no-owner --no-acl --exit-on-error --single-transaction` in isolation
before reconnecting writers. Complete paired backup/restore remains unqualified.

Runtime budgets include scheduling reservations and CPU/memory ceilings. Composer
currently has a 16 GiB ceiling pending investigation. Logs rotate at 20 MB × 3 files
per task; old task containers and build caches need separate inspection. Never
prune chain/witness data for routine disk reclamation. Inspect tasks/logs in Swarmpit
or `sudo docker service ps SERVICE` / `sudo docker service logs --tail 100 SERVICE`.

## Source layout and compatibility

| Path | Purpose |
| --- | --- |
| `common/stacks/` | Shared templates and optional overlays |
| `common/checks/` | Shared probes, canonical-delivery checks and helper libraries |
| `common/pbs/`, `common/rollup/`, `common/explorers/` | Shared policy/startup code |
| `localnet/network.yml`, `lark/network.yml` | Public identities, placement, enabled components and check context |
| `localnet/`, `lark/` Python files | Docker/Swarmpit transports and target-specific orchestration |
| `localnet/scripts/`, `lark/scripts/` | Fixture versus private-network preparation/deployment/funding |
| `localnet/fixtures/`, `localnet/access/` | Public fixture inputs and fixed local host-port firewall policy |
| `localnet/tests/`, `lark/tests/` | Target-specific controller and process regressions |
| `common/tests/` | Shared renderer and lifecycle-engine regressions |

Templates deliberately cannot be deployed directly. The loader preserves typed
values/empty lists/zero replicas, selects enabled roles and resolves config paths.
Render complete definitions first; the normal local/API commands do this for you:

```sh
python3 scripts/render-swarm.py localnet relay > /tmp/eez-relay.json
sudo docker stack config -c /tmp/eez-relay.json
python3 -m unittest discover -s deploy/swarm/common/tests -v
python3 -m unittest discover -s deploy/swarm/localnet/tests -v
python3 -m unittest discover -s deploy/swarm/lark/tests -v
```

Tests live beside the code they exercise. Shared tests use synthetic profiles and
transport adapters; target tests cover concrete configuration, signing and operations.

The common lifecycle engine owns dependency order and task completion; adapters
own exact resource IDs/names, configuration fences, signing and recovery state.
Local reset/lifecycle/builder/probe operations reuse the existing reset lock; other
manual setup commands require coordination. Credentials never belong in profiles.

Both builders use the same pinned upstream image/arguments and shared TOML policy.
Local `builder-start` explicitly upgrades older wrapper-based builder services,
using a read-only genesis/peer binding job and stop-first updates. It preserves
keys/datadirs. Daily `up`/`down` retain installed definitions. Keep old images/configs
and a complete matching checkout for rollback; do not mix helper/payload versions.
Check local fixture policy with:

```sh
python3 deploy/swarm/common/pbs/builder_config.py \
  deploy/swarm/localnet/fixtures/builder-profile.json \
  --check deploy/swarm/localnet/fixtures/builder.template.toml
```

Source relocation alone changes no live services, resource names or state schema.
New local PBS jobs use the retained proof described above. Launcher config versions
are `relay_start_v4`, `postgres_init_v2`, `start_v3`; relay requires
`EEZ_RELAY_DATABASE`, and local rollup startup applies public fixture inputs after
deployment bindings. Existing PostgreSQL volumes skip initialization. Identity or
genesis changes require a fresh network; no data migration is provided.

Localnet uses `scripts/localnet.sh`, `deploy/swarm/localnet/`, `EEZ_LOCALNET_*`
inputs and the `eez-localnet` Docker namespace. The previous names are not accepted
aliases. Renaming an existing deployment requires a fresh reset or explicit state
migration; source changes alone cannot rename Swarm resources. Image tags may be
reused by ID without rebuilding; historical evidence and archived networks are
not active localnet resources.

New beacon defaults apply during explicit deployment; `up`/`down` continue using
installed definitions. Localnet uses `bootstrap_v4`, `pbs_peers_v2` and `beacon_start_v2` config
names for the changed scripts. Existing completed bootstrap jobs, saved Lark job
specifications, peer-repair intents and private state are retained. Fresh Lark
setup records a `peering` checkpoint after its settlement canary; resuming it
reconciles configuration intents without repeating signed transactions. A source update
alone does not migrate running services; do not rerun completed preparation or
contract jobs to apply configuration changes. Keep the previous checkout for an
unfinished old setup, and plan beacon configuration updates separately. No chain,
wallet, protocol or runtime-image migration is introduced by this consolidation.
