//! D-54 (engine v60) entry score: literature-prior log-odds per playbook → p(T1 before the stop)
//! → expected R → enter or not, and a size tier. 정민님 2026-10-13: "각 상황마다 가중치를 다르게
//! … 점수화해서 일정 수치 이상이면 진입하고 시드 분배", "이미 연구된 것·전문가들이 말한 것
//! 보고", "백테스트 결과는 그닥 못 믿겠다, 섀도우 결과를 믿고 싶다".
//!
//! - Weights are priors with sources (`session_20261013_pro_pipeline_v60.md` §8). They change only
//!   from shadow evidence under the §7-1 rule, never from a backtest fit.
//! - Every feature is three-valued (−1 against / 0 neutral or unknown / +1 for); an unreadable
//!   input is 0, never a pass.
//! - Base rate: with every feature neutral, p = 1 / (1 + R_T1) — the symmetric random-walk chance
//!   of reaching a target R_T1 stop-distances away before the stop. Earlier arms read R_T1 as the
//!   card's net room (costs deducted), so a neutral setup's expected R was 0. `gross_base_odds`
//!   (D-3 ⓐ, engine v63, 2026-10-14 pre-shadow review S-1) reads the gross distance ratio for the
//!   odds and keeps the net room for the payoff: a neutral setup's expected R is its cost
//!   (negative) and only positive evidence lifts it over the gate.
//! - Pure and deterministic over its inputs; available-at discipline is the caller's (every bar
//!   read here closed by the decision).
use serde::Serialize;

use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{AnchorStrength, CardKind, CardVariant};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
use crypto_domain::trigger::TriggerEventKind;

use crate::trigger::TriggerBar;

mod external;
mod indicators;
mod regime;
mod strength;
pub use external::{ExternalAgePolicy, ExternalReadings, ExternalThresholds};
pub use indicators::{
    IndicatorFeatures, IndicatorPlaybookWeights, IndicatorReadings, IndicatorThresholds,
    IndicatorWeights, read_indicator_features,
};
pub use regime::{
    DvolPolicy, PlaybookMultipliers, Regime, RegimeMultipliers, UNIT_MULTIPLIERS,
    compute_scaled_weight, evaluate_regime,
};
pub use strength::{StrengthPolicy, ZoneStrength, classify_strength};

const DAY_US: i64 = 86_400_000_000;
const HOUR_US: i64 = 3_600_000_000;

/// The playbook a qualified entry belongs to (§6-3).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Playbook {
    /// P1: rejection at a level with the higher-TF trend (or neutral).
    TrendPullback,
    /// P2: rejection against the higher-TF trend, or with it while the 4H flow runs the other way
    /// (D-59).
    CounterTrend,
    /// P4: a broken level reclaimed (SB-S · RF-U).
    FailedBreak,
    /// P3/P5: acceptance through a level (RB-R · SX-A, entry rests in the retest band).
    Breakout,
}

/// Log-odds weights of one playbook, in hundredths (0.20 = 20).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct PlaybookWeights {
    pub trend: i32,
    pub overextended: i32,
    pub support_long: i32,
    pub round_number: i32,
    pub sweep: i32,
    pub rvol: i32,
    pub choch: i32,
    pub high_vol: i32,
    pub session: i32,
    /// D-65 ① OI × price quadrant.
    pub oi: i32,
    /// D-65 ② settled funding (the crowd pays on the other side).
    pub funding: i32,
    /// D-65 ③ kline taker flow of the last hour.
    pub cvd: i32,
    /// D-65 ④ global account long/short ratio.
    pub crowd: i32,
    /// D-65 ⑤ 24 h return relative to BTC (alts).
    pub rs: i32,
    /// D-66 anchor-zone strength (rejection: strong +, weak −; Breakout mirrored).
    pub strength: i32,
}

