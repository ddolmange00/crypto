use super::*;
use crypto_runtime::kernel::boundary::AccountingBoundary;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};

/// Actual effect rows, their P1 fence and the live confirmed coordinates must agree. Only
/// compare a projection digest at its own barrier; a later quiet tick may advance book memory.
pub fn verify_accounting_boundary(
    kernel: &crypto_runtime::kernel::Kernel<'_>,
    path: &std::path::Path,
) -> Fallible<AccountingBoundary> {
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let expected = kernel
        .confirmation()
        .accounting
        .ok_or("confirmed boundary")?;
    let (seq, boundary, confirmed) = AccountingBoundary::read_latest(
        &reader,
        reader.meta().genesis,
        kernel.state().last_decision_at.ok_or("barrier")?,
    )?;
    assert!(seq > 0);
    assert_eq!(confirmed, expected);
    assert_eq!(
        boundary.registry_digest,
        kernel.state().package_registry.state_hash()?
    );
    if Some(boundary.decision_at) == kernel.state().last_decision_at {
        assert_eq!(
            boundary.decision_digest,
            crypto_domain::ids::canonical_digest(
                crypto_runtime::recovery::DECISION_SUMMARY_TAG,
                &kernel.state().build_summary(),
            )?
        );
    }
    Ok(boundary)
}
