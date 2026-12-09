#!/usr/bin/env bash
# One-shot Lark deployment; credentials are mounted only on this finite job.
set -euo pipefail
umask 077
source /rpc.sh
check_l1
jq -e --slurpfile prepared /public/prepared.json '.receipt == $prepared[0]' /rollup.json >/dev/null
[[ "$(sha256sum /genesis.base.json | cut -d ' ' -f 1)" == "$(jq -er .genesis_base_sha256 /rollup.json)" ]]
jq -e --slurpfile input /rollup.json '
  .config.chainId == 696969 and .config.hydration.rulesVersion == 1 and
  .config.hydration.oracleUpdater == $input[0].accounts.oracle_updater and
  .config.hydration.peplKeeper == $input[0].accounts.pepl_keeper and
  .alloc["0x0000000000000000000000000000000000000800"] == {nonce:"0x1",balance:"0x0"}' /genesis.base.json >/dev/null
# Parse an allowlist, rather than executing secret contents as shell code.
declare -A seen=()
while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^(EEZ_DEPLOY_KEY|EEZ_L1_POSTER_KEY|EEZ_PROOF_SIGNER_KEY)=0x[0-9a-fA-F]{64}$ ]] || {
        echo 'Invalid deployment credential file.' >&2; exit 1;
    }
    key=${line%%=*}
    [[ -z "${seen[$key]:-}" ]] || { echo 'Duplicate deployment credential.' >&2; exit 1; }
    seen[$key]=1
    export "$line"
done < /run/secrets/deployer-env
[[ ${#seen[@]} == 3 ]]
for pair in 'EEZ_DEPLOY_KEY deployer' 'EEZ_L1_POSTER_KEY poster' 'EEZ_PROOF_SIGNER_KEY attester'; do
    read -r key account <<< "$pair"
    actual="$(cast wallet address --private-key "${!key}")"
    [[ "${actual,,}" == "$(jq -er --arg account "$account" '.accounts[$account]' /rollup.json)" ]]
done
[[ -z "$(find /out -mindepth 1 -maxdepth 1 -print -quit)" ]] || {
    echo 'Deployment state exists; inspect receipts before recovery. Refusing a second broadcast.' >&2; exit 1;
}
mkdir /out/deployment-started
install -m 0644 /public/metadata/genesis.json /out/l1-genesis.json
export EEZ_L1_RPC_URL=http://execution:8545 EEZ_L1_CHAIN_CONFIG=/out/l1-genesis.json
export EEZ_L1_REFERENCE=finalized EEZ_L1_BLOCK_TIME_MS=12000 EEZ_L2_BLOCK_TIME_MS=2000
export EEZ_GENESIS_BASE=/genesis.base.json EEZ_GENESIS_OUT=/out/l2-genesis.json
export EEZ_DEPLOYMENTS_FILE=/out/deployments.env
export EEZ_L2_TREASURY_OWNER="$(jq -er .accounts.treasury_owner /rollup.json)"
export EEZ_L2_TREASURY_RECIPIENT="$(jq -er .accounts.treasury_recipient /rollup.json)"
bash /repo/scripts/deploy.sh
jq -e --slurpfile input /rollup.json '.config.chainId == 696969 and
  .config.hydration == {rulesVersion:1,oracleUpdater:$input[0].accounts.oracle_updater,
    peplKeeper:$input[0].accounts.pepl_keeper} and
  .alloc["0x0000000000000000000000000000000000000800"].nonce == "0x1"' /out/l2-genesis.json >/dev/null
sha256sum /out/l1-genesis.json /out/l2-genesis.json /out/l2-genesis.profile.json /out/deployments.env > /out/deployment.sha256
chmod 0644 /out/l1-genesis.json /out/l2-genesis.json /out/l2-genesis.profile.json /out/deployments.env /out/deployment.sha256
touch /out/deployment-complete
chmod 0644 /out/deployment-complete
echo 'LARK_ROLLUP_DEPLOYED l1=686868 l2=696969'