/// `entry.score` (D-54). All values `# unverified initial` unless a source is cited (§8 table).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ScorePolicy {
    /// Score gate on; `false` = v59 arm (no score, every qualified stage proceeds, tier 1.0).
    pub enabled: bool,
    /// Minimum expected R to enter (0.00: a neutral setup is allowed at the low tier).
    pub min_expected_r: Rate,
    /// Expected R at or above which the size tier is top (D-63: 0.60R).
    pub top_tier_r: Rate,
    /// Expected R at or above which the size tier is high (0.30R).
    pub high_tier_r: Rate,
    /// Expected R below which the size tier is low (0.10R).
    pub low_tier_r: Rate,
    /// R0_plan multiplier per tier (D-63 RISK-00 1 amended: low ×0.5 · base ×1.0 · high ×2.0 ·
    /// top ×3.0, so `risk.r_fraction` 1 % becomes 0.5~3 % per trade; applied once at the
    /// campaign's opening stage).
    pub low_mult: Rate,
    pub base_mult: Rate,
    pub high_mult: Rate,
    pub top_mult: Rate,
    /// Short-term move (4 h) of at least this many ATR_1H counts as overextended.
    pub overextension_atr_1h: Rate,
    /// RVOL (trigger 15m volume / same-slot mean of prior days) at or above = +1.
    pub rvol_high: Rate,
    /// RVOL at or below = −1.
    pub rvol_low: Rate,
    /// Realized 1-day / 5-day mean daily range at or above = high-volatility regime.
    pub high_vol_ratio: Rate,
    pub trend_pullback: PlaybookWeights,
    pub counter_trend: PlaybookWeights,
    pub failed_break: PlaybookWeights,
    pub breakout: PlaybookWeights,
    /// `entry.score_external` (D-65, `# unverified initial`): the five external-data features
    /// read their PIT readings ([`ExternalReadings`]); `false` = the v59/v60 arm (they read 0).
    pub external: bool,
    /// D-65 feature thresholds.
    pub external_thresholds: ExternalThresholds,
    /// D-65 windows and per-source staleness the caller resolves the readings with.
    pub external_age: ExternalAgePolicy,
    /// `entry.score_regime` (D-64, `# unverified initial`): the playbook weights are scaled by
    /// the regime's multipliers before the tilt sum; `false` = the v59/v60 arm (every multiplier
    /// ×1.0; the regime is still read and recorded).
    pub regime: bool,
    /// D-64 multipliers per regime and playbook, hundredths.
    pub regime_multipliers: RegimeMultipliers,
    /// D-64 DVOL arm of HighVol (BTC / ETH) and the windows the caller resolves it with.
    pub dvol: DvolPolicy,
    /// `entry.score_strength` (D-66, `# unverified initial`): the `strength` feature reads the
    /// card's pinned anchor-view facts; `false` = the v59/v60 arm (it reads 0). Never a gate.
    pub strength: bool,
    /// D-66 class boundaries.
    pub strength_rule: StrengthPolicy,
    /// `entry.score_indicators` (D-72, engine v62, `# unverified initial`): the indicator features
    /// read their PIT readings ([`IndicatorReadings`]); `false` = the earlier arms (they read 0).
    /// The three D-72 fields are left out of the policy hash while off, zero and initial, so the
    /// v59 · v60 · v61 arms keep their bytes.
    #[serde(skip_serializing_if = "is_off")]
    pub indicators: bool,
    /// D-72 weights per playbook.
    #[serde(skip_serializing_if = "IndicatorPlaybookWeights::is_zero")]
    pub indicator_weights: IndicatorPlaybookWeights,
    /// D-72 thresholds.
    #[serde(skip_serializing_if = "IndicatorThresholds::is_initial")]
    pub indicator_thresholds: IndicatorThresholds,
    /// `entry.score_gross_odds` (D-3 ⓐ, engine v63): base odds on the gross distance ratio, payoff
    /// on the net room (module docs). `false` = the earlier arms (odds on the net room).
    #[serde(skip_serializing_if = "is_off")]
    pub gross_base_odds: bool,
    /// `entry.score_counter_trend_plain` (D-4 ⓐⓑ, engine v63, S-5): CounterTrend reads no regime
    /// multiplier, and its with-bias / against-flow case (D-59 second condition) no trend credit.
    /// `false` = the earlier arms.
    #[serde(skip_serializing_if = "is_off")]
    pub counter_trend_plain: bool,
    /// `entry.score_turn_plain` (D-1 companion, engine v63): under a TURN-sourced NEUTRAL bias no
    /// regime multiplier applies (not the RANGE row), and an entry against the 4H flow gets no
    /// overextended credit. `false` = the earlier arms.
    #[serde(skip_serializing_if = "is_off")]
    pub turn_plain: bool,
    /// `entry.score_resistance_short` (D-87, engine v64): weights of the `resistance_short` feature
    /// per playbook. All zero = the earlier arms: the feature reads 0 and the field is left out of
    /// the policy hash, so the v59 … v63 arms keep their bytes.
    #[serde(skip_serializing_if = "ResistanceShortWeights::is_zero")]
    pub resistance_short: ResistanceShortWeights,
    /// D-97 `entry.score_flow` (engine v64, `# unverified initial` 10 = half of `trend` 20):
    /// log-odds weight (hundredths) of the 4H `flow` reading (+1 with the entry, −1 against),
    /// ×1.0 in every playbook and regime. 0 = the earlier arms (left out of the policy hash).
    #[serde(skip_serializing_if = "is_zero_weight")]
    pub flow_weight: i32,
}

fn is_zero_weight(x: &i32) -> bool {
    *x == 0
}

fn is_off(on: &bool) -> bool {
    !*on
}

fn is_zero_feature(x: &i8) -> bool {
    *x == 0
}

/// D-87 (engine v64, `# unverified initial`): log-odds weight of `resistance_short` (a short at a
/// resistance, RF) per playbook, hundredths. Osler (2000, FRBNY *EPR* "Support for Resistance")
/// finds reversals at support and resistance alike; the support > resistance tilt (Tsinaslanidis)
/// stays as `support_long` 10 : `resistance_short` 5. FailedBreak 0 mirrors `support_long`; an RF
/// card is never Breakout. Read ×1.0 in every regime (as `support_long` in every D-64 row).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ResistanceShortWeights {
    pub trend_pullback: i32,
    pub counter_trend: i32,
    pub failed_break: i32,
    pub breakout: i32,
}

impl ResistanceShortWeights {
    /// The earlier arms (feature off).
    pub const ZERO: ResistanceShortWeights = ResistanceShortWeights {
        trend_pullback: 0,
        counter_trend: 0,
        failed_break: 0,
        breakout: 0,
    };

    /// STRATEGY D-87: TrendPullback · CounterTrend 5, FailedBreak · Breakout 0.
    pub const V64: ResistanceShortWeights = ResistanceShortWeights {
        trend_pullback: 5,
        counter_trend: 5,
        failed_break: 0,
        breakout: 0,
    };

    pub fn is_zero(&self) -> bool {
        *self == Self::ZERO
    }

