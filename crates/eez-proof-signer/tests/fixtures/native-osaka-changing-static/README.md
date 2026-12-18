# Native offline changing-static fixture

Complete cold v2 request captured from
`cross_chain::outbound_changing_static_reads_and_write_settle_and_replay` with
`EEZ_TEST_PROOF_SIGNER_NO_NETWORK=1`, using the fresh offline-history genesis.
The process test settled an outbound write interleaved with position-bound static
reads, and a fresh follower independently replayed the accepted result.

Captured on 2026-12-18 against Core v0.1.0 at validation version 11.
The recorded inputs and signature come from the same native process run.
The offline signer replays the witnesses and recomputes the public input.
Use the [conformance procedure](../../../../eez-control-rpc/conformance/README.md)
to rebuild the dependent transcripts after a new capture.
