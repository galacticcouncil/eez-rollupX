# Explorer assets

Localnet and Lark use the [Swarm guide](../swarm/README.md#explorers). This directory
also contains standalone Chiado Compose assets; follow the
[operator runbook](../../docs/runbooks/explorers.md) for deployment.

## Images and compatibility

| Component | Build/profile |
| --- | --- |
| Blockscout backend | 9.0.2 with pooled Hackney HTTP; node tracing through the configured L2 RPC |
| Blockscout frontend | 2.3.5; API and WebSocket traffic follows its gateway |
| Blobscan | 1.40.3 at `424d5e512d57ff4ac42509ef93f3845ead392155`, with the [Chiado patch](blobscan-chiado.patch) |

Blobscan's Chiado profile uses chain 10200, 16 slots/epoch, maximum two blobs,
target one blob, 1-gwei minimum blob fee and update fraction 1,112,826. It displays
xDAI with exact native amounts and no ETH/USD fallback. Do not reuse this profile
on another chain; review it when Chiado fork rules change.

Coverage starts at `BLOBSCAN_START_BLOCK`, derived against matching execution and
beacon endpoints. Blob data and queues persist in PostgreSQL/Redis. The indexer
resumes its cursor and handles live reorgs. `STATS_SYNCER_LOWEST_SLOT` bounds
statistics to retained history; complete backfill verification enables totals
without marking earlier history as indexed. Totals update each minute; a day's
chart completes after that day ends.

After Fulu, Lighthouse's legacy sidecar API can return empty proof placeholders.
The UI marks them unavailable: **an empty proof is not cryptographic evidence**.
Retained nonempty pre-Fulu proofs remain visible. Blobscan provides raw data and
generic decoders; use EEZ's authenticated verification tools for protocol decoding.
Downloads preserve the original 131,072 blob bytes.

## Operations

From the repository root, against the intended deployment:

```sh
docker compose --env-file .env.explorers ps
docker compose --env-file .env.explorers logs --tail 100
docker compose --env-file .env.explorers stop
docker compose --env-file .env.explorers up -d
```

Stopping explorers leaves the rollup running. `down` preserves data;
`down -v` discards indexes and retained blobs.

If charts were cached before aggregation completed, clear only those disposable
chart entries after backfill:

```sh
docker compose --env-file .env.explorers exec -T redis sh -ec '
  redis-cli --scan --pattern "trpc:query:getTimeseries:*" |
    while IFS= read -r key; do redis-cli UNLINK "$key"; done
'
```

## Build and verification

[build-blobscan.sh](build-blobscan.sh) uses isolated build databases/networks and
runs [Chiado profile](check-chiado-profile.ts) and
[blob proxy](check-blob-proxy.ts) checks. It does not use runtime credentials or
databases. Optional single-domain builds use
[Blockscout frontend paths](build-blockscout-frontend-paths.sh) and
`build-blobscan.sh --paths`; see the
[path-layout runbook](../../docs/runbooks/explorers.md#single-domain-gateway-paths).

Verify all canonical L1 blob records through a finalized snapshot and sample L2
explorer records up to the safe head:

```sh
python3 deploy/explorers/verify.py --env-file .env.explorers \
  --output artifacts/explorer-verification.json --complete-backfill
```

This compares records, fees, commitments and bytes against native clients; it
does not independently recompute KZG or replay L2 execution. Blobscan is required.
Use `--l2-rpc URL` to override the env file's L2 endpoint.

[verify-browser.cjs](verify-browser.cjs) checks browser RPC/WebSocket access, fee
units, charts, proof availability and blob downloads. It requires Playwright
1.63.0 with Chromium. Its recorded examples belong to the original Chiado
deployment; adapt chain IDs, block numbers and transaction hashes for another chain.