    /// The weight of `playbook`.
    pub fn read(&self, playbook: Playbook) -> i32 {
        match playbook {
            Playbook::TrendPullback => self.trend_pullback,
            Playbook::CounterTrend => self.counter_trend,
            Playbook::FailedBreak => self.failed_break,
            Playbook::Breakout => self.breakout,
        }
    }
}

const fn hundredths(value: i64) -> Rate {
    Rate(value * 1_000_000)
}

impl ScorePolicy {
    /// §8 priors (sources in the session doc): daily trend (Detzel 2021, Gerritsen 2020),
    /// 1-4 h reversal (De Nicola 2021, Wen 2022), support > resistance (Tsinaslanidis), round
    /// numbers (Urquhart 2017, Osler), sweep-reclaim (Connors & Raschke, practitioner), breakout
    /// volume (practitioner), CHoCH (practitioner, 정민님 P2), volatility/session windows (Eross
    /// 2019, Shen 2022).
    pub const V60: ScorePolicy = ScorePolicy {
        enabled: true,
        min_expected_r: hundredths(0),
        top_tier_r: hundredths(60),
        high_tier_r: hundredths(30),
        low_tier_r: hundredths(10),
        // v60: three tiers ×0.5 · ×1.0 · ×1.5 (the top tier sizes as high).
        low_mult: hundredths(50),
        base_mult: hundredths(100),
        high_mult: hundredths(150),
        top_mult: hundredths(150),
        overextension_atr_1h: hundredths(100),
        rvol_high: hundredths(150),
        rvol_low: hundredths(67),
        high_vol_ratio: hundredths(150),
        trend_pullback: PlaybookWeights {
            trend: 20,
            overextended: 20,
            support_long: 10,
            round_number: 10,
            sweep: 20,
            rvol: 10,
            choch: 10,
            high_vol: 0,
            session: 0,
            oi: 0,
            funding: 0,
            cvd: 0,
            crowd: 0,
            rs: 0,
            strength: 0,
        },
        counter_trend: PlaybookWeights {
            trend: 20,
            overextended: 20,
            support_long: 10,
            round_number: 10,
            sweep: 30,
            rvol: 10,
            choch: 40,
            high_vol: -10,
            session: 0,
            oi: 0,
            funding: 0,
            cvd: 0,
            crowd: 0,
            rs: 0,
            strength: 0,
        },
        failed_break: PlaybookWeights {
            trend: 0,
            overextended: 20,
            support_long: 0,
            round_number: 10,
            sweep: 30,
            rvol: 10,
            choch: 10,
            high_vol: 10,
            session: 0,
            oi: 0,
            funding: 0,
            cvd: 0,
            crowd: 0,
            rs: 0,
            strength: 0,
        },
        breakout: PlaybookWeights {
            trend: 30,
            overextended: -20,
            support_long: 0,
            round_number: 10,
            sweep: 0,
            rvol: 40,
            choch: 0,
            high_vol: 10,
            session: 10,
            oi: 0,
            funding: 0,
            cvd: 0,
            crowd: 0,
            rs: 0,
            strength: 0,
        },
        external: false,
        external_thresholds: ExternalThresholds::INITIAL,
        external_age: ExternalAgePolicy::INITIAL,
        regime: false,
        regime_multipliers: RegimeMultipliers::INITIAL,
        dvol: DvolPolicy::INITIAL,
        strength: false,
        strength_rule: StrengthPolicy::INITIAL,
        indicators: false,
        indicator_weights: IndicatorPlaybookWeights::ZERO,
        indicator_thresholds: IndicatorThresholds::INITIAL,
        gross_base_odds: false,
        counter_trend_plain: false,
        turn_plain: false,
        resistance_short: ResistanceShortWeights::ZERO,
        flow_weight: 0,
    };

    /// D-63 (engine v61, `# unverified initial`): the V60 priors with the tiers low < 0.10R ×0.5 ·
    /// base ×1.0 · high ≥ 0.30R ×2.0 · top ≥ 0.60R ×3.0 (정민님 10-13 "점수 일정 수치 이상이면
    /// 진입하고 시드 분배"; validated per tier after 50 shadow fills, §7-1).
    ///
    /// D-65: the external-data features on, weights (TrendPullback / CounterTrend / FailedBreak /
    /// Breakout) oi 15/15/10/30 · funding 10/20/15/0 · cvd 15/20/20/30 · crowd 10/20/15/0 · rs
    /// 15/0/10/10 (`# unverified initial`; zeroed per playbook when the shadow sign is reversed
    /// after 50 fills, §7-1). The V60 priors are written out unchanged.
    ///
    /// D-64: the regime multipliers on ([`RegimeMultipliers::INITIAL`]).
    ///
    /// D-66: the `strength` feature on, weights 10/10/10/15.
    pub const V61: ScorePolicy = ScorePolicy {
        high_mult: hundredths(200),
        top_mult: hundredths(300),
        trend_pullback: PlaybookWeights {
            trend: 20,
            overextended: 20,
            support_long: 10,
            round_number: 10,
            sweep: 20,
            rvol: 10,
            choch: 10,
            high_vol: 0,
            session: 0,
            oi: 15,
            funding: 10,
            cvd: 15,
            crowd: 10,
            rs: 15,
            strength: 10,
        },
        counter_trend: PlaybookWeights {
            trend: 20,
            overextended: 20,
            support_long: 10,
            round_number: 10,
            sweep: 30,
            rvol: 10,
            choch: 40,
            high_vol: -10,
            session: 0,
            oi: 15,
            funding: 20,
            cvd: 20,
            crowd: 20,
            rs: 0,
            strength: 10,
        },
        failed_break: PlaybookWeights {
            trend: 0,
            overextended: 20,
            support_long: 0,
            round_number: 10,
            sweep: 30,
            rvol: 10,
            choch: 10,
            high_vol: 10,
            session: 0,
            oi: 10,
            funding: 15,
            cvd: 20,
            crowd: 15,
            rs: 10,
            strength: 10,
        },
        breakout: PlaybookWeights {
            trend: 30,
            overextended: -20,
            support_long: 0,
            round_number: 10,
            sweep: 0,
            rvol: 40,
            choch: 0,
            high_vol: 10,
            session: 10,
            oi: 30,
            funding: 0,
            cvd: 30,
            crowd: 0,
            rs: 10,
            strength: 15,
        },
        external: true,
        regime: true,
        strength: true,
        ..ScorePolicy::V60
    };

