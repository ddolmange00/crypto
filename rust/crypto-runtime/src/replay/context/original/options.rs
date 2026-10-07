use super::{Rows, axes, refuse};
use crate::replay::{ReplayError, context::*};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_scenario::{
    cross_venue_ctx::PremiumRow,
    options_ctx::{DvolObservation, GammaSnapshot, validate_dvol_series},
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

type DvolEntry = (Ts, i64, Ts);
type GammaEntry = (Ts, Ts, i64, Option<Px>, Option<Px>);
type PremiumCaptureOwner<'a> = (Symbol, Rows<'a, PremiumRow, (Ts, i64)>);
#[derive(Serialize)]
pub(super) struct CaptureOptions<'a> {
    btc: CaptureCurrency<'a>,
    eth: CaptureCurrency<'a>,
    digest: Option<Digest32>,
}
#[derive(Serialize)]
struct CaptureCurrency<'a> {
    dvol: Rows<'a, DvolObservation, DvolEntry>,
    gamma: Rows<'a, GammaSnapshot, GammaEntry>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct SnapshotOptions {
    btc: SnapshotCurrency,
    eth: SnapshotCurrency,
    digest: Option<Digest32>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SnapshotCurrency {
    dvol: Vec<DvolEntry>,
    gamma: Vec<GammaEntry>,
}
impl<'a> CaptureCurrency<'a> {
    fn capture(c: &'a options_ctx::LoadedCurrency) -> Self {
        Self {
            dvol: Rows {
                rows: &c.dvol,
                project: |r| (r.at, r.close_e8, r.available_at),
            },
            gamma: Rows {
                rows: &c.gamma,
                project: |r| {
                    (
                        r.snapshot_at,
                        r.available_at,
                        r.gex_total_e8,
                        r.call_wall,
                        r.put_wall,
                    )
                },
            },
        }
    }
}
impl<'a> CaptureOptions<'a> {
    pub(super) fn capture(c: &'a OptionsContext) -> Self {
        Self {
            btc: CaptureCurrency::capture(&c.btc),
            eth: CaptureCurrency::capture(&c.eth),
            digest: c.digest,
        }
    }
}
impl SnapshotCurrency {
    fn restore(self, end: Ts) -> Result<options_ctx::LoadedCurrency, ReplayError> {
        let dvol: Vec<_> = self
            .dvol
            .into_iter()
            .map(|(at, close_e8, available_at)| DvolObservation {
                at,
                close_e8,
                available_at,
            })
            .collect();
        let gamma: Vec<_> = self
            .gamma
            .into_iter()
            .map(
                |(snapshot_at, available_at, gex_total_e8, call_wall, put_wall)| GammaSnapshot {
                    snapshot_at,
                    available_at,
                    gex_total_e8,
                    call_wall,
                    put_wall,
                },
            )
            .collect();
        validate_dvol_series(&dvol).map_err(|i| refuse(format!("original DVOL order at {i}")))?;
        if dvol
            .iter()
            .any(|r| r.at != r.available_at || r.available_at > end)
            || gamma
                .iter()
                .any(|r| r.snapshot_at != r.available_at || r.available_at > end)
            || gamma
                .windows(2)
                .any(|p| p[1].snapshot_at <= p[0].snapshot_at)
        {
            return Err(refuse("original options order/receipt/cut"));
        }
        Ok(options_ctx::LoadedCurrency { dvol, gamma })
    }
}
impl SnapshotOptions {
    pub(super) fn restore(
        self,
        switches: ContextSwitches,
        end: Ts,
    ) -> Result<OptionsContext, ReplayError> {
        let btc = self.btc.restore(end)?;
        let eth = self.eth.restore(end)?;
        if self.digest.is_some() != switches.options_context
            || (!switches.options_context
                && (!btc.dvol.is_empty()
                    || !btc.gamma.is_empty()
                    || !eth.dvol.is_empty()
                    || !eth.gamma.is_empty()))
            || self
                .digest
                .is_some_and(|d| options_ctx::compute_digest(&btc, &eth).ok() != Some(d))
        {
            return Err(refuse("original options switch/digest"));
        }
        Ok(OptionsContext {
            btc,
            eth,
            digest: self.digest,
        })
    }
}
#[derive(Serialize)]
pub(super) struct CaptureCross<'a> {
    rows: Vec<PremiumCaptureOwner<'a>>,
    digest: Option<Digest32>,
    oi_aggregate: Option<axes::CaptureOi<'a>>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct SnapshotCross {
    rows: Vec<(Symbol, Vec<(Ts, i64)>)>,
    digest: Option<Digest32>,
    oi_aggregate: Option<axes::SnapshotOi>,
}
impl<'a> CaptureCross<'a> {
    pub(super) fn capture(c: &'a CrossVenueContext) -> Self {
        Self {
            rows: c
                .rows
                .iter()
                .map(|(s, rows)| {
                    (
                        *s,
                        Rows {
                            rows,
                            project: |r| (r.at, r.premium_vs_perp_pct_e8),
                        },
                    )
                })
                .collect(),
            digest: c.digest,
            oi_aggregate: c.oi_aggregate.as_ref().map(axes::capture_oi),
        }
    }
}
impl SnapshotCross {
    pub(super) fn restore(
        self,
        switches: ContextSwitches,
        end: Ts,
        symbols: &[Symbol],
    ) -> Result<CrossVenueContext, ReplayError> {
        if self.digest.is_some() != switches.cross_venue_context
            || self.oi_aggregate.is_some() != switches.oi_aggregate
        {
            return Err(refuse("original cross venue switches"));
        }
        let mut rows = BTreeMap::new();
        for (symbol, saved) in self.rows {
            let series: Vec<_> = saved
                .into_iter()
                .map(|(at, premium_vs_perp_pct_e8)| PremiumRow {
                    at,
                    premium_vs_perp_pct_e8,
                })
                .collect();
            crypto_scenario::cross_venue_ctx::validate_premium_series(&series)
                .map_err(|i| refuse(format!("premium order at {i}")))?;
            if series.iter().any(|r| r.at > end) || rows.insert(symbol, series).is_some() {
                return Err(refuse("original premium symbol/cut"));
            }
        }
        let expected = if switches.cross_venue_context {
            CORE_SYMBOLS.to_vec()
        } else {
            Vec::new()
        };
        if rows.keys().copied().collect::<Vec<_>>() != expected
            || self
                .digest
                .is_some_and(|d| cross_venue_ctx::compute_digest(&rows).ok() != Some(d))
        {
            return Err(refuse("original premium membership/digest"));
        }
        let oi_aggregate = self
            .oi_aggregate
            .map(|s| axes::restore_oi(s, end, symbols))
            .transpose()?;
        Ok(CrossVenueContext {
            rows,
            digest: self.digest,
            oi_aggregate,
        })
    }
}
