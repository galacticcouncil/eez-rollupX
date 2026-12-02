# Network planning

| Environment | L1 ID | L2 ID |
| --- | --- | --- |
| Localnet | 414141 | 424242 |
| Lark | 686868 | 696969 |
| Chiado | 10200 | Selected per deployment |

Qualify on [localnet](../swarm/README.md#run-check-and-stop), then
[Lark](../swarm/README.md#lark-bootstrap), then public Chiado. Lark settles to its
own private Ethereum PoS chain and deploys through Swarmpit.

From the repository root:

```sh
python3 scripts/network-plan.py deploy/networks/lark.example.json /path/to/runtime/manifest.json
```

The planner validates intent, source revision, Core pin, Cargo.lock, platform and
runtime image references. It emits JSON without deploying or changing a chain.
Use the [localnet](localnet.example.json), [Lark](lark.example.json) or
[Chiado](chiado.example.json) example; keep credentials and operational state outside
these files. See [the planner](../../scripts/network-plan.py) for the strict schema.

Lark/Chiado require published image digests. Preserve the original schema-2
manifest and use the [artifact verifier](../../scripts/ci/prepare-runtime-artifacts.sh)
for CI releases. Promote tested digests with separate genesis, keys and deployment
bundles. A manifest records identity; it does not establish test success or provide
migration/rollback. Manual staging publication is described in the
[Swarm guide](../swarm/README.md#activate-the-lark-rollup).