    /// Engine v62: V61 plus the D-72 indicator features (weights in
    /// [`IndicatorPlaybookWeights::V62`]: Breakout `donchian` 12, every playbook `qh_imbalance` 8,
    /// the recorded features 0).
    pub const V62: ScorePolicy = ScorePolicy {
        indicators: true,
        indicator_weights: IndicatorPlaybookWeights::V62,
        ..ScorePolicy::V61
    };

    /// Engine v63 (2026-10-14 pre-shadow review, 정민님 "권고대로 전부 승인"): V62 plus D-3 ⓐ gross
    /// base odds, D-4 ⓐⓑ plain counter-trend and the D-1 companion under a TURN bias.
    pub const V63: ScorePolicy = ScorePolicy {
        gross_base_odds: true,
        counter_trend_plain: true,
        turn_plain: true,
        ..ScorePolicy::V62
    };

    /// Engine v64 (D-87, 정민님 2026-10-20 "권장대로"): V63 plus the `resistance_short` feature
    /// ([`ResistanceShortWeights::V64`]). V63 stays selectable with its bytes.
    pub const V64: ScorePolicy = ScorePolicy {
        resistance_short: ResistanceShortWeights::V64,
        // D-97 (정민님 2026-10-21 "추세는 가중치임 필터가 아니라"): TSMOM prior
        // (Moskowitz-Ooi-Pedersen 2012 *JFE*; Liu-Tsyvinski 2021 *RFS*), half of `trend`.
        flow_weight: 10,
        ..ScorePolicy::V63
    };

    /// The v59 arm: no score layer (every tier reads Base ×1.0).
    pub const OFF: ScorePolicy = ScorePolicy {
        enabled: false,
        ..ScorePolicy::V60
    };

    /// Size tier of an expected R (e8): top ≥ `top_tier_r`, high ≥ `high_tier_r`, low <
    /// `low_tier_r`, else base.
    pub fn read_tier(&self, expected_r_e8: i64) -> SizeTier {
        if expected_r_e8 >= self.top_tier_r.0 {
            SizeTier::Top
        } else if expected_r_e8 >= self.high_tier_r.0 {
            SizeTier::High
        } else if expected_r_e8 < self.low_tier_r.0 {
            SizeTier::Low
        } else {
            SizeTier::Base
        }
    }

    fn read_weights(&self, playbook: Playbook) -> &PlaybookWeights {
        match playbook {
            Playbook::TrendPullback => &self.trend_pullback,
            Playbook::CounterTrend => &self.counter_trend,
            Playbook::FailedBreak => &self.failed_break,
            Playbook::Breakout => &self.breakout,
        }
    }
}

/// Size tier of an entry (multiplies the stage risk budget).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum SizeTier {
    Low,
    Base,
    High,
    /// D-63: expected R ≥ `top_tier_r`.
    Top,
}

impl SizeTier {
    /// R0_plan multiplier of the tier, read from the policy (`ScorePolicy::{low,base,high,top}
    /// _mult`; D-63 ×0.5 · 1 · 2 · 3).
    pub fn read_multiplier(self, policy: &ScorePolicy) -> Rate {
        match self {
            SizeTier::Low => policy.low_mult,
            SizeTier::Base => policy.base_mult,
            SizeTier::High => policy.high_mult,
            SizeTier::Top => policy.top_mult,
        }
    }
}

/// Three-valued feature readings (−1 · 0 · +1).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct ScoreFeatures {
    pub trend: i8,
    pub overextended: i8,
    pub support_long: i8,
    /// D-87: +1 for a short RF card while [`ScorePolicy::resistance_short`] has a weight, else 0.
    /// Left out of the record at 0, so the earlier arms keep their ledger bytes.
    #[serde(skip_serializing_if = "is_zero_feature")]
    pub resistance_short: i8,
    /// D-97: +1 when the 4H `flow` runs with the entry, −1 against, while
    /// [`ScorePolicy::flow_weight`] is non-zero, else 0 (left out of the record at 0).
    #[serde(skip_serializing_if = "is_zero_feature")]
    pub flow: i8,
    pub round_number: i8,
    pub sweep: i8,
    pub rvol: i8,
    pub choch: i8,
    pub high_vol: i8,
    pub session: i8,
    pub oi: i8,
    pub funding: i8,
    pub cvd: i8,
    pub crowd: i8,
    pub rs: i8,
    pub strength: i8,
    /// D-72 indicator features (all 0 while `entry.score_indicators` is off).
    pub indicators: IndicatorFeatures,
}

