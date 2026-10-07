//! US macro risk regime from daily first releases (PLAN I38-c C90-19; STRATEGY §21-2 "미 거시·지수 = 컨텍스트 축,
//! 방향 신호 아님" · §18-0 8 vintage · §18-1 "SPY/QQQ·DXY·VIX 반응"). Pure, integer arithmetic only (values × 1e8).
//!
//! **Inputs** (runtime-loaded, `crypto_etl.macro_daily`): S&P 500 close, Cboe VIX close, 10-year Treasury yield
//! (percent) and the nominal broad dollar index; each observation carries the instant it became readable. Only
//! observations with `available_at ≤ at` are read (I1); a series whose newest readable observation is older than its
//! `max_age` (or too short for its window, or a change window crossing an index splice) makes the regime UNKNOWN — `None`, never a laundered NEUTRAL (I13).
//!
//! **Rules** (every constant `# unverified initial`; sources are the rule *forms*, not the cut-offs):
//! - trend: close ≥ its 200-observation mean (the 200-day moving-average rule, Brock · Lakonishok · LeBaron 1992,
//!   J. Finance 47(5); Faber 2007, J. Wealth Management — 10-month average).
//! - fear: VIX ≥ 30 = stress, VIX < 20 = calm (the conventional VIX bands, Whaley 2000 "The Investor Fear Gauge",
//!   J. Portfolio Management 26(3); Whaley 2009 "Understanding the VIX", JPM 35(3)).
//! - dollar stress: broad dollar +2 % over 20 observations (a stronger dollar tightens global financial conditions:
//!   Bruno · Shin 2015, J. Monetary Economics 71; Avdjiev · Bruno · Koch · Shin 2019, IMF Economic Review 67).
//! - rates stress: 10-year yield +50 bp over 20 observations (rapid long-rate repricing, e.g. the 2013 taper tantrum
//!   ≈ +100 bp May–Sep 2013).
//!
//! **Label**: RISK_OFF ⇔ VIX ≥ high ∨ (below trend ∧ VIX ≥ low) ∨ (dollar stress ∧ rates stress); RISK_ON ⇔ not
//! RISK_OFF ∧ VIX < low ∧ at/above trend ∧ no stress; NEUTRAL otherwise (a measured result, all four series known).
use crypto_domain::num::{Dur, Ts};

/// FRED series of the regime.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum MacroSeriesKind {
    Sp500,
    Vix,
    Ust10y,
    BroadDollar,
}

impl MacroSeriesKind {
    pub const ALL: [MacroSeriesKind; 4] = [Self::Sp500, Self::Vix, Self::Ust10y, Self::BroadDollar];

    /// FRED id (daily artifact `id`).
    pub const fn code(self) -> &'static str {
        match self {
            Self::Sp500 => "SP500",
            Self::Vix => "VIXCLS",
            Self::Ust10y => "DGS10",
            Self::BroadDollar => "DTWEXBGS",
        }
    }

    pub fn parse(code: &str) -> Option<MacroSeriesKind> {
        Self::ALL.into_iter().find(|kind| kind.code() == code)
    }
}

/// One daily first-release observation.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DailyObservation {
    /// Observation day (00:00 UTC of its civil date).
    pub day: Ts,
    /// Value × 1e8 (percent × 1e8 for the yield).
    pub value: i64,
    pub available_at: Ts,
    /// Index definition the value belongs to (the broad dollar is DTWEXB before its splice to DTWEXBGS, 0 → 1); a
    /// change is computed only between observations of one segment.
    pub segment: u8,
}

/// The four series, each ascending by day with non-decreasing `available_at` ([`validate_series`]).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MacroDailySet {
    pub sp500: Vec<DailyObservation>,
    pub vix: Vec<DailyObservation>,
    pub ust10y: Vec<DailyObservation>,
    pub dollar: Vec<DailyObservation>,
}

/// Regime constants (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RegimePolicy {
    pub trend_window: usize,
    pub vix_high: i64,
    pub vix_low: i64,
    pub change_window: usize,
    pub dollar_stress_bp: i64,
    pub rates_stress_bp: i64,
    /// Newest readable observation at most this old (daily series; covers a weekend + a holiday + the lag).
    pub max_age: Dur,
    /// Same for the weekly-published broad dollar (H.10 on Mondays).
    pub dollar_max_age: Dur,
}

impl RegimePolicy {
    /// `# unverified initial` (module docs).
    pub const INITIAL: RegimePolicy = RegimePolicy {
        trend_window: 200,
        vix_high: 30 * 100_000_000,
        vix_low: 20 * 100_000_000,
        change_window: 20,
        dollar_stress_bp: 200,
        rates_stress_bp: 50,
        max_age: Dur(7 * Dur::DAY.0),
        dollar_max_age: Dur(14 * Dur::DAY.0),
    };
}

