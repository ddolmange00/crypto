//! Bounded owner identity from the actual original seed, never the growing whole lake seal.
use super::{ResidentSourceIdentity, refuse};
use crate::dump::book::BarBook;
use crate::dump::map_close::{MapSettings, compute_m15_history_start, compute_warm_up_months};
use crate::dump::{DumpSource, LakeMonths};
use crate::replay::context::ContextSeries;
use crate::replay::kernel_run::KernelRunSpec;
use crate::replay::manifest::RunWindow;
use crate::replay::{ReplayError, load_window_context};
use crypto_domain::num::Ts;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;
use std::collections::BTreeMap;

mod artifact;

/// The original seed can be supplied by an existing owner or loaded read-only from the guarded
/// lake. Its normalized original owners can be pinned in one authenticated Arrow/ZSTD artifact.
pub struct ResidentSeed {
    pub books: BTreeMap<Symbol, BarBook>,
    pub contexts: BTreeMap<Symbol, ContextSeries>,
    pub history_starts: BTreeMap<Symbol, Ts>,
}

pub(super) fn validate_spec(spec: &KernelRunSpec) -> Result<(), ReplayError> {
    if spec.venue != Venue::BinanceUm
        || spec.symbols.as_slice() != CORE_SYMBOLS
        || spec.from_us != spec.to_us
        || !Tf::M1.is_bar_open(Ts(spec.from_us))?
        || spec.stfs.is_empty()
        || spec.clear_at.is_some()
        || spec.injection.is_some()
        || !spec.faults.reducer_panics.is_empty()
    {
        return Err(refuse(
            "expected CORE5 original seed grid, no fixture command or injection",
        ));
    }
    Ok(())
}

impl ResidentSeed {
    pub fn load(spec: &KernelRunSpec, starts: BTreeMap<Symbol, Ts>) -> Result<Self, ReplayError> {
        validate_spec(spec)?;
        validate_starts(&starts, Ts(spec.from_us))?;
        let guard = HoldoutLedger::load(&spec.ledger)?;
        // Validate every requested symbol range before opening any source.
        for symbol in CORE_SYMBOLS {
            guard.validate_read(symbol, starts[&symbol].0, spec.from_us)?;
        }
        let mut books = BTreeMap::new();
        let mut contexts = BTreeMap::new();
        for symbol in CORE_SYMBOLS {
            let start = starts[&symbol];
            let source = DumpSource {
                venue: spec.venue,
                symbol,
                lake_root: spec.lake_root.clone(),
                ledger: spec.ledger.clone(),
                from_us: start.0,
                to_us: spec.from_us,
            };
            let lake = LakeMonths::open(&source, &guard)?;
            // A 15m lane (D-50: an active binding's `scenario_tfs`, `KernelRunSpec::stfs`) keeps
            // the 15m bars of its `A_s` window and trend bars before the seed cut, as in replay.
            let m15_from = compute_m15_history_start(
                &spec.stfs,
                &spec.policies.map,
                Ts(spec.from_us),
                usize::try_from(spec.trend_bars).unwrap_or(usize::MAX),
            )?;
            books.insert(
                symbol,
                crate::dump::lsm::load_history_book(
                    &lake,
                    &source,
                    (start, Ts(spec.from_us)),
                    m15_from,
                )?,
            );
            contexts.insert(
                symbol,
                load_window_context(
                    &lake,
                    &RunWindow {
                        symbol,
                        history_start: start,
                        from_us: spec.from_us,
                        to_us: spec.from_us,
                    },
                    spec.policies.context,
                )?,
            );
        }
        Ok(Self {
            books,
            contexts,
            history_starts: starts,
        })
    }

    pub(super) fn identify(
        &mut self,
        spec: &KernelRunSpec,
    ) -> Result<Vec<ResidentSourceIdentity>, ReplayError> {
        let at = Ts(spec.from_us);
        validate_starts(&self.history_starts, at)?;
        if self.books.keys().copied().collect::<Vec<_>>() != CORE_SYMBOLS
            || self.contexts.keys().copied().collect::<Vec<_>>() != CORE_SYMBOLS
        {
            return Err(refuse(
                "resident seed requires exactly the five original symbol owners",
            ));
        }
        let mut identities = Vec::with_capacity(CORE_SYMBOLS.len());
        for symbol in CORE_SYMBOLS {
            let start = self.history_starts[&symbol];
            let book = self
                .books
                .get_mut(&symbol)
                .ok_or_else(|| refuse("seed missing"))?;
            if book.source().venue != spec.venue
                || book.source().symbol != symbol
                || book.latest_minute_close().is_some_and(|close| close > at)
                || book
                    .read_unread()
                    .iter()
                    .any(|span| span.t0_us >= span.t1_us || span.t1_us > at.0)
            {
                return Err(refuse("seed source mismatch or future native history"));
            }
            // Match the existing owned driver's normalization before binding its exact seed.
            book.materialize_through(at)?;
            book.trim_before(start);
            let settings = MapSettings {
                venue: spec.venue,
                symbol,
                stf: spec.stfs[0],
                tick: spec.tick,
                warm_up_months: compute_warm_up_months(&spec.policies.map),
                policy: &spec.policies.map,
                with_members: false,
                lsm_eps_k: spec.policies.lsm.eps_k,
            };
            identities.push(ResidentSourceIdentity {
                symbol,
                history_start: start,
                history: crate::dump::facts::calculate_history_binding(book, &settings, start, at)?,
                context: self.contexts[&symbol].capture_snapshot_identity()?,
            });
        }
        Ok(identities)
    }
}

fn validate_starts(starts: &BTreeMap<Symbol, Ts>, at: Ts) -> Result<(), ReplayError> {
    if starts.keys().copied().collect::<Vec<_>>() != CORE_SYMBOLS
        || starts
            .values()
            .any(|start| *start >= at || !Tf::M1.is_bar_open(*start).unwrap_or(false))
    {
        return Err(refuse(
            "expected CORE5 original nonempty seed intervals on M1 grid",
        ));
    }
    Ok(())
}