/// The score of one qualified entry.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct ScoreReading {
    pub playbook: Playbook,
    /// D-64 regime of the decision (recorded under every arm).
    pub regime: Regime,
    pub features: ScoreFeatures,
    /// Sum of weight × feature, hundredths of a log-odds unit.
    pub tilt: i32,
    /// p(T1 before the stop) in e8.
    pub p_e8: i64,
    /// Expected R (e8): p · R_T1 − (1 − p).
    pub expected_r_e8: i64,
    pub enter: bool,
    pub tier: SizeTier,
}

impl PlaybookWeights {
    /// Every weight in [`ScoreFeatures::read_named`] order (the tilt sum pairs them by index).
    pub fn read_values(&self) -> [i32; 15] {
        [
            self.trend,
            self.overextended,
            self.support_long,
            self.round_number,
            self.sweep,
            self.rvol,
            self.choch,
            self.high_vol,
            self.session,
            self.oi,
            self.funding,
            self.cvd,
            self.crowd,
            self.rs,
            self.strength,
        ]
    }
}

impl ScoreFeatures {
    /// Every reading with its record name, in a fixed order (judgment notes, funnel counts): the
    /// fifteen [`PlaybookWeights`] features, then D-87 `resistance_short` (its own weight table).
    pub fn read_named(&self) -> [(&'static str, i8); 17] {
        [
            ("trend", self.trend),
            ("overextended", self.overextended),
            ("support_long", self.support_long),
            ("round_number", self.round_number),
            ("sweep", self.sweep),
            ("rvol", self.rvol),
            ("choch", self.choch),
            ("high_vol", self.high_vol),
            ("session", self.session),
            ("oi", self.oi),
            ("funding", self.funding),
            ("cvd", self.cvd),
            ("crowd", self.crowd),
            ("rs", self.rs),
            ("strength", self.strength),
            ("resistance_short", self.resistance_short),
            ("flow", self.flow),
        ]
    }
}

impl ScoreReading {
    /// The features that fired as `name+` / `name-`, comma-joined in [`ScoreFeatures::read_named`]
    /// order, `-` when none did. Bounded: one entry per feature (D-65 "which features fired").
    pub fn build_feature_note(&self) -> String {
        let fired: Vec<String> = self
            .features
            .read_named()
            .iter()
            .chain(self.features.indicators.read_named().iter())
            .filter(|(_, x)| *x != 0)
            .map(|(name, x)| format!("{name}{}", if *x > 0 { '+' } else { '-' }))
            .collect();
        if fired.is_empty() {
            "-".to_string()
        } else {
            fired.join(",")
        }
    }
}

/// What the score reads at one decision.
pub struct ScoreInput<'a> {
    pub at: Ts,
    pub symbol: Symbol,
    pub side: Side,
    pub kind: CardKind,
    pub variant: CardVariant,
    /// Recorded only; the playbook reads `map_bias` and `flow` (D-59).
    pub alignment: Option<Alignment>,
    /// D1-led `map_bias` of the card's lane (W1 fallback, STATE-03).
    pub map_bias: Option<MapBias>,
    /// Its source; TURN = a W1 fallback held NEUTRAL by D-1 ① (`turn_plain` reads it).
    pub map_bias_source: Option<MapBiasSource>,
    /// 4H `flow` of the card's lane (STATE-03, D-59).
    pub flow: Option<Direction>,
    pub trigger: TriggerEventKind,
    /// The anchor zone.
    pub zone_lo: Px,
    pub zone_hi: Px,
    /// Net room to T1 in R (card gate, costs deducted).
    pub net_room_r: Rate,
    /// Gross distance ratio to T1 (target ÷ |entry − E| before costs, card gate; D-3 ⓐ). `None` =
    /// the net room stands in for the odds.
    pub gross_room_r: Option<Rate>,
    /// ATR14 of 15m bars (`TriggerFeed::atr_15m_f64`).
    pub atr_15m: Option<f64>,
    /// Closed 15m bars, ascending, covering at least the last 6 days when available.
    pub m15: &'a [TriggerBar],
    /// Closed 5m bars from the episode start, ascending.
    pub m5: &'a [TriggerBar],
    pub episode_start: Ts,
    /// D-65 external readings, PIT-resolved by the caller (`None` fields read 0).
    pub external: ExternalReadings,
    /// D-64 DVOL 24 h change (BTC / ETH), PIT-resolved by the caller with [`DvolPolicy`];
    /// `None` = another symbol, stale or missing.
    pub dvol_change_24h: Option<Rate>,
    /// The card's scenario TF (D-66 weak row: top member TF ≤ sTF).
    pub stf: Tf,
    /// D-66 anchor-view facts the card pinned at creation (`None` reads 0).
    pub anchor_strength: Option<AnchorStrength>,
    /// D-72 indicator readings, PIT-resolved by the caller (`None` fields read 0).
    pub indicators: IndicatorReadings,
}

/// Which playbook a card belongs to (§6-3, D-59): SbS · RfU → FailedBreak and RB · SX →
/// Breakout first; then CounterTrend when the card's side differs from a directional `map_bias`,
/// or matches it while the 4H `flow` runs Up/Down the other way; everything else (NEUTRAL box
/// included, unknown bias or flow) is TrendPullback.
pub fn classify_playbook(
    kind: CardKind,
    variant: CardVariant,
    side: Side,
    map_bias: Option<MapBias>,
    flow: Option<Direction>,
) -> Playbook {
    let card = match side {
        Side::Long => MapBias::Up,
        Side::Short => MapBias::Down,
    };
    let flow_against = matches!(
        (side, flow),
        (Side::Long, Some(Direction::Down)) | (Side::Short, Some(Direction::Up))
    );
    let against_bias = map_bias.is_some_and(|bias| bias != MapBias::Neutral && bias != card);
    match (kind, variant) {
        (_, CardVariant::SbS | CardVariant::RfU) => Playbook::FailedBreak,
        (CardKind::RB | CardKind::SX, _) => Playbook::Breakout,
        _ if against_bias || (map_bias == Some(card) && flow_against) => Playbook::CounterTrend,
        _ => Playbook::TrendPullback,
    }
}

