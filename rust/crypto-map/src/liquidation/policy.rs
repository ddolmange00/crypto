//! Numbers of the liquidation map (map producer 7). Every value is `# unverified initial` and names
//! its source; the vendors (CoinGlass "Model 1", Hyblock) publish the shape of this computation and
//! none of its coefficients (R1 §1.1, `pipeline/results/session_20260913_upgrade_bundle/research/
//! R1_data_features_gpt_luna.md`), so these are engineering priors to be judged by the I33
//! with/without comparison (ablation arm ㉓), never a reproduction of a vendor model.
use crypto_domain::num::{Dur, Money};
use crypto_domain::symbol::Symbol;
use serde::Serialize;

use super::LiqMapError;

/// One leverage grid point and its prior mass (ppm of the new leveraged exposure).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LeverageTier {
    pub leverage: u32,
    pub weight_ppm: i64,
}

const fn tier(leverage: u32, weight_ppm: i64) -> LeverageTier {
    LeverageTier {
        leverage,
        weight_ppm,
    }
}

/// BTC / ETH leverage prior: 2–5x 40 % · 10–25x 40 % · 50–100x 20 %, mass spread uniformly over
/// the grid points of a band (R1 §1.3 "초기 engineering prior … 검증되지 않았습니다"; Arm A
/// `market_data/liquidation_estimate.py` `MAJOR_LEVERAGE_PRIOR`). `# unverified initial`.
pub const MAJOR_TIERS: [LeverageTier; 8] = [
    tier(2, 133_334),
    tier(3, 133_333),
    tier(5, 133_333),
    tier(10, 133_334),
    tier(20, 133_333),
    tier(25, 133_333),
    tier(50, 100_000),
    tier(100, 100_000),
];

/// SOL / XRP / BNB leverage prior: 2–5x 55 % · 10–25x 35 % · 50x 10 % (R1 §1.3 alts row; Arm A
/// `ALT_LEVERAGE_PRIOR`). `# unverified initial`.
pub const ALT_TIERS: [LeverageTier; 7] = [
    tier(2, 183_334),
    tier(3, 183_333),
    tier(5, 183_333),
    tier(10, 116_667),
    tier(20, 116_667),
    tier(25, 116_666),
    tier(50, 100_000),
];

/// The leverage prior of `symbol` (majors = BTC · ETH, R1 §1.3).
pub fn leverage_tiers(symbol: Symbol) -> &'static [LeverageTier] {
    match symbol {
        Symbol::BTC | Symbol::ETH => &MAJOR_TIERS,
        Symbol::SOL | Symbol::XRP | Symbol::BNB => &ALT_TIERS,
    }
}

/// Binance USDⓈ-M first-bracket maintenance margin rate (ppm): STRATEGY §21-3 "브래킷(tier1)"
/// row — BTC · ETH 0.40 %, SOL · XRP · BNB 0.50 % (`leverageBracket` is a signed endpoint, never
/// called here, AGENTS.md §2). The estimate wants where the venue would liquidate, so it takes the
/// venue's tier-1 rate, not the deliberately conservative risk model `config/v3/mmr_table.v1.toml`
/// (our own feasibility gate). Maintenance amount 0 (tier-1 `cum` is 0); a position above the
/// tier-1 notional cap is out of the model. `# unverified initial`.
pub const fn binance_mmr_ppm(symbol: Symbol) -> i64 {
    match symbol {
        Symbol::BTC | Symbol::ETH => 4_000,
        Symbol::SOL | Symbol::XRP | Symbol::BNB => 5_000,
    }
}

/// Hyperliquid maintenance margin rate (ppm) at `max_leverage`: "half of the initial margin at
/// max leverage" (Hyperliquid docs "Liquidations": 1.25 % for 40x assets).
pub fn hyperliquid_mmr_ppm(max_leverage: u32) -> i64 {
    1_000_000 / (2 * i64::from(max_leverage.max(1)))
}

