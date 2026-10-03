//! Campaign common policy bounds a package may only tighten (STRATEGY §5 PB-CORE: "레시피는
//! 공통정책을 조이기만 할 수 있고 느슨하게 만들 수 없다"). Every value is `# unverified initial`
//! (§12 PARAM-00); the canon row is quoted on each field. The Campaign crate owns the policy
//! itself; these are the ceilings the recipe compiler checks a package against.
use super::decimal::DecimalText;

/// `DecimalText` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i128) -> DecimalText {
    DecimalText {
        e8: units * 1_000_000,
    }
}

/// Ceilings of the common policy.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
pub struct CampaignCommonBounds {
    /// `mgmt.max_adds` = 2 (§12 row "mgmt.add_risk_r / mgmt.max_adds"; MGMT-03 적격 `n < 2`).
    /// `# unverified initial`
    pub max_pyramid_adds: u32,
    /// CONVICTION build zone `[hi, hi + 0.5·A_s]` (SC-CORE 진입 단계 × 카드 CONVICTION row).
    /// `# unverified initial`
    pub conviction_zone_width_a: DecimalText,
    /// PYRAMID ① band `T.hi + 0.10·A_pin` (MGMT-03 가격 ①, EXEC-00 table row "PYRAMID ①").
    /// `# unverified initial`
    pub pyramid_retest_width_a: DecimalText,
    /// PYRAMID ② cap `LH + 0.15·A_pin` (MGMT-03 가격 ② "상한 +0.15·A_pin"). `# unverified initial`
    pub pyramid_pullback_width_a: DecimalText,
}

impl CampaignCommonBounds {
    /// The canon's initial values (see field docs).
    pub const INITIAL: CampaignCommonBounds = CampaignCommonBounds {
        max_pyramid_adds: 2,
        conviction_zone_width_a: hundredths(50),
        pyramid_retest_width_a: hundredths(10),
        pyramid_pullback_width_a: hundredths(15),
    };
}
