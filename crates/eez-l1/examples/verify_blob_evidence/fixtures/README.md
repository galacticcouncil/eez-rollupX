# Prefix history replay fixtures

These two witnesses come from the same Core v0.1.0 process run as
[`native-offline-bidirectional`](../../../../eez-proof-signer/tests/fixtures/native-offline-bidirectional/README.md).
The capture records the chains, receipts, deployment, verification key and
accepted roots together. Replay both witnesses independently with
`cargo +1.96.0 test --locked -p eez-l1 --features chain-spec --example verify_blob_evidence`.