/// Risk regime label.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum RiskRegime {
    RiskOn,
    Neutral,
    RiskOff,
}

/// The regime at a decision, with the readings it came from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MacroRegime {
    pub risk: RiskRegime,
    pub above_trend: bool,
    pub vix: i64,
    pub dollar_change_bp: i64,
    pub rates_change_bp: i64,
    pub dollar_stress: bool,
    pub rates_stress: bool,
    /// Latest `available_at` among the observations read.
    pub available_at: Ts,
}

/// Index of the first observation breaking day order or `available_at` monotonicity.
pub fn validate_series(series: &[DailyObservation]) -> Result<(), usize> {
    for index in 1..series.len() {
        let (a, b) = (&series[index - 1], &series[index]);
        if b.day <= a.day || b.available_at < a.available_at {
            return Err(index);
        }
    }
    Ok(())
}

/// Prefix with both receipt and observation day at/before `at`; empty or stale means UNKNOWN.
fn readable(series: &[DailyObservation], at: Ts, max_age: Dur) -> Option<&[DailyObservation]> {
    let end = series.partition_point(|o| o.available_at <= at && o.day <= at);
    let prefix = &series[..end];
    let last = prefix.last()?;
    let age = at.0.checked_sub(last.day.0)?;
    (age <= max_age.0).then_some(prefix)
}

/// `(last, mean of the last n)`; `None` with fewer than `n` observations.
fn last_and_mean(prefix: &[DailyObservation], n: usize) -> Option<(i64, i64)> {
    if n == 0 || prefix.len() < n {
        return None;
    }
    let tail = &prefix[prefix.len() - n..];
    let sum: i128 = tail.iter().map(|o| i128::from(o.value)).sum();
    let mean = i64::try_from(sum / i128::try_from(n).ok()?).ok()?;
    Some((tail[n - 1].value, mean))
}

/// `(last, value n back)`; `None` with fewer than `n + 1` observations or across a segment splice.
fn change(prefix: &[DailyObservation], n: usize) -> Option<(i64, i64)> {
    let len = prefix.len();
    if len <= n {
        return None;
    }
    let (last, back) = (&prefix[len - 1], &prefix[len - 1 - n]);
    (last.segment == back.segment).then_some((last.value, back.value))
}

fn latest_available(prefixes: &[&[DailyObservation]]) -> Ts {
    Ts(prefixes
        .iter()
        .filter_map(|p| p.last().map(|o| o.available_at.0))
        .max()
        .unwrap_or(0))
}

