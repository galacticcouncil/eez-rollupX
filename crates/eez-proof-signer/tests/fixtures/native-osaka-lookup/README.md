# Native offline caught-revert fixture

Captured from
`cross_chain::inbound_reverting_destination_preserves_caught_result_without_destination_writes`
with `EEZ_TEST_PROOF_SIGNER_NO_NETWORK=1`. This is the first successful request,
starting at L2 block 1 and including one caught, failed destination observation. The full
native process test also checked subsequent observations and follower replay.

Captured on 2026-12-18 against Core v0.1.0 at validation version 11.
The recorded inputs and signature come from the same native process run.
The offline signer replays the witnesses and recomputes the public input.
Use the [conformance procedure](../../../../eez-control-rpc/conformance/README.md)
to rebuild the dependent transcripts after a new capture.
