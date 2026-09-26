//! Campaign risk policy (STRATEGY §12 PARAM-00 `risk.*` · `account.*` · `card.stage_split` rows;
//! §8 RISK-00 1 · 3; §5 SC-CORE 「사이징」 · 「청산 실행 가능성·레버리지·증거금」). Every value is
//! `# unverified initial` unless the §12 row marks it "계약 고정"; the source of each value is the
//! §12 "근거" column quoted on the field. The runtime loads the values from `config/v3` into this
//! struct (config_hash); kernel code never reads files and never hard-codes a threshold outside it.
//!
//! Fees (`fees` row), `exec.slip`, `card.room_min_r` and `card.cost_multiple` are not here: they are
//! inputs of `crypto_scenario::risk_geometry` (`CostTerms`, `GateThresholds`), passed through.
//! MMR and `venue.max_notional_usdt` live in the versioned static table `config/v3/mmr_table.v1.toml`
//! (`crate::feasibility::MmrTable`).
use crypto_domain::num::{E8, Money, Rate};
use crypto_domain::scenario::EntryStage;
use crypto_domain::trend::{Alignment, Rank};

/// `Rate` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// Whole USDT as Money (e16).
const fn usdt(units: i64) -> Money {
    Money(units as i128 * (E8 as i128) * (E8 as i128))
}

/// `risk.margin_mode` (PARAM-00 "계약 고정"): the only margin mode of the shadow account.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MarginMode {
    /// `venue_bracket.py` docstring "margin_mode is fixed isolated".
    Isolated,
}

/// `risk.alignment_mult` (m_align, RISK-00 1; no clamp, no product floor).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AlignmentMultipliers {
    /// WITH 1.0 `# unverified initial` (구 PARAM-00, 클램프 삭제).
    pub with: Rate,
    /// NEUTRAL 0.7 `# unverified initial` (구 PARAM-00).
    pub neutral: Rate,
    /// AGAINST 0.5 `# unverified initial` (구 PARAM-00).
    pub against: Rate,
}

impl AlignmentMultipliers {
    pub const fn get(&self, alignment: Alignment) -> Rate {
        match alignment {
            Alignment::With => self.with,
            Alignment::Neutral => self.neutral,
            Alignment::Against => self.against,
        }
    }
}

/// `risk.rank_mult` (m_rank, RISK-00 1).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RankMultipliers {
    /// PRIMARY 1.0 `# unverified initial` (구 PARAM-00).
    pub primary: Rate,
    /// SECONDARY 0.7 `# unverified initial` (구 PARAM-00).
    pub secondary: Rate,
}

impl RankMultipliers {
    pub const fn get(&self, rank: Rank) -> Rate {
        match rank {
            Rank::Primary => self.primary,
            Rank::Secondary => self.secondary,
        }
    }
}

/// `card.stage_split` (s_stage, RISK-00 1: SCOUT 40 / CONFIRMATION 35 / CONVICTION 25 % of R0_plan).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StageSplit {
    /// 0.40 `# unverified initial` (구 PARAM-00, BT01 시드; 절제 ③).
    pub scout: Rate,
    /// 0.35 `# unverified initial` (구 PARAM-00, BT01 시드).
    pub confirmation: Rate,
    /// 0.25 `# unverified initial` (구 PARAM-00, BT01 시드).
    pub conviction: Rate,
}

impl StageSplit {
    pub const fn get(&self, stage: EntryStage) -> Rate {
        match stage {
            EntryStage::Scout => self.scout,
            EntryStage::Confirmation => self.confirmation,
            EntryStage::Conviction => self.conviction,
        }
    }
}

/// Sizing, leverage and margin policy of STRATEGY §8 RISK-00 1 · 3.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignRiskPolicy {
    /// `risk.r_fraction` 1 % of Equity_snapshot `# unverified initial` (구 PARAM-00, 현행
    /// `style_base_r` 승계; 대표님 결정).
    pub r_fraction: Rate,
    pub alignment_mult: AlignmentMultipliers,
    pub rank_mult: RankMultipliers,
    pub stage_split: StageSplit,
    /// `risk.max_leverage` 10 `# unverified initial` (`risk/models.py:60`).
    pub max_leverage: u32,
    /// `risk.margin_mode` ISOLATED (계약 고정).
    pub margin_mode: MarginMode,
    /// `risk.liq_buffer` coefficient on `A_s`: buffer = stress_slip + 0.5·A_s `# unverified initial`
    /// (MGMT-03; §12 비교 {0.25, 0.5, 1.0}).
    pub liq_buffer_a_k: Rate,
    /// T46 `slip_allow`: loss ≤ R0_plan × (1 + slip_allow) before `PROTECTION_SLIPPAGE_EXCESS`.
    /// 0 `# unverified initial`. The canon gives no value; 0 follows SC-CORE 「사이징」 "1R 초과는
    /// 갭·급변으로 E 너머에서 체결된 경우뿐" (the modelled slip is already inside `u(P)`).
    pub slip_allow: Rate,
    /// `account.shadow_equity_init` 10,000 USDT (`storage/effect_store.py:976`; 대표님 변경 가능).
    pub shadow_equity_init: Money,
}

impl CampaignRiskPolicy {
    /// The §12 initial values.
    pub const fn v3_initial() -> Self {
        Self {
            r_fraction: hundredths(1),
            alignment_mult: AlignmentMultipliers {
                with: hundredths(100),
                neutral: hundredths(70),
                against: hundredths(50),
            },
            rank_mult: RankMultipliers {
                primary: hundredths(100),
                secondary: hundredths(70),
            },
            stage_split: StageSplit {
                scout: hundredths(40),
                confirmation: hundredths(35),
                conviction: hundredths(25),
            },
            max_leverage: 10,
            margin_mode: MarginMode::Isolated,
            liq_buffer_a_k: hundredths(50),
            slip_allow: Rate(0),
            shadow_equity_init: usdt(10_000),
        }
    }
}
