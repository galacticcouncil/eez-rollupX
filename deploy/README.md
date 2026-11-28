# Deployment files

| Directory | Purpose |
| --- | --- |
| [networks/](networks/README.md) | Public local/Lark/Chiado intent manifests and release planning. |
| [swarm/](swarm/README.md) | Local devnet and Lark setup, operations, credentials and shared source layout. |
| [explorers/](explorers/README.md) | Existing standalone Chiado Compose explorer assets; browser bootstrap also used by Swarm. |

Use [scripts/local-devnet.sh](../scripts/local-devnet.sh) from the repository root
for daily local operations. Lark has a separate scripted L1/PBS lifecycle.
Lark deployment will use the Swarmpit API, separately from image build/testing.
The [Swarm layout guide](swarm/README.md) explains component boundaries.