/// Feature readings and the expected R of one qualified entry.
pub fn evaluate_score(input: &ScoreInput<'_>, policy: &ScorePolicy) -> ScoreReading {
    let playbook = classify_playbook(
        input.kind,
        input.variant,
        input.side,
        input.map_bias,
        input.flow,
    );
    let mut features = ScoreFeatures {
        trend: read_trend(input.side, input.map_bias),
        overextended: read_overextended(input, policy),
        support_long: i8::from(input.side == Side::Long && input.kind == CardKind::SB),
        resistance_short: i8::from(
            !policy.resistance_short.is_zero()
                && input.side == Side::Short
                && input.kind == CardKind::RF,
        ),
        flow: if policy.flow_weight == 0 {
            0
        } else {
            read_flow(input.side, input.flow)
        },
        round_number: i8::from(contains_round_number(
            input.symbol,
            input.zone_lo,
            input.zone_hi,
        )),
        sweep: i8::from(matches!(
            input.trigger,
            TriggerEventKind::SweepReclaim | TriggerEventKind::SweepReturn
        )),
        rvol: read_rvol(input, policy),
        choch: read_choch(input),
        high_vol: read_high_vol(input, policy),
        session: i8::from(is_open_session(input.at)),
        ..ScoreFeatures::default()
    };
    if policy.external {
        external::apply_external_features(
            &mut features,
            &input.external,
            input.side,
            input.symbol,
            playbook,
            &policy.external_thresholds,
        );
    }
    if policy.strength {
        features.strength = strength::read_strength(
            input.anchor_strength,
            input.stf,
            playbook,
            &policy.strength_rule,
        );
    }
    if policy.indicators {
        features.indicators =
            read_indicator_features(&input.indicators, input.side, &policy.indicator_thresholds);
    }
    let card_bias = match input.side {
        Side::Long => MapBias::Up,
        Side::Short => MapBias::Down,
    };
    let flow_against = matches!(
        (input.side, input.flow),
        (Side::Long, Some(Direction::Down)) | (Side::Short, Some(Direction::Up))
    );
    // D-1 companion: under a TURN bias (a W1 fallback held NEUTRAL) an entry against the 4H flow is
    // not a "reversal after a stretch" (2026-10-14 pre-shadow review S-5).
    let turn = policy.turn_plain && input.map_bias_source == Some(MapBiasSource::Turn);
    if turn && flow_against && features.overextended > 0 {
        features.overextended = 0;
    }
    // D-4 ⓑ: the D-59 second condition (card = bias, 4H flow against) earns no trend credit.
    let counter_trend_plain = policy.counter_trend_plain && playbook == Playbook::CounterTrend;
    if counter_trend_plain && input.map_bias == Some(card_bias) {
        features.trend = 0;
    }
    let regime = evaluate_regime(
        features.high_vol > 0,
        input.dvol_change_24h,
        input.map_bias,
        input.flow,
        &policy.dvol,
    );
    // D-4 ⓐ · D-1 companion: CounterTrend and a TURN bias read no regime multiplier (a TURN bias
    // would otherwise take the RANGE row: trend ×0.5 · overextended ×1.5).
    let multipliers = if policy.regime && !turn && !counter_trend_plain {
        policy.regime_multipliers.read(regime, playbook)
    } else {
        &UNIT_MULTIPLIERS
    };
    // D-72: the indicator features add ×1.0 (no regime multiplier); D-87 `resistance_short` too
    // (×1.0 in every regime, as `support_long`).
    let tilt = compute_tilt(policy.read_weights(playbook), multipliers, &features)
        + policy
            .indicator_weights
            .read(playbook)
            .compute_tilt(&features.indicators)
        + policy.resistance_short.read(playbook) * i32::from(features.resistance_short)
        + policy.flow_weight * i32::from(features.flow);
    let (p_e8, expected_r_e8) = match input.gross_room_r.filter(|_| policy.gross_base_odds) {
        Some(gross) => compute_logistic_gross(gross, input.net_room_r, tilt),
        None => compute_logistic(input.net_room_r, tilt),
    };
    let tier = policy.read_tier(expected_r_e8);
    ScoreReading {
        playbook,
        regime,
        features,
        tilt,
        p_e8,
        expected_r_e8,
        enter: !policy.enabled || expected_r_e8 >= policy.min_expected_r.0,
        tier: if policy.enabled { tier } else { SizeTier::Base },
    }
}

/// Fixed-point scale of the logistic (1e12): `e^20 · S` times `e · S` stays inside i128.
const LOGIT_SCALE: i128 = 1_000_000_000_000;
/// `e × LOGIT_SCALE` (2.718281828459045…, truncated; relative error < 2e-14).
const E_SCALED: i128 = 2_718_281_828_459;
/// Tilt bound of the logistic in hundredths (±20 log-odds units): a numeric range guard, not a
/// strategy threshold — p is within 1e-8 of 0 or 1 long before it.
const TILT_BOUND: i32 = 2_000;
/// Taylor terms of `e^x`, `0 ≤ x < 1` (the 20th term is below 1e-18).
const EXP_TERMS: i128 = 20;

