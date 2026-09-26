//! One sTF lane of the level state machine over the map (`super` module docs "Driving order"):
//! the LSM book, the view set in force, the 1m rows and the close (map at the close + LSM close
//! rows). `lsm dump` drives one lane; the scenario replay drives the 1H and 4H lanes side by side.
use crypto_domain::bar::{Bar, BarRef, BarRefFields};
use crypto_domain::level::LevelEvent;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LevelTrack, LsmBook, LsmContext, RangeSource, StfClose};
use crypto_map::policy::LsmPolicy;
use crypto_map::views::ViewSet;

use super::LsmRunSettings;
use super::lines;
use crate::dump::DumpError;
use crate::dump::book::BarBook;
use crate::dump::map_close::{
    CloseRequest, FactsSource, MapClose, compute_map_close, find_stf_bar,
};

/// One sTF's level state machine driven over the map (module docs "Driving order"): the LSM book
/// and the view set in force. `lsm dump` drives one lane; the scenario replay drives the 1H and 4H
/// lanes of a symbol side by side on one producer replay.
pub struct LsmLane {
    pub lsm: LsmBook,
    /// View set of the last applied close (the revision in force).
    pub views: Option<ViewSet>,
}

/// What one sTF close did to a lane.
pub struct LaneClose<'b> {
    /// The FINALIZED sTF bar closing at the close (`None` = GAPPED or missing).
    pub stf_bar: Option<&'b Bar>,
    /// The map built at the close when the LSM applied it (commit it with [`LsmLane::commit`]).
    pub map: Option<MapClose>,
    pub events: Vec<LevelEvent>,
    /// Final states of the tracks the close expired (`LsmCloseStep::expired`).
    pub expired: Vec<LevelTrack>,
    /// Why the close has no map (the error line text).
    pub error: Option<String>,
    /// LSM refusals of the close (module decision).
    pub refusals: Vec<String>,
}

impl LsmLane {
    pub fn create(symbol: Symbol, stf: Tf) -> Result<LsmLane, DumpError> {
        Ok(LsmLane {
            lsm: LsmBook::create(symbol, stf).map_err(lines::refuse_lsm)?,
            views: None,
        })
    }

    /// One confirmed 1m bar against the view set in force (none before the first applied close);
    /// an LSM refusal is its text.
    pub fn apply_minute(
        &mut self,
        bar: &Bar,
        tick: Px,
        policy: &LsmPolicy,
    ) -> Result<Vec<LevelEvent>, String> {
        let Some(views) = &self.views else {
            return Ok(Vec::new());
        };
        let available_at = bar.close_time().map_err(|error| error.to_string())?;
        let ctx = LsmContext { tick, available_at };
        self.lsm
            .apply_intrabar_bar(views, bar, &ctx, policy)
            .map_err(|error| format!("1m {}: {error}", bar.open_time.0))
    }

    /// One sTF close of `settings.map.stf` (module docs): the map at `close` over the fixed history
    /// with the producer facts of `facts`, then the LSM close rows. `fed` = a 1m bar of this sTF
    /// bar went through [`LsmLane::apply_minute`].
    pub fn apply_close<'b>(
        &mut self,
        book: &'b BarBook,
        settings: &LsmRunSettings<'_>,
        (close, fed): (Ts, bool),
        facts: &mut FactsSource<'_, '_>,
    ) -> Result<LaneClose<'b>, DumpError> {
        let map = &settings.map;
        let stf_bar = find_stf_bar(book, map.stf, close).map_err(lines::refuse_map)?;
        let role_uncertain = self.lsm.read_role_uncertain_views();
        let request = CloseRequest {
            decision_at: close,
            history_start: settings.history_start,
            role_uncertain: &role_uncertain,
        };
        let computed = compute_map_close(book, map, &request, stf_bar, facts);
        let ctx = LsmContext {
            tick: map.tick,
            available_at: close,
        };
        let mut out = LaneClose {
            stf_bar,
            map: None,
            events: Vec::new(),
            expired: Vec::new(),
            error: None,
            refusals: Vec::new(),
        };
        match (stf_bar, computed) {
            (Some(bar), Ok(map_close)) => {
                let range_source = if fed {
                    RangeSource::Intrabar
                } else {
                    RangeSource::StfBar
                };
                let step = StfClose::Closed { bar, range_source };
                let views = Some(&map_close.card.views);
                match self.lsm.apply_stf_close(step, views, &ctx, settings.lsm) {
                    Ok(step) => {
                        out.events = step.events;
                        out.expired = step.expired;
                        out.map = Some(map_close);
                    }
                    Err(refusal) => out.refusals.push(format!("close: {refusal}")),
                }
            }
            (None, computed) => {
                let bar_ref = BarRef::try_from(BarRefFields {
                    symbol: map.symbol,
                    tf: map.stf,
                    open_time: map.stf.bar_open(Ts(close.0 - 1))?,
                    close_time: close,
                })?;
                let step = StfClose::Gapped { bar_ref };
                match self.lsm.apply_stf_close(step, None, &ctx, settings.lsm) {
                    Ok(step) => {
                        out.events = step.events;
                        out.expired = step.expired;
                    }
                    Err(refusal) => out.refusals.push(format!("close: {refusal}")),
                }
                out.error = computed.err().map(|e| e.to_string());
            }
            (Some(_), Err(map_error)) => out.error = Some(map_error.to_string()),
        }
        Ok(out)
    }

    /// The applied close's view set becomes the revision in force.
    pub fn commit(&mut self, map: MapClose) {
        self.views = Some(map.card.views);
    }
}
