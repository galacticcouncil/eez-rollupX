//! Height-based runtime selection. A binary supporting a version does not activate it.

/// Runtime identifiers, independent of release tags and governance epochs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum ExecutionVersion {
    /// All pre-launch rules, used at genesis.
    V0 = 0,
    /// First upgrade rehearsal, adding a read-only marker.
    V1 = 1,
}

/// The binary cannot execute this runtime; callers must not fall back to genesis.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UnsupportedExecutionVersion(pub u32);

impl TryFrom<u32> for ExecutionVersion {
    type Error = UnsupportedExecutionVersion;

    fn try_from(value: u32) -> Result<Self, Self::Error> {
        match value {
            0 => Ok(Self::V0),
            1 => Ok(Self::V1),
            other => Err(UnsupportedExecutionVersion(other)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_unknown_versions() {
        assert_eq!(ExecutionVersion::try_from(0), Ok(ExecutionVersion::V0));
        assert_eq!(ExecutionVersion::try_from(1), Ok(ExecutionVersion::V1));
        assert_eq!(
            ExecutionVersion::try_from(2),
            Err(UnsupportedExecutionVersion(2))
        );
    }
}