/// The regime at `at` (module docs); `None` = UNKNOWN.
pub fn evaluate_macro_regime(
    set: &MacroDailySet,
    at: Ts,
    policy: &RegimePolicy,
) -> Option<MacroRegime> {
    let sp = readable(&set.sp500, at, policy.max_age)?;
    let vix = readable(&set.vix, at, policy.max_age)?;
    let rates = readable(&set.ust10y, at, policy.max_age)?;
    let dollar = readable(&set.dollar, at, policy.dollar_max_age)?;
    let (close, mean) = last_and_mean(sp, policy.trend_window)?;
    let vix_last = vix.last()?.value;
    let (d_last, d_back) = change(dollar, policy.change_window)?;
    let (r_last, r_back) = change(rates, policy.change_window)?;
    if d_back <= 0 {
        return None;
    }
    let dollar_change_bp =
        i64::try_from(i128::from(d_last - d_back) * 10_000 / i128::from(d_back)).ok()?;
    // percent × 1e8 → basis points: 1 % = 100 bp, so bp = Δ × 100 / 1e8.
    let rates_change_bp = (r_last - r_back) / 1_000_000;
    let above_trend = close >= mean;
    let dollar_stress = dollar_change_bp >= policy.dollar_stress_bp;
    let rates_stress = rates_change_bp >= policy.rates_stress_bp;
    let risk_off = vix_last >= policy.vix_high
        || (!above_trend && vix_last >= policy.vix_low)
        || (dollar_stress && rates_stress);
    let risk_on =
        !risk_off && vix_last < policy.vix_low && above_trend && !dollar_stress && !rates_stress;
    let risk = match (risk_off, risk_on) {
        (true, _) => RiskRegime::RiskOff,
        (false, true) => RiskRegime::RiskOn,
        (false, false) => RiskRegime::Neutral,
    };
    Some(MacroRegime {
        risk,
        above_trend,
        vix: vix_last,
        dollar_change_bp,
        rates_change_bp,
        dollar_stress,
        rates_stress,
        available_at: latest_available(&[sp, vix, rates, dollar]),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const E8: i64 = 100_000_000;
    const DAY: i64 = 86_400_000_000;

    fn series(values: &[i64], lag_days: i64) -> Vec<DailyObservation> {
        values
            .iter()
            .enumerate()
            .map(|(i, v)| {
                let day = i64::try_from(i).unwrap() * DAY;
                DailyObservation {
                    day: Ts(day),
                    value: *v,
                    available_at: Ts(day + lag_days * DAY),
                    segment: 0,
                }
            })
            .collect()
    }

    fn set(vix: i64, sp_last: i64, dollar_last: i64, rates_last: i64) -> MacroDailySet {
        let mut sp = vec![100 * E8; 250];
        sp[249] = sp_last;
        let mut dollar = vec![100 * E8; 250];
        dollar[249] = dollar_last;
        let mut rates = vec![4 * E8; 250];
        rates[249] = rates_last;
        MacroDailySet {
            sp500: series(&sp, 1),
            vix: series(&[vix; 250], 0),
            ust10y: series(&rates, 1),
            dollar: series(&dollar, 7),
        }
    }

    #[test]
    fn labels_follow_the_rules() {
        let policy = RegimePolicy::INITIAL;
        let at = Ts(256 * DAY);
        let label = |s: &MacroDailySet| evaluate_macro_regime(s, at, &policy).map(|r| r.risk);
        assert_eq!(
            label(&set(15 * E8, 101 * E8, 100 * E8, 4 * E8)),
            Some(RiskRegime::RiskOn)
        );
        assert_eq!(
            label(&set(25 * E8, 101 * E8, 100 * E8, 4 * E8)),
            Some(RiskRegime::Neutral)
        );
        assert_eq!(
            label(&set(25 * E8, 99 * E8, 100 * E8, 4 * E8)),
            Some(RiskRegime::RiskOff)
        );
        assert_eq!(
            label(&set(31 * E8, 101 * E8, 100 * E8, 4 * E8)),
            Some(RiskRegime::RiskOff)
        );
        assert_eq!(
            label(&set(15 * E8, 101 * E8, 102 * E8, 4 * E8)),
            Some(RiskRegime::Neutral)
        );
        assert_eq!(
            label(&set(15 * E8, 101 * E8, 102 * E8, 45 * E8 / 10)),
            Some(RiskRegime::RiskOff)
        );
    }

    #[test]
    fn a_value_not_yet_available_is_not_read_and_stale_series_are_unknown() {
        let policy = RegimePolicy::INITIAL;
        let spiked = set(15 * E8, 101 * E8, 100 * E8, 4 * E8);
        let mut later = spiked.clone();
        later.vix[249].value = 45 * E8;
        let at = Ts(249 * DAY - 1);
        assert_eq!(
            evaluate_macro_regime(&spiked, at, &policy),
            evaluate_macro_regime(&later, at, &policy)
        );
        assert!(evaluate_macro_regime(&spiked, Ts(270 * DAY), &policy).is_none());
        assert_eq!(validate_series(&spiked.vix), Ok(()));
    }

    #[test]
    fn a_future_observation_day_cannot_enter_a_readable_prefix() {
        let policy = RegimePolicy::INITIAL;
        let at = Ts(256 * DAY);
        let original = set(15 * E8, 101 * E8, 100 * E8, 4 * E8);
        let expected = evaluate_macro_regime(&original, at, &policy);
        assert_eq!(
            expected.map(|reading| reading.risk),
            Some(RiskRegime::RiskOn)
        );
        let future = DailyObservation {
            day: Ts(257 * DAY),
            value: 45 * E8,
            available_at: at,
            segment: 0,
        };
        let mut appended = original;
        appended.vix.push(future);
        assert_eq!(validate_series(&appended.vix), Ok(()));
        assert_eq!(evaluate_macro_regime(&appended, at, &policy), expected);
        appended.vix = vec![future];
        assert!(evaluate_macro_regime(&appended, at, &policy).is_none());
    }

    #[test]
    fn an_observation_age_outside_i64_is_unknown() {
        let old = [DailyObservation {
            day: Ts(-DAY),
            value: 15 * E8,
            available_at: Ts(0),
            segment: 0,
        }];
        assert!(readable(&old, Ts(i64::MAX), Dur(i64::MAX)).is_none());
    }

    #[test]
    fn a_change_window_across_the_dollar_splice_is_unknown() {
        let policy = RegimePolicy::INITIAL;
        let at = Ts(256 * DAY);
        let mut spliced = set(15 * E8, 101 * E8, 100 * E8, 4 * E8);
        for obs in spliced.dollar.iter_mut().skip(240) {
            obs.segment = 1;
        }
        assert!(evaluate_macro_regime(&spliced, at, &policy).is_none());
        for obs in spliced.dollar.iter_mut().skip(220) {
            obs.segment = 1;
        }
        assert!(evaluate_macro_regime(&spliced, at, &policy).is_some());
    }
}
