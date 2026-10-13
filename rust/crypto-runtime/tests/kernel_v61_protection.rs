//! Engine v61 ⚠-4 on the synthetic kernel fixture: `CampaignState::unprotected_since` follows
//! the protection status (the R4 "보호 미확인 ≥ 5분" clock), not the campaign open.
mod kernel_fixture;

use crypto_domain::num::Ts;
use crypto_domain::shadow::ProtectionStatus;
use kernel_fixture::*;

/// (d) ⚠-4: `unprotected_since` is the instant protection left PROTECTED, not the campaign open;
/// the first instant is kept while unprotected and PROTECTED clears it.
#[test]
fn unprotected_since_is_the_instant_protection_left_protected() -> Fallible<()> {
    let config = synthetic_config()?;
    let spec = LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: None,
        first_minute: SYNTH_START,
    };
    let mut state = long_campaign_state(&config, &spec)?;
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let opened = c.opened_at.ok_or("opened")?;
    assert_eq!(c.unprotected_since, None);
    let degraded = Ts(opened.0 + 90 * MINUTE);
    c.record_protection_status(ProtectionStatus::Degraded, degraded);
    assert_eq!(c.unprotected_since, Some(degraded), "not the campaign open");
    c.record_protection_status(ProtectionStatus::Degraded, Ts(degraded.0 + MINUTE));
    assert_eq!(c.unprotected_since, Some(degraded), "the first instant is kept");
    c.record_protection_status(ProtectionStatus::Protected, Ts(degraded.0 + 2 * MINUTE));
    assert_eq!(c.unprotected_since, None);
    let again = Ts(degraded.0 + 3 * MINUTE);
    c.record_protection_status(ProtectionStatus::Pending, again);
    assert_eq!(c.unprotected_since, Some(again));
    Ok(())
}