/// `e^(tilt/100)` in `LOGIT_SCALE` fixed point, integer only (ARCHITECTURE §1-4 kernel purity: no
/// libm transcendental): `e^n` by repeated multiplication for the whole part, a Taylor series for
/// the hundredths, `S² / e^|t|` for a negative tilt. The tilt is clamped to ±`TILT_BOUND`.
fn compute_exp_hundredths(tilt: i32) -> i128 {
    let s = LOGIT_SCALE;
    let t = tilt.clamp(-TILT_BOUND, TILT_BOUND);
    let magnitude = i128::from(t.unsigned_abs());
    let (whole, fraction) = (magnitude / 100, magnitude % 100);
    let mut value = s;
    for _ in 0..whole {
        value = value * E_SCALED / s;
    }
    let x = fraction * s / 100;
    let (mut term, mut series) = (s, s);
    for k in 1..=EXP_TERMS {
        term = term * x / s / k;
        if term == 0 {
            break;
        }
        series += term;
    }
    value = value * series / s;
    if t < 0 { s * s / value } else { value }
}

/// `a / b` rounded half away from zero (`b > 0`), as `f64::round`.
fn round_div(a: i128, b: i128) -> i128 {
    if a >= 0 {
        (a + b / 2) / b
    } else {
        -((-a + b / 2) / b)
    }
}

/// `(p_e8, expected_r_e8)` of a net room `R` (`max(0, net_room_r)`) and a tilt (module docs: base
/// odds `1/R` — the neutral p = 1/(1+R) — times `e^(tilt/100)`): `p = e^t / (R + e^t)`, expected R
/// `= p·R − (1 − p) = p·(R + 1) − 1`. Integer fixed point; within 1e-8 of the f64 logistic.
pub fn compute_logistic(net_room_r: Rate, tilt: i32) -> (i64, i64) {
    let s = LOGIT_SCALE;
    let e8 = i128::from(crypto_domain::num::E8);
    let room = i128::from(net_room_r.0.max(0)) * (s / e8);
    let e_t = compute_exp_hundredths(tilt);
    let denominator = room + e_t;
    let p_e8 = round_div(e_t * e8, denominator);
    let expected = round_div(e_t * (room + s), denominator) - s;
    let expected_r_e8 = round_div(expected, s / e8);
    (
        i64::try_from(p_e8).unwrap_or(i64::MAX),
        i64::try_from(expected_r_e8).unwrap_or(i64::MAX),
    )
}

/// D-3 ⓐ (engine v63): odds on the gross distance ratio, payoff on the net room (module docs):
/// `p = e^t / (R_gross + e^t)` — at t = 0 the driftless chance of T before E — and expected R
/// `= p·(R_net + 1) − 1`, so a neutral setup reads `(R_net − R_gross) / (1 + R_gross) < 0`, its
/// costs. Integer fixed point as [`compute_logistic`] (which is this with `R_gross = R_net`).
pub fn compute_logistic_gross(gross_room_r: Rate, net_room_r: Rate, tilt: i32) -> (i64, i64) {
    let s = LOGIT_SCALE;
    let e8 = i128::from(crypto_domain::num::E8);
    let gross = i128::from(gross_room_r.0.max(0)) * (s / e8);
    let net = i128::from(net_room_r.0.max(0)) * (s / e8);
    let e_t = compute_exp_hundredths(tilt);
    let denominator = gross + e_t;
    let p_e8 = round_div(e_t * e8, denominator);
    let expected = round_div(e_t * (net + s), denominator) - s;
    let expected_r_e8 = round_div(expected, s / e8);
    (
        i64::try_from(p_e8).unwrap_or(i64::MAX),
        i64::try_from(expected_r_e8).unwrap_or(i64::MAX),
    )
}

/// Σ (weight × regime multiplier, rounded to a hundredth by [`compute_scaled_weight`]) × feature
/// (hundredths of a log-odds unit; integer only). Pairs the fifteen [`PlaybookWeights`] features
/// by index; `resistance_short` (the sixteenth reading) is summed by the caller.
fn compute_tilt(w: &PlaybookWeights, m: &PlaybookWeights, f: &ScoreFeatures) -> i32 {
    let weights = w.read_values();
    weights
        .iter()
        .zip(m.read_values())
        .zip(f.read_named().into_iter().take(weights.len()))
        .map(|((weight, multiplier), (_, x))| {
            compute_scaled_weight(*weight, multiplier) * i32::from(x)
        })
        .sum::<i32>()
}

/// D-97: +1 = the 4H flow runs with the entry, −1 = against, 0 = range / transition / unknown.
fn read_flow(side: Side, flow: Option<Direction>) -> i8 {
    match (side, flow) {
        (Side::Long, Some(Direction::Up)) | (Side::Short, Some(Direction::Down)) => 1,
        (Side::Long, Some(Direction::Down)) | (Side::Short, Some(Direction::Up)) => -1,
        _ => 0,
    }
}

fn read_trend(side: Side, bias: Option<MapBias>) -> i8 {
    match (side, bias) {
        (Side::Long, Some(MapBias::Up)) | (Side::Short, Some(MapBias::Down)) => 1,
        (Side::Long, Some(MapBias::Down)) | (Side::Short, Some(MapBias::Up)) => -1,
        _ => 0,
    }
}

