//! The assumed proof result is supported only for this fork's pinned code.
//! Fingerprints exclude Solidity metadata and zero constructor immutables.
//! Native execution always uses the original deployed bytes, including metadata.
//! Sources: the pinned core protocol and integration proof system, built
//! with contracts/foundry.toml (0.8.34, via IR, runs=1). Only the supported
//! Core manager can authorize an assumed proof; unknown code cannot.
use super::{
    Address, B256, EstimateError, GasEstimator, Snapshot, StateProvider, unavailable, unsupported,
};
use alloy_primitives::{b256, keccak256};

const IMPLEMENTATION_SLOT: B256 =
    b256!("360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc");

struct Code {
    length: usize,
    immutables: &'static [usize],
    metadata_hashes: &'static [usize],
    hash: B256,
}
const PROXY: Code = Code {
    length: 699,
    immutables: &[7],
    metadata_hashes: &[],
    hash: b256!("2711c709cbaba3ef6ca5c08eb27c4f009b3479c1489e1098e3928ec7b924c6a4"),
};
const REGISTRY: Code = Code {
    length: 22703,
    immutables: &[3233, 3371, 4962, 11453, 20117],
    metadata_hashes: &[],
    hash: b256!("876aba727c5b794b8b050f335c32bf554ff16261c83f8a8f66c9c956c6053c38"),
};
const ROLLUP: Code = Code {
    length: 3300,
    immutables: &[1015, 1751, 2197],
    metadata_hashes: &[],
    hash: b256!("d1c9c955a6eb489d26212697d9673fa6b157d946a0610cc25b1d90c503ef579b"),
};
// contracts/src/ECDSAProofSystem.sol, used by the Chiado and Kurtosis networks.
const VERIFIER: Code = Code {
    length: 392,
    immutables: &[176, 319],
    metadata_hashes: &[],
    hash: b256!("440eebc16fc5e247953d790c578d9f99155c85263cd7ada2d1cbd66d94291a42"),
};
// The protocol's src/proofSystems/ECDSAProofSystem.sol, deployed on Ethereum
// mainnet by the upstream procedure. Estimation never runs either verifier: it
// answers the registry's single `verify` call (see `l1::AssumedProof`).
const PROTOCOL_VERIFIER: Code = Code {
    length: 1056,
    immutables: &[],
    metadata_hashes: &[],
    hash: b256!("1d1d49bdc9b5871658c0c181abdded35d730b14fb9fdd4b802e32ce792eb02e4"),
};
// contracts/src/EEZPostBatcher.sol with Core v0.1.0, same compiler profile.
const POST_BATCHER: Code = Code {
    length: 4811,
    immutables: &[90, 159, 1031, 3126],
    metadata_hashes: &[],
    hash: b256!("7787a8954904e34b51ace93eccc3ab67860d139205b6286007805351e0868192"),
};

fn supports_ecdsa(code: &[u8]) -> bool {
    matches(code, &PROTOCOL_VERIFIER)
        || (matches(code, &VERIFIER) && {
            // Both copies of the immutable signer must agree, including the copy used
            // by verify(). The separate anchored signer() read checks its configured value.
            let first = VERIFIER.immutables[0];
            VERIFIER
                .immutables
                .iter()
                .all(|&offset| code[offset..offset + 32] == code[first..first + 32])
        })
}

fn matches(code: &[u8], expected: &Code) -> bool {
    let Some(suffix) = code.get(code.len().saturating_sub(2)..) else {
        return false;
    };
    let Ok(suffix): Result<[u8; 2], _> = suffix.try_into() else {
        return false;
    };
    let Some(length) = code
        .len()
        .checked_sub(usize::from(u16::from_be_bytes(suffix)) + 2)
    else {
        return false;
    };
    if length != expected.length {
        return false;
    }
    let mut normalized = code[..length].to_vec();
    for start in expected.immutables.iter().chain(expected.metadata_hashes) {
        normalized[*start..*start + 32].fill(0);
    }
    keccak256(normalized) == expected.hash
}

pub(in crate::composer) fn known_verifier(state: &dyn StateProvider, system: Address) -> bool {
    state
        .account_code(&system)
        .ok()
        .flatten()
        .is_some_and(|code| supports_ecdsa(&code.original_bytes()))
}

fn check(
    state: &dyn StateProvider,
    address: Address,
    expected: &Code,
) -> Result<(), EstimateError> {
    check_any(state, address, &[expected])
}

