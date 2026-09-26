//! Scenario-book policy values (STRATEGY §12 PARAM-00 `card.*` · `exec.peg_cap` · `exec.slip` ·
//! `fees` · `risk.alignment_mult` · `risk.rank_mult` · `mgmt.emergency_m` ·
//! `mgmt.runner_fraction` · `cost.*`). Every value is `# unverified initial`; the source is the
//! §12 "근거" column quoted on the field. The runtime loads them into this struct (config_hash);
//! kernel code never hard-codes a threshold outside it. ε comes from the map's
//! `crypto_map::policy::LsmPolicy::eps_k` (one source for the LSM and the card).
use crypto_domain::num::{Dur, Rate};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};

use crate::risk_geometry::{FeeSchedule, GateThresholds, SlipPolicy};

/// `Rate` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// One value per alignment tag.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AlignmentTable<T> {
    pub with: T,
    pub neutral: T,
    pub against: T,
}

impl<T: Copy> AlignmentTable<T> {
    pub fn read(&self, alignment: Alignment) -> T {
        match alignment {
            Alignment::With => self.with,
            Alignment::Neutral => self.neutral,
            Alignment::Against => self.against,
        }
    }
}

/// One value per scenario timeframe (1H, 4H).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StfTable<T> {
    pub h1: T,
    pub h4: T,
}

impl<T: Copy> StfTable<T> {
    /// `None` for a timeframe that is not a scenario timeframe.
    pub fn read(&self, stf: Tf) -> Option<T> {
        match stf {
            Tf::H1 => Some(self.h1),
            Tf::H4 => Some(self.h4),
            _ => None,
        }
    }
}

/// Why a policy was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("scenario policy: {rule}")]
pub struct PolicyError {
    pub rule: &'static str,
}

/// The book's policy (module doc).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ScenarioPolicy {
    /// `card.room_min_r` WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2 R_E (D-24).
    pub room_min_r: AlignmentTable<Rate>,
    /// `card.cost_multiple` 3 × round-trip cost (구 PARAM-00).
    pub cost_multiple: Rate,
    /// `card.ttl` 1H 24 · 4H 30 sTF bars (구 PARAM-00).
    pub ttl_bars: StfTable<u32>,
    /// `card.build_zone` 0.5 × A_s: CONVICTION build zone `[hi, hi + 0.5·A_s]` (ENTRY-11).
    pub build_zone_k: Rate,
    /// `card.tf_conflict_bars` 24 sTF bars (v3.1 설계 contract안).
    pub tf_conflict_bars: u32,
    /// `exec.peg_cap` 0.15 × A_s: entry cap = edge ± 0.15·A_s (ENTRY-19).
    pub peg_cap_k: Rate,
    /// `exec.slip` (v3.1 설계 contract안).
    pub slip: SlipPolicy,
    /// `fees` maker 0.0002 · taker 0.0005 (`app/fees.py:57-58`).
    pub fees: FeeSchedule,
    /// `mgmt.emergency_m` 0.5 × A_pin (ENTRY-04 · MGMT-02).
    pub emergency_m: Rate,
    /// `risk.alignment_mult` 1.0 / 0.7 / 0.5 (구 PARAM-00, 클램프 삭제).
    pub alignment_mult: AlignmentTable<Rate>,
    /// `risk.rank_mult` PRIMARY 1.0 (구 PARAM-00).
    pub rank_mult_primary: Rate,
    /// `risk.rank_mult` SECONDARY 0.7 (구 PARAM-00).
    pub rank_mult_secondary: Rate,
    /// `mgmt.runner_fraction` WITH 0.6 · NEUTRAL 0.4 · AGAINST 0 (구 PARAM-00; AGAINST = T1 전량,
    /// T37).
    pub runner_fraction: AlignmentTable<Rate>,
    /// `cost.expected_hold_bars` 1H 12 · 4H 18 sTF bars (v3.1 설계 contract안).
    pub expected_hold_bars: StfTable<u32>,
    /// `cost.funding_fallback` 0.01 % per funding interval, paid (§21-3).
    pub funding_fallback: Rate,
    /// The 8 h funding interval of the `fund_rate` formula (SC-CORE "× H_exp / 8h").
    pub funding_interval: Dur,
}

