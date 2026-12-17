# Documentation

| Task | Guide |
| --- | --- |
| Choose devnet, localnet or Lark | [Environment comparison](../README.md#choose-an-environment) |
| Connect a wallet to Lark | [RPCs, chain IDs and explorers](../README.md#connect-to-lark) |
| Follow a transaction from execution to L1 settlement | [L2 architecture](hydration/l2-architecture.md) |
| Understand Hydration rules and governance | [Feature inventory](hydration.md) |
| Find contract entry points and tests | [Integration contracts](../contracts/README.md) |
| Check prover compatibility | [RPC contract](../crates/eez-control-rpc/SPEC.md), [signer specification](../crates/eez-proof-signer/SPEC.md) |
| Operate a network | [Runbooks](runbooks/README.md), [settlement policy](configurable-settlement-policy.md), [monitoring](../monitoring/README.md) |
| Prepare a release | [Production readiness checklist](production-readiness.md) |

## Design and evidence

Check the status of each [proposal](proposals/) before relying on it. The
[audit records](audits/) include evidence used by current specifications,
runbooks and tests. Each report applies to the revision it names.

The [complete historical audit collection](https://github.com/galacticcouncil/hydrationX/tree/f1e78a00666fb0ac3200a66bbb96972b41f8b7e6/docs/audits)
and [blob efficiency research](https://github.com/galacticcouncil/hydrationX/tree/f1e78a00666fb0ac3200a66bbb96972b41f8b7e6/docs/research/2026-09-16-blob-efficiency)
remain available at the same revision. To read an older file locally without
switching branches, use `git show f1e78a00666fb0ac3200a66bbb96972b41f8b7e6:docs/audits/<directory>/<file>`.
