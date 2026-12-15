//! Inspect rendered genesis, optionally preparing the local governance reader policy.
use alloy_primitives::Address;
use eyre::{Result, ensure};
use hydration_governance::execution_schedule::{Release, validate_reader_policy};
use serde::Deserialize;
use std::{env, fs::File, path::PathBuf};

#[derive(Deserialize)]
struct DeploymentPolicy {
    l1_chain_id: u64,
    eez_registry: Address,
    rollup_id: u64,
    genesis_release: Release,
    supported_releases: Option<Vec<Release>>,
    max_entries: Option<usize>,
}

impl DeploymentPolicy {
    fn into_checked_values(self) -> Result<serde_json::Value> {
        let genesis = self.genesis_release;
        let releases = self
            .supported_releases
            .unwrap_or_else(|| vec![genesis.clone()]);
        let max_entries = self.max_entries.unwrap_or(100);
        ensure!(
            genesis.runtimeVersion == 0 && releases.contains(&genesis),
            "genesis release must be version 0 and locally allowlisted"
        );
        ensure!(
            self.l1_chain_id != 0 && !self.eez_registry.is_zero() && self.rollup_id != 0,
            "missing L1 chain, registry or rollup pin"
        );
        validate_reader_policy(max_entries, &releases)?;
        Ok(serde_json::json!({
            "l1_chain_id": self.l1_chain_id,
            "eez_registry": self.eez_registry,
            "rollup_id": self.rollup_id,
            "max_entries": max_entries,
            "supported_releases": releases
        }))
    }
}

fn main() -> Result<()> {
    let mut args = env::args_os().skip(1);
    let path = PathBuf::from(args.next().ok_or_else(|| {
        eyre::eyre!("usage: genesis_identity <genesis.json> [governance-config.json]")
    })?);
    let config = args.next();
    ensure!(args.next().is_none(), "unexpected argument");
    let genesis = eez_l1::chain_config::load_l2_genesis(&path)?;
    let block_seconds = genesis.derivation().block_interval_seconds;
    let spec = eez_evm::profile::chain_spec(genesis.into_genesis())?;
    let mut identity = serde_json::json!({
        "chain_id": spec.genesis().config.chain_id.to_string(),
        "genesis_hash": spec.genesis_hash(),
        "genesis_timestamp": spec.genesis_header().timestamp,
        "state_root": spec.genesis_header().state_root,
        "l2_block_seconds": block_seconds
    });
    if let Some(config) = config {
        let policy: DeploymentPolicy = serde_json::from_reader(File::open(config)?)?;
        identity["reader_policy"] = policy.into_checked_values()?;
    }
    println!("{identity}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use hydration_governance::execution_schedule::{ExecutionScheduleReader, SchedulePins};
    use serde_json::{Value, json};

    fn config() -> Value {
        let hash = format!("{:#066x}", 1);
        json!({
            "l1_chain_id": 1, "rollup_id": 1,
            "eez_registry": "0x0000000000000000000000000000000000000001",
            "genesis_release": {
                "runtimeVersion": 0, "releaseHash": hash, "nodeArtifactHash": hash,
                "guestArtifactHash": hash, "programVKey": hash
            }
        })
    }

    fn policy(config: Value) -> Result<Value> {
        serde_json::from_value::<DeploymentPolicy>(config)?.into_checked_values()
    }

    #[test]
    fn preflight_policy_loads_in_reader() {
        let mut pins = policy(config()).unwrap();
        assert_eq!(pins["max_entries"], 100);
        assert_eq!(
            pins["supported_releases"],
            json!([config()["genesis_release"]])
        );
        let address = pins["eez_registry"].clone();
        let hash = pins["supported_releases"][0]["releaseHash"].clone();
        let deployment = json!({
            "schedule": address, "controller": address, "schedule_code_hash": hash,
            "controller_code_hash": hash, "l2_chain_id": "42", "l2_genesis_hash": hash,
            "l2_genesis_timestamp": 1000, "l2_block_seconds": 1
        });
        pins.as_object_mut()
            .unwrap()
            .extend(deployment.as_object().unwrap().clone());
        let pins: SchedulePins = serde_json::from_value(pins).unwrap();
        ExecutionScheduleReader::new(pins).unwrap();
    }

    #[test]
    fn genesis_must_be_version_zero_and_locally_allowlisted() {
        let mut value = config();
        value["supported_releases"] = json!([]);
        assert!(policy(value).is_err());
        let mut value = config();
        value["genesis_release"]["runtimeVersion"] = json!(1);
        assert!(policy(value).is_err());
    }

    #[test]
    fn rejects_invalid_bounds_and_additional_releases() {
        for bound in [json!(1.5), json!(0), json!(100_001)] {
            let mut value = config();
            value["max_entries"] = bound;
            assert!(policy(value).is_err());
        }
        let mut value = config();
        let genesis = value["genesis_release"].clone();
        let mut next = genesis.clone();
        next["runtimeVersion"] = json!(1);
        next["guestArtifactHash"] = json!(format!("{:#066x}", 0));
        value["supported_releases"] = json!([genesis, next]);
        assert!(policy(value).is_err());
    }
}