fn check_any(
    state: &dyn StateProvider,
    address: Address,
    accepted: &[&Code],
) -> Result<(), EstimateError> {
    let code = state
        .account_code(&address)
        .map_err(unavailable)?
        .ok_or_else(|| unsupported("deployment code missing"))?;
    let code = code.original_bytes();
    if !accepted.iter().any(|expected| matches(&code, expected)) {
        return Err(unsupported(format!(
            "unrecognized estimation deployment at {address}"
        )));
    }
    Ok(())
}

fn proxy(
    state: &dyn StateProvider,
    address: Address,
    accepted: &[&Code],
) -> Result<(), EstimateError> {
    check(state, address, &PROXY)?;
    let implementation = state
        .storage(address, IMPLEMENTATION_SLOT)
        .map_err(unavailable)?
        .unwrap_or_default();
    check_any(
        state,
        Address::from_word(B256::from(implementation.to_be_bytes::<32>())),
        accepted,
    )
}

pub(super) fn validate(
    e: &GasEstimator,
    s: &Snapshot,
    rollup: Address,
    verifiers: &[Address],
) -> Result<(), EstimateError> {
    let state =
        e.l1.chain_provider()
            .provider
            .state_by_block_hash(s.l1.anchor.hash())
            .map_err(unavailable)?;
    validate_at(
        state.as_ref(),
        e.l1.manager_address(),
        rollup,
        verifiers,
        e.post_batch_target,
    )
}

/// Recognize the supported contracts before a conditional proof result is used
/// in disposable wallet or fee estimation state.
pub(in crate::composer) fn validate_at(
    state: &dyn StateProvider,
    registry: Address,
    rollup: Address,
    verifiers: &[Address],
    post_batch_target: Address,
) -> Result<(), EstimateError> {
    proxy(state, registry, &[&REGISTRY])?;
    proxy(state, rollup, &[&ROLLUP])?;
    if post_batch_target != registry {
        check(state, post_batch_target, &POST_BATCHER)?;
        let code = state
            .account_code(&post_batch_target)
            .map_err(unavailable)?
            .ok_or_else(|| unsupported("posting wrapper code missing"))?;
        let bytes = code.original_bytes();
        let registry = registry.into_word();
        // The wrapper's constructor embeds its registry in each immutable
        // reference. Check the binding at the same parent as setup execution.
        if POST_BATCHER
            .immutables
            .iter()
            .any(|start| bytes.get(*start..*start + 32) != Some(registry.as_slice()))
        {
            return Err(unsupported("posting wrapper registry differs"));
        }
    }
    for &verifier in verifiers {
        check_any(state, verifier, &[&VERIFIER, &PROTOCOL_VERIFIER])?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fingerprint_recognizes_core_rollup_and_rejects_changed_execution() {
        let mut code =
            alloy_primitives::hex::decode(include_str!("testdata/rollup.hex").trim()).unwrap();
        assert!(matches(&code, &ROLLUP));
        for start in ROLLUP.immutables {
            code[*start..*start + 32].fill(0xa5);
        }
        assert!(matches(&code, &ROLLUP));
        for offset in [0, ROLLUP.immutables[0] - 1, ROLLUP.immutables[0] + 32] {
            let mut changed = code.clone();
            changed[offset] ^= 1;
            assert!(!matches(&changed, &ROLLUP));
        }
    }

    #[test]
    fn fingerprint_metadata_mask_does_not_hide_adjacent_code_changes() {
        let mut canonical = vec![0x5b; 40];
        canonical[4..36].fill(0);
        let expected = Code {
            length: 40,
            immutables: &[],
            metadata_hashes: &[4],
            hash: keccak256(&canonical),
        };
        canonical.extend([0, 0]); // Empty outer metadata trailer.
        assert!(matches(&canonical, &expected));
        canonical[4..36].fill(0xa5);
        assert!(matches(&canonical, &expected));
        for offset in [3, 36] {
            let mut changed = canonical.clone();
            changed[offset] ^= 1;
            assert!(!matches(&changed, &expected));
        }
    }

    /// The verifier deployed on Ethereum mainnet at 0x1Ac760d5…721E.
    #[test]
    fn fingerprint_recognizes_the_protocol_verifier_deployed_on_mainnet() {
        let code = alloy_primitives::hex::decode(
            include_str!("testdata/mainnet-protocol-ecdsa-proof-system.hex").trim(),
        )
        .unwrap();
        assert!(matches(&code, &PROTOCOL_VERIFIER));
        assert!(!matches(&code, &VERIFIER));
    }

    #[test]
    fn fingerprint_rejects_missing_malformed_and_unknown_code() {
        for bytes in [
            vec![],
            vec![0],
            vec![0xff, 0xff],
            vec![0; VERIFIER.length + 2],
        ] {
            assert!(!matches(&bytes, &VERIFIER));
        }
    }
}