impl ScenarioPolicy {
    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            room_min_r: AlignmentTable {
                with: hundredths(80),
                neutral: hundredths(100),
                against: hundredths(120),
            },
            cost_multiple: hundredths(300),
            ttl_bars: StfTable { h1: 24, h4: 30 },
            build_zone_k: hundredths(50),
            tf_conflict_bars: 24,
            peg_cap_k: hundredths(15),
            slip: SlipPolicy {
                atr_1m_k: hundredths(50),
                atr_5m_k: hundredths(20),
            },
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            emergency_m: hundredths(50),
            alignment_mult: AlignmentTable {
                with: hundredths(100),
                neutral: hundredths(70),
                against: hundredths(50),
            },
            rank_mult_primary: hundredths(100),
            rank_mult_secondary: hundredths(70),
            runner_fraction: AlignmentTable {
                with: hundredths(60),
                neutral: hundredths(40),
                against: hundredths(0),
            },
            expected_hold_bars: StfTable { h1: 12, h4: 18 },
            funding_fallback: Rate(10_000),
            funding_interval: Dur(8 * Dur::HOUR.0),
        }
    }

    /// Gate thresholds for `alignment`.
    pub fn gate_thresholds(&self, alignment: Alignment) -> GateThresholds {
        GateThresholds {
            room_min_r: self.room_min_r.read(alignment),
            cost_multiple: self.cost_multiple,
        }
    }

    pub fn rank_mult(&self, rank: Rank) -> Rate {
        match rank {
            Rank::Primary => self.rank_mult_primary,
            Rank::Secondary => self.rank_mult_secondary,
        }
    }

    /// Ranges that keep the exact integer gate inside i128 and meaningful: `room_min_r` in (0, 10],
    /// `cost_multiple` in [1, 10], fees and fallback funding in [0, 1 %), fractions in [0, 1],
    /// positive TTL / hold / interval.
    pub fn validate(&self) -> Result<(), PolicyError> {
        let fail = |rule| Err(PolicyError { rule });
        let unit = hundredths(100);
        let in_range = |rate: Rate, lo: i64, hi: i64| (lo..=hi).contains(&rate.0);
        let r = self.room_min_r;
        if ![r.with, r.neutral, r.against]
            .iter()
            .all(|value| value.0 > 0 && value.0 <= 10 * unit.0)
        {
            return fail("room_min_r in (0, 10]");
        }
        if !in_range(self.cost_multiple, unit.0, 10 * unit.0) {
            return fail("cost_multiple in [1, 10]");
        }
        let cent = unit.0 / 100;
        let small = [self.fees.maker, self.fees.taker, self.funding_fallback];
        if !small.iter().all(|rate| in_range(*rate, 0, cent - 1)) {
            return fail("fees and funding fallback in [0, 1 %)");
        }
        let fractions = [
            self.build_zone_k,
            self.peg_cap_k,
            self.slip.atr_1m_k,
            self.slip.atr_5m_k,
            self.emergency_m,
            self.rank_mult_primary,
            self.rank_mult_secondary,
        ];
        let tables = [self.alignment_mult, self.runner_fraction];
        let table_values = tables.iter().flat_map(|t| [t.with, t.neutral, t.against]);
        if !fractions
            .into_iter()
            .chain(table_values)
            .all(|rate| rate.0 >= 0 && rate.0 <= 10 * unit.0)
        {
            return fail("multipliers and fractions in [0, 10]");
        }
        let counts = [
            self.ttl_bars.h1,
            self.ttl_bars.h4,
            self.expected_hold_bars.h1,
            self.expected_hold_bars.h4,
            self.tf_conflict_bars,
        ];
        if counts.contains(&0) || self.funding_interval.0 <= 0 {
            return fail("TTL, hold, conflict window and funding interval are positive");
        }
        Ok(())
    }
}