/// Every scalar the map depends on.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LiqMapPolicy {
    /// Mass kept per 5m step (ppb): `2^(-5 min / half-life)` with half-life 24 h = 0.997596133
    /// (computed offline: `round(2 ** (-5 / 1440) * 1e9)`; the kernel uses no transcendental,
    /// ARCHITECTURE §5-4). Half-life 24 h = inside R1 §1.6's "15m/1h clusters: 12h–48h" band (the
    /// map serves 1H · 4H zones, OBS-03 #7). `# unverified initial`.
    pub decay_per_step_ppb: i64,
    /// Accumulator epoch length: the map read at `T` is the accumulator started at the canonical
    /// epoch `floor(T / epoch) · epoch − epoch` (history between one and two epochs, independent of
    /// where a run started). 7 days: mass older than 7 half-lives weighs < 2^-7 ≈ 0.8 %, the bound of
    /// the step at an epoch switch. `# unverified initial`.
    pub epoch: Dur,
    /// Bucket width in basis points of the epoch's first entry price: majors 10 bp, alts 20 bp
    /// (R1 §1.5 fixed-percent bins "BTC/ETH 0.05%–0.20% · alts 0.10%–0.50%"). `# unverified initial`.
    pub bucket_bp_major: i64,
    pub bucket_bp_alt: i64,
    /// `p_long` bound (ppm): no minute attributes more than 85 % of new exposure to one side — the
    /// prior is a tilt, never an attribution (Arm A `LiquidationEstimatePolicy.p_long_bound` 0.85;
    /// R1 §1.2 "ΔOI>0만으로 롱이 늘었다고 말할 수 없습니다"). `# unverified initial`.
    pub p_long_bound_ppm: i64,
    /// Gain on the 5m change of the top-trader position long share (R1 §1.2 α4 term,
    /// `z(log(top_long_short_ratio))`, taken as the change of the long share): 1.0 = a 1 pp rise of
    /// the top cohort's long share moves `p_long` by 1 pp. `# unverified initial`.
    pub top_tilt_gain_ppm: i64,
    /// A cross-venue OI sample is the value at a 5m boundary when taken at most this long before it.
    /// 2 min = two 1m samples. `# unverified initial`.
    pub venue_sample_max_age: Dur,
    /// Buckets below this mass are dropped after decay (1 USDT, Money e8). `# unverified initial`.
    pub prune_floor: Money,
    /// A map whose accumulator had a Binance OI step in fewer than this share of its 5m intervals
    /// is not read (ppm). `# unverified initial` 90 %.
    pub min_oi_coverage_ppm: i64,
    /// Zone pressure: the band reaches this many zone widths beyond the zone's far edge (below a
    /// support, above a resistance) — liquidations of positions opened at a level rest just past it.
    /// `# unverified initial` 1.
    pub zone_beyond_widths: i64,
    /// Zone pressure: a band is a cluster when its mean bucket mass is at or above this percentile
    /// of the bucket masses within the view span (empty buckets count as 0): "top quintile" = one of
    /// the bright bands of the heat map, scale-free. `# unverified initial` 80th percentile.
    pub zone_cluster_percentile_ppm: i64,
    /// Zone pressure: and holds at least this share of the mass within the view span (ppm, 2 %).
    /// `# unverified initial`.
    pub zone_min_share_ppm: i64,
    /// Zone pressure: view span around the band mid (basis points, ±10 %). `# unverified initial`.
    pub zone_view_span_bp: i64,
}

impl LiqMapPolicy {
    /// The initial values documented on each field.
    pub const INITIAL: LiqMapPolicy = LiqMapPolicy {
        decay_per_step_ppb: 997_596_133,
        epoch: Dur(7 * Dur::DAY.0),
        bucket_bp_major: 10,
        bucket_bp_alt: 20,
        p_long_bound_ppm: 850_000,
        top_tilt_gain_ppm: 1_000_000,
        venue_sample_max_age: Dur(2 * Dur::MINUTE.0),
        prune_floor: Money(100_000_000),
        min_oi_coverage_ppm: 900_000,
        zone_beyond_widths: 1,
        zone_cluster_percentile_ppm: 800_000,
        zone_min_share_ppm: 20_000,
        zone_view_span_bp: 1_000,
    };

    /// Bucket width (bp) of `symbol`.
    pub fn bucket_bp(&self, symbol: Symbol) -> i64 {
        match symbol {
            Symbol::BTC | Symbol::ETH => self.bucket_bp_major,
            Symbol::SOL | Symbol::XRP | Symbol::BNB => self.bucket_bp_alt,
        }
    }

    /// Refuses values outside their meaning (a decay ≥ 1, a non-5m-multiple epoch, …).
    pub fn validate(&self) -> Result<(), LiqMapError> {
        let five = 5 * Dur::MINUTE.0;
        let checks = [
            (
                (1..1_000_000_000).contains(&self.decay_per_step_ppb),
                "decay in (0, 1)",
            ),
            (
                self.epoch.0 > 0 && self.epoch.0 % five == 0,
                "epoch a positive multiple of 5m",
            ),
            (
                self.bucket_bp_major > 0 && self.bucket_bp_alt > 0,
                "bucket bp > 0",
            ),
            (
                (500_001..1_000_000).contains(&self.p_long_bound_ppm),
                "p_long bound in (0.5, 1)",
            ),
            (self.venue_sample_max_age.0 > 0, "venue sample age > 0"),
            (self.prune_floor.0 >= 0, "prune floor >= 0"),
            (
                (0..=1_000_000).contains(&self.min_oi_coverage_ppm),
                "coverage in [0, 1]",
            ),
            (self.zone_beyond_widths >= 0, "beyond widths >= 0"),
            (
                (0..1_000_000).contains(&self.zone_cluster_percentile_ppm),
                "cluster percentile in [0, 1)",
            ),
            (
                (0..=1_000_000).contains(&self.zone_min_share_ppm),
                "min share in [0, 1]",
            ),
            (self.zone_view_span_bp > 0, "view span > 0"),
        ];
        match checks.iter().find(|(ok, _)| !ok) {
            Some((_, rule)) => Err(LiqMapError::Policy { rule }),
            None => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn leverage_priors_sum_to_one() {
        for tiers in [&MAJOR_TIERS[..], &ALT_TIERS[..]] {
            assert_eq!(tiers.iter().map(|t| t.weight_ppm).sum::<i64>(), 1_000_000);
        }
        assert_eq!(hyperliquid_mmr_ppm(40), 12_500);
        assert!(LiqMapPolicy::INITIAL.validate().is_ok());
    }
}
