//! Mutable cost, sweep, outcome and evidence memory at a completed cut. Immutable history and
//! context artifacts still require enclosing recovery authentication; this DTO grants no authority.
use super::*;
use crate::replay::context::live_funding::{FundingTail, FundingTailSnapshot};
use crate::replay::context::live_liquidation::{LiquidationTail, LiquidationTailSnapshot};
use crate::replay::context::live_positioning::{PositioningTail, PositioningTailSnapshot};
use crate::replay::context::live_trades::{TradeTail, TradeTailSnapshot};
use crate::replay::inputs::{FiveMinuteBarsSnapshot, SweepBookSnapshot};
use crate::replay::outcome::OutcomeTrackerSnapshot;
use crypto_domain::bar::{BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::canonical_digest;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Side;
use crypto_map::liquidation::{LiqRunnerSnapshot, PreparedLiqMapSnapshot};
use crypto_scenario::evidence::EvidenceProvider;
use crypto_scenario::evidence::{EvidenceRecord, EvidenceRecordSnapshot};
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.DriverAuxSnapshot.v6";
mod bounds;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementProvidersSnapshot {
    pub stf: Tf,
    pub assessed_at: Ts,
    pub records: Vec<EvidenceRecordSnapshot>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DriverAuxSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub venue: Venue,
    pub symbol: Symbol,
    pub tick: Px,
    pub stfs: Vec<Tf>,
    pub config_hash: Digest32,
    pub btc_input_digest: Digest32,
    pub live_funding: FundingTailSnapshot,
    pub live_positioning: PositioningTailSnapshot,
    pub live_liquidation: LiquidationTailSnapshot,
    pub live_trades: TradeTailSnapshot,
    pub sweeps: SweepBookSnapshot,
    /// Native physical append order, including admitted revisions.
    pub recent: Vec<BarFields>,
    pub five: FiveMinuteBarsSnapshot,
    pub outcomes: OutcomeTrackerSnapshot,
    pub btc_out: Vec<BtcZoneState>,
    pub last_px: Option<Px>,
    pub last_data: Option<Ts>,
    pub counts: WindowCounts,
    pub record_fresh: bool,
    pub fresh: Vec<LevelEvent>,
    pub liquidation: Option<LiqRunnerSnapshot>,
    pub management_providers: Vec<ManagementProvidersSnapshot>,
    pub evaluated_context: Option<evaluated_context::snapshot::EvaluatedContextSnapshot>,
}

pub(crate) struct PreparedAux {
    live_funding: FundingTail,
    live_positioning: PositioningTail,
    live_liquidation: LiquidationTail,
    live_trades: TradeTail,
    sweeps: SweepBook,
    recent: Vec<Bar>,
    five: FiveMinuteBars,
    outcomes: OutcomeTracker,
    btc_out: Vec<BtcZoneState>,
    last_px: Option<Px>,
    last_data: Option<Ts>,
    counts: WindowCounts,
    fresh: Vec<LevelEvent>,
    liquidation: Option<PreparedLiqMapSnapshot>,
    management_providers: BTreeMap<Tf, (Ts, Vec<EvidenceRecord>)>,
    evaluated_context: Option<evaluated_context::EvaluatedContext>,
}

fn refuse(error: impl std::fmt::Display) -> DumpError {
    DumpError::History(format!("driver auxiliary snapshot: {error}"))
}
fn require(ok: bool, rule: &'static str) -> Result<(), DumpError> {
    if ok { Ok(()) } else { Err(refuse(rule)) }
}

impl ScenarioDriver<'_> {
    pub fn capture_aux_snapshot(&self, at: Ts) -> Result<DriverAuxSnapshot, DumpError> {
        if let Some(context) = &self.evaluated_context {
            context.validate_time(at)?;
        }
        require(
            self.last_data.is_none_or(|t| t <= at)
                && self.fresh.iter().all(|e| e.available_at <= at)
                && self.btc_out.iter().all(|e| e.available_at <= at)
                && self.management_providers.values().all(|(t, _)| *t <= at),
            "future mutable input",
        )?;
        Ok(DriverAuxSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            venue: self.settings.venue,
            symbol: self.settings.symbol,
            tick: self.settings.tick,
            stfs: self.settings.stfs.to_vec(),
            config_hash: self.settings.config_hash,
            btc_input_digest: canonical_digest("crypto.v3.DriverBtcInput.v1", &self.btc_in)?,
            live_funding: self.live_funding.capture_snapshot(at).map_err(refuse)?,
            live_positioning: self.live_positioning.capture_snapshot(at).map_err(refuse)?,
            live_liquidation: self.live_liquidation.capture_snapshot(at).map_err(refuse)?,
            live_trades: self.live_trades.capture_snapshot(at).map_err(refuse)?,
            sweeps: self.sweeps.capture_snapshot(),
            recent: self.recent.iter().cloned().map(Bar::into_fields).collect(),
            five: self.five.capture_snapshot_checked(at)?,
            outcomes: self.outcomes.capture_snapshot_checked(at).map_err(refuse)?,
            btc_out: self.btc_out.clone(),
            last_px: self.last_px,
            last_data: self.last_data,
            counts: self.counts.clone(),
            record_fresh: self.record_fresh,
            fresh: self.fresh.clone(),
            liquidation: self
                .liq
                .as_ref()
                .map(|l| l.capture_snapshot_checked(at))
                .transpose()
                .map_err(refuse)?,
            management_providers: self
                .management_providers
                .iter()
                .map(|(stf, (at, rows))| ManagementProvidersSnapshot {
                    stf: *stf,
                    assessed_at: *at,
                    records: rows.iter().map(EvidenceRecordSnapshot::capture).collect(),
                })
                .collect(),
            evaluated_context: self.evaluated_context.as_ref().map(Into::into),
        })
    }

    pub fn restore_aux_snapshot_checked(
        &mut self,
        saved: DriverAuxSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), DumpError> {
        let prepared = self.prepare_aux_snapshot(saved, at, limits)?;
        self.apply_aux_snapshot(prepared);
        Ok(())
    }

    pub(crate) fn prepare_aux_snapshot(
        &self,
        s: DriverAuxSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedAux, DumpError> {
        let (entries, bytes) = s.allocation_size()?;
        require(
            entries <= limits.max_entries && bytes <= limits.max_string_bytes,
            "aggregate auxiliary allocation bound exceeded",
        )?;
        require(
            s.schema == SCHEMA
                && s.captured_at == at
                && s.venue == self.settings.venue
                && s.symbol == self.settings.symbol
                && s.tick == self.settings.tick
                && s.stfs == self.settings.stfs
                && s.config_hash == self.settings.config_hash
                && s.btc_input_digest
                    == canonical_digest("crypto.v3.DriverBtcInput.v1", &self.btc_in)?
                && s.record_fresh == self.record_fresh,
            "schema/identity/cut/immutable BTC input differs",
        )?;
        require(
            s.recent.len() <= RECENT_MINUTES
                && [
                    s.recent.len(),
                    s.btc_out.len(),
                    s.fresh.len(),
                    s.management_providers.len(),
                ]
                .iter()
                .all(|n| *n <= limits.max_entries)
                && s.schema.len() <= limits.max_string_bytes
                && s.counts.symbol.len() <= limits.max_string_bytes
                && s.last_px.is_none_or(|p| p.0 > 0),
            "allocation or last price invalid",
        )?;
        let live_funding = FundingTail::restore_snapshot_checked(
            s.live_funding,
            self.settings.context,
            self.settings.symbol,
            at,
            limits,
        )
        .map_err(refuse)?;
        let recent = self.restore_recent(s.recent, s.last_data, at)?;
        let live_positioning = PositioningTail::restore_snapshot_checked(
            s.live_positioning,
            self.settings.context,
            self.settings.symbol,
            at,
            limits,
        )
        .map_err(refuse)?;
        let live_liquidation = LiquidationTail::restore_snapshot_checked(
            s.live_liquidation,
            self.settings.symbol,
            at,
            limits,
        )
        .map_err(refuse)?;
        let native_inputs = live_liquidation.inputs();
        let live_trades = TradeTail::restore_snapshot_checked(
            s.live_trades,
            self.settings.context,
            self.settings.symbol,
            at,
            limits,
        )
        .map_err(refuse)?;
        self.validate_liquidation_inputs(&native_inputs)?;
        let sweeps = SweepBook::restore_snapshot_checked(s.sweeps, self.settings.stfs, limits)?;
        let five = FiveMinuteBars::restore_snapshot_checked(
            s.five,
            self.settings.venue,
            self.settings.symbol,
            at,
            limits,
        )?;
        require(
            s.outcomes
                .cards
                .iter()
                .all(|c| self.settings.stfs.contains(&c.line.stf)),
            "outcome timeframe differs",
        )?;
        let outcomes = OutcomeTracker::restore_snapshot_checked(s.outcomes, s.symbol, at, limits)
            .map_err(refuse)?;
        require(
            (s.symbol == Symbol::BTC || s.btc_out.is_empty())
                && s.btc_out
                    .iter()
                    .all(|b| self.settings.stfs.contains(&b.stf) && b.available_at <= at)
                && (s.record_fresh || s.fresh.is_empty())
                && s.fresh.iter().all(|e| {
                    self.settings.stfs.contains(&e.stf)
                        && e.bar_ref.symbol == s.symbol
                        && e.bar_ref.close_time <= e.available_at
                        && e.available_at <= at
                }),
            "foreign/future pending BTC or level event",
        )?;
        let management_providers = self.restore_providers(s.management_providers, at, limits)?;
        require(
            s.evaluated_context.is_none() || s.counts.steps > 0,
            "evaluated context without an applied book attempt",
        )?;
        let evaluated_context = s
            .evaluated_context
            .map(|context| {
                self.restore_evaluated_context(context, at, s.liquidation.as_ref(), &native_inputs)
            })
            .transpose()?;
        let liquidation = match (self.liq.as_ref(), s.liquidation) {
            (None, None) => None,
            (Some(owner), Some(saved)) => {
                live_liquidation
                    .validate_retention(saved.next_start)
                    .map_err(refuse)?;
                Some(
                    owner
                        .prepare_snapshot_with_inputs(saved, at, limits, &native_inputs)
                        .map_err(refuse)?,
                )
            }
            _ => return Err(refuse("liquidation owner presence differs")),
        };
        Ok(PreparedAux {
            live_funding,
            live_positioning,
            live_liquidation,
            live_trades,
            sweeps,
            recent,
            five,
            outcomes,
            btc_out: s.btc_out,
            last_px: s.last_px,
            last_data: s.last_data,
            counts: s.counts,
            fresh: s.fresh,
            liquidation,
            management_providers,
            evaluated_context,
        })
    }

    fn restore_recent(
        &self,
        fields: Vec<BarFields>,
        last_data: Option<Ts>,
        at: Ts,
    ) -> Result<Vec<Bar>, DumpError> {
        let source = SeriesId {
            venue: self.settings.venue,
            symbol: self.settings.symbol,
            origin: SeriesOrigin::Native,
        };
        let mut recent = Vec::with_capacity(fields.len());
        for fields in fields {
            let bar = Bar::try_from(fields)?;
            require(
                bar.series_id == source
                    && bar.tf == Tf::M1
                    && bar.finalized
                    && bar.close_time()? <= at,
                "foreign/unfinalized/future recent minute",
            )?;
            recent.push(bar);
        }
        require(
            recent.last().map(Bar::close_time).transpose()? == last_data,
            "last admitted minute differs",
        )?;
        Ok(recent)
    }

    fn restore_providers(
        &self,
        saved: Vec<ManagementProvidersSnapshot>,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<BTreeMap<Tf, (Ts, Vec<EvidenceRecord>)>, DumpError> {
        let mut out = BTreeMap::new();
        let mut previous = None;
        for row in saved {
            require(
                self.settings.stfs.contains(&row.stf)
                    && previous.is_none_or(|tf| tf < row.stf)
                    && row.assessed_at <= at
                    && row.records.len() <= limits.max_entries,
                "management provider timeframe/order/time/allocation differs",
            )?;
            let expected: Vec<_> = if self.settings.switches.providers {
                [Side::Long, Side::Short]
                    .into_iter()
                    .flat_map(|side| {
                        [
                            EvidenceProvider::Rf3,
                            EvidenceProvider::Rf4,
                            EvidenceProvider::Rf6,
                        ]
                        .into_iter()
                        .map(move |provider| (side, provider))
                    })
                    .collect()
            } else {
                Vec::new()
            };
            require(
                row.records
                    .iter()
                    .map(|r| (r.card_side, r.provider))
                    .eq(expected),
                "management provider coverage/order differs",
            )?;
            previous = Some(row.stf);
            let records = row
                .records
                .into_iter()
                .map(|r| r.restore_checked(row.assessed_at, limits))
                .collect::<Result<_, _>>()
                .map_err(refuse)?;
            out.insert(row.stf, (row.assessed_at, records));
        }
        Ok(out)
    }

    pub(crate) fn apply_aux_snapshot(&mut self, s: PreparedAux) {
        self.live_funding = s.live_funding;
        self.live_positioning = s.live_positioning;
        self.live_liquidation = s.live_liquidation;
        self.live_trades = s.live_trades;
        self.sweeps = s.sweeps;
        self.recent = s.recent;
        self.five = s.five;
        self.outcomes = s.outcomes;
        self.btc_out = s.btc_out;
        self.last_px = s.last_px;
        self.last_data = s.last_data;
        self.counts = s.counts;
        self.fresh = s.fresh;
        self.management_providers = s.management_providers;
        self.evaluated_context = s.evaluated_context;
        if let (Some(owner), Some(saved)) = (self.liq.as_mut(), s.liquidation) {
            owner.apply_snapshot(saved);
        }
    }
}