/// +1: the last 4 h moved against the entry by ≥ k·ATR_1H (a reversal entry after a stretch);
/// −1: it moved with the entry by that much (chasing). ATR_1H ≈ 2 · ATR_15m (√4 scaling).
fn read_overextended(input: &ScoreInput<'_>, policy: &ScorePolicy) -> i8 {
    let (Some(atr), Some(last)) = (input.atr_15m, input.m15.last()) else {
        return 0;
    };
    let cutoff = last.bar.open_time.0 - 4 * HOUR_US;
    let Some(before) = input.m15.iter().rev().find(|b| b.bar.open_time.0 <= cutoff) else {
        return 0;
    };
    let move_px = (last.bar.close.0 - before.bar.close.0) as f64 / 1e8;
    let threshold = 2.0 * atr * (policy.overextension_atr_1h.0 as f64 / 1e8);
    if threshold <= 0.0 || !threshold.is_finite() {
        return 0;
    }
    let with_entry = match input.side {
        Side::Long => move_px,
        Side::Short => -move_px,
    };
    if with_entry <= -threshold {
        1
    } else if with_entry >= threshold {
        -1
    } else {
        0
    }
}

/// Round-number step per symbol (BTC 1,000 · ETH 100 · SOL / BNB 10 · XRP 0.1).
fn contains_round_number(symbol: Symbol, lo: Px, hi: Px) -> bool {
    let step: i64 = match symbol {
        Symbol::BTC => 1_000 * 100_000_000,
        Symbol::ETH => 100 * 100_000_000,
        Symbol::SOL | Symbol::BNB => 10 * 100_000_000,
        Symbol::XRP => 10_000_000,
    };
    let first = lo.0.div_euclid(step) * step + if lo.0.rem_euclid(step) == 0 { 0 } else { step };
    first <= hi.0
}

/// Volume of the last closed 15m bar / mean volume of the same time-of-day slot on prior days.
fn read_rvol(input: &ScoreInput<'_>, policy: &ScorePolicy) -> i8 {
    let Some(last) = input.m15.last() else {
        return 0;
    };
    let slot = last.bar.open_time.0.rem_euclid(DAY_US);
    let prior: Vec<f64> = input
        .m15
        .iter()
        .rev()
        .skip(1)
        .filter(|b| b.bar.open_time.0.rem_euclid(DAY_US) == slot)
        .take(5)
        .map(|b| b.bar.volume.0 as f64)
        .collect();
    if prior.len() < 3 {
        return 0;
    }
    let mean = prior.iter().sum::<f64>() / prior.len() as f64;
    if mean <= 0.0 {
        return 0;
    }
    let ratio = last.bar.volume.0 as f64 / mean;
    if ratio >= policy.rvol_high.0 as f64 / 1e8 {
        1
    } else if ratio <= policy.rvol_low.0 as f64 / 1e8 {
        -1
    } else {
        0
    }
}

/// CHoCH on 5m bars for a rejection entry: after the episode's extreme against the entry, a 5m
/// close beyond the extreme of the 3 bars just before that extreme bar (+1). Breakouts: 0.
fn read_choch(input: &ScoreInput<'_>) -> i8 {
    if matches!(input.kind, CardKind::RB | CardKind::SX) {
        return 0;
    }
    let bars: Vec<&TriggerBar> = input
        .m5
        .iter()
        .filter(|b| b.bar.open_time >= input.episode_start)
        .collect();
    let extreme = match input.side {
        Side::Long => bars.iter().enumerate().min_by_key(|(_, b)| b.bar.low.0),
        Side::Short => bars.iter().enumerate().max_by_key(|(_, b)| b.bar.high.0),
    };
    let Some((index, _)) = extreme else {
        return 0;
    };
    if index < 3 {
        return 0;
    }
    let pivot = match input.side {
        Side::Long => bars[index - 3..index].iter().map(|b| b.bar.high.0).max(),
        Side::Short => bars[index - 3..index].iter().map(|b| b.bar.low.0).min(),
    };
    let Some(pivot) = pivot else {
        return 0;
    };
    let broke = bars[index + 1..].iter().any(|b| match input.side {
        Side::Long => b.bar.close.0 > pivot,
        Side::Short => b.bar.close.0 < pivot,
    });
    i8::from(broke)
}

/// High-volatility regime: the last day's summed 15m ranges ≥ ratio × the prior days' mean.
fn read_high_vol(input: &ScoreInput<'_>, policy: &ScorePolicy) -> i8 {
    let Some(last) = input.m15.last() else {
        return 0;
    };
    let end = last.bar.open_time.0;
    let mut days = [0f64; 6];
    for b in input.m15 {
        let age = (end - b.bar.open_time.0) / DAY_US;
        if (0..6).contains(&age) {
            days[age as usize] += (b.bar.high.0 - b.bar.low.0) as f64;
        }
    }
    let prior: Vec<f64> = days[1..].iter().copied().filter(|d| *d > 0.0).collect();
    if prior.len() < 3 || days[0] <= 0.0 {
        return 0;
    }
    let mean = prior.iter().sum::<f64>() / prior.len() as f64;
    i8::from(days[0] / mean >= policy.high_vol_ratio.0 as f64 / 1e8)
}

/// US cash open 13:30–15:30 UTC or European open 07:00–09:00 UTC (volatility windows).
fn is_open_session(at: Ts) -> bool {
    let minute = at.0.rem_euclid(DAY_US) / 60_000_000;
    (810..930).contains(&minute) || (420..540).contains(&minute)
}
