# Shared network checks

[Swarm localnet](../../deploy/swarm/README.md#cross-chain-validation) and
[Kurtosis CI](../kurtosis/README.md) run the same cross-chain waves, state
chaining and pinned Core scenarios. Use the owning launcher to select the
network and supply its deployment bindings.

[scripts/network.sh](scripts/network.sh) uses explicit RPC endpoints and local
deployment files when `EEZ_USE_LOCAL_DEPLOYMENTS=1`. Otherwise the
[Kurtosis adapter](../kurtosis/scripts/lib.sh) discovers the enclave services.
The [genesis generator](../../scripts/update-eezl2-genesis.sh) owns
`l2-genesis-profile.json`.
