//! Error of validated contract constructors (ARCHITECTURE.md §2). No IO.
use crate::canonical::CanonicalError;
use crate::num::NumError;
use crate::symbol::SymbolNotAllowed;
use crate::time::TimeError;

/// Why a contract object was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ContractError {
    /// A stated invariant of `object` does not hold (`rule` quotes it).
    #[error("{object}: {rule}")]
    Invariant {
        object: &'static str,
        rule: &'static str,
    },
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Symbol(#[from] SymbolNotAllowed),
    #[error(transparent)]
    Canonical(#[from] CanonicalError),
    /// `serde_json` could not turn the value into JSON (e.g. a non-finite statistic).
    #[error("serialization failed: {detail}")]
    Serialize { detail: String },
    /// Text that is not the expected identifier form.
    #[error("`{text}` is not {expected}")]
    Malformed {
        text: String,
        expected: &'static str,
    },
}

/// `Ok(())` when `holds`, otherwise the `object`/`rule` invariant error.
pub(crate) fn ensure(
    holds: bool,
    object: &'static str,
    rule: &'static str,
) -> Result<(), ContractError> {
    if holds {
        Ok(())
    } else {
        Err(ContractError::Invariant { object, rule })
    }
}
