//! Pivot-cluster lineage (STRATEGY §3 OBS-03 #1 "터치·거부·held_direction·held_intact 계보 누적";
//! Arm A `structure/swing.py:87-89,146-316`) kept as PIT zone revisions (OBS-04 PIT 표
//! "반응·유지율·grade: 반응을 잰 봉의 마감마다 LevelZone revision", T49). Break judgement stays with
//! the level state machine (OBS-05).
//!
//! Decisions (canon silent or v3 differs from Arm A, I23):
//! - Touch: one per pivot event; pivots whose bars overlap in time (an outside bar's PH and PL, or
//!   the same turn seen on 1H and 4H) are one touch — Arm A counts distinct bars (F6) and merges
//!   timeframes by MAX, never by SUM (`structure/book.py` `_merged_level`).
//! - Reaction (one per pivot member): largest favourable excursion from the anchor (pivot low: bar
//!   high − anchor; pivot high: anchor − bar low; floored at 0) over the member-timeframe bars after
//!   the pivot bar through `decision_at` ("터치 뒤 decision_at까지 … 누적 최대 우호 이동"), in units
//!   of the ATR at confirmation. The value at confirmation covers the k confirming bars and is
//!   published at the confirmation close; each later close that raises it publishes a new
//!   revision at that close. It is not trimmed at a later break (canon wording; OBS-05 owns
//!   breaks).
//! - Held flag of a reaction = Arm A rejection: the pivot bar closed beyond the zone band on the
//!   far side (pivot low above `hi`, pivot high below `lo`). v3 evaluates it once, at confirmation,
//!   with the band of that revision; Arm A re-evaluated every touch with the final band, which would
//!   back-date (T49).
//! - `held_direction` = side of the latest rejected pivot (by pivot close, higher TF on a tie);
//!   `held_intact` turns false after `map.held_break_closes` consecutive member-timeframe closes
//!   through the band (below `lo` for Up, above `hi` for Down) after that pivot bar.
//! - GAPPED rule: a GAPPED or missing bar is no observation — it adds no excursion to a reaction
//!   and no close to a `held_intact` run; closes on both sides of it are not consecutive, so a run
//!   restarts after it. A pivot whose window holds it is not formed (`pivots`).
use crypto_domain::bar::Bar;
use crypto_domain::ids::TouchId;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use super::observation::{MemberKey, PivotSide, PivotTrack};
use super::series::{SeriesSet, TfSeries};
use super::zone::{ZoneState, compute_touch_id};
use super::{HeldDirection, HeldFacts, ProducerError};

/// Reaction of one pivot member.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Reaction {
    /// Largest favourable excursion so far, e8 price units, `>= 0`.
    pub excursion: i64,
    /// Close at which the current value became known (never before the pivot's confirmation).
    pub published_at: Ts,
    /// Arm A rejection at confirmation.
    pub held: bool,
    /// Last member-timeframe bar measured.
    pub measured_through: usize,
}

/// One touch of a pivot cluster: the union of the overlapping pivot bars.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Touch {
    pub id: TouchId,
    /// Open of the first pivot bar of the touch.
    pub at: Ts,
    pub start: Ts,
    pub end: Ts,
}

/// `held_direction` · `held_intact` with the cursor that keeps `intact` up to date.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct HeldState {
    pub facts: HeldFacts,
    /// Timeframe of the rejected pivot (its closes are counted).
    pub tf: Tf,
    /// Next bar index of `tf` to evaluate.
    pub next_index: usize,
    /// Consecutive closes through the band so far.
    pub run: u32,
}

fn compute_excursion(side: PivotSide, anchor: Px, bar: &Bar) -> i64 {
    match side {
        PivotSide::Low => bar.high.0 - anchor.0,
        PivotSide::High => anchor.0 - bar.low.0,
    }
}

fn is_rejected(side: PivotSide, close: Px, band: (Px, Px)) -> bool {
    match side {
        PivotSide::Low => close > band.1,
        PivotSide::High => close < band.0,
    }
}

/// Evaluates one more close for `held_intact`; true when it just turned false.
fn update_held(state: &mut HeldState, bar: &Bar, band: (Px, Px), needed: u32) -> bool {
    state.next_index += 1;
    let through = match state.facts.direction {
        HeldDirection::Up => bar.close < band.0,
        HeldDirection::Down => bar.close > band.1,
    };
    state.run = if through {
        state.run.saturating_add(1)
    } else {
        0
    };
    if state.run >= needed {
        state.facts.intact = false;
        return true;
    }
    false
}

/// Adds a pivot bar `[start, end)` to the touch it overlaps, or opens a new touch.
fn record_touch(
    touches: &mut Vec<Touch>,
    symbol: Symbol,
    first: MemberKey,
    start: Ts,
    end: Ts,
) -> Result<(), ProducerError> {
    if let Some(touch) = touches
        .iter_mut()
        .find(|touch| touch.start < end && start < touch.end)
    {
        touch.start = touch.start.min(start);
        touch.end = touch.end.max(end);
        return Ok(());
    }
    touches.push(Touch {
        id: compute_touch_id(symbol, first)?,
        at: start,
        start,
        end,
    });
    Ok(())
}

impl ZoneState {
    /// Lineage of the pivot just admitted (the last member), after the band update of `at`.
    pub fn record_pivot_lineage(
        &mut self,
        at: Ts,
        symbol: Symbol,
        series: &SeriesSet<'_>,
        needed: u32,
    ) -> Result<(), ProducerError> {
        let band = self.band;
        let member = self.members.last_mut().ok_or(ProducerError::Book {
            rule: "pivot lineage without an admitted member",
        })?;
        let Some(track) = member.observation.pivot else {
            return Ok(());
        };
        let key = member.observation.key;
        let tf_series = series.get(key.tf)?;
        let bar = &tf_series.bars[track.index];
        let excursion = tf_series.bars[track.index + 1..=track.confirm_index]
            .iter()
            .map(|later| compute_excursion(track.side, member.observation.anchor, later))
            .fold(0, i64::max);
        let held = is_rejected(track.side, bar.close, band);
        member.reaction = Some(Reaction {
            excursion,
            published_at: at,
            held,
            measured_through: track.confirm_index,
        });
        record_touch(
            &mut self.touches,
            symbol,
            key,
            bar.open_time,
            tf_series.closes[track.index],
        )?;
        if held {
            self.apply_rejection(tf_series, track, key.tf, needed);
        }
        Ok(())
    }

    /// A rejected pivot newer than the current one sets `held_direction` and re-counts
    /// `held_intact` over its confirming bars.
    fn apply_rejection(&mut self, series: &TfSeries<'_>, track: PivotTrack, tf: Tf, needed: u32) {
        let held_at = series.closes[track.index];
        if self
            .held
            .is_some_and(|current| (held_at, tf) <= (current.facts.held_at, current.tf))
        {
            return;
        }
        let direction = match track.side {
            PivotSide::Low => HeldDirection::Up,
            PivotSide::High => HeldDirection::Down,
        };
        let mut state = HeldState {
            facts: HeldFacts {
                direction,
                held_at,
                intact: true,
            },
            tf,
            next_index: track.index + 1,
            run: 0,
        };
        for bar in &series.bars[track.index + 1..=track.confirm_index] {
            if state.facts.intact {
                update_held(&mut state, bar, self.band, needed);
            }
        }
        self.held = Some(state);
    }

    /// Re-measures reactions and `held_intact` on the close of bar `index` of `tf` (`at`);
    /// `after_gap` = the bar opens after a GAPPED or missing interval (module docs).
    pub fn update_on_bar_close(
        &mut self,
        at: Ts,
        (tf, index, after_gap): (Tf, usize, bool),
        bar: &Bar,
        needed: u32,
    ) -> Result<(), ProducerError> {
        let mut changed = false;
        for member in &mut self.members {
            let (Some(track), Some(reaction)) =
                (member.observation.pivot, member.reaction.as_mut())
            else {
                continue;
            };
            if member.observation.key.tf != tf {
                continue;
            }
            if index != reaction.measured_through + 1 {
                return Err(ProducerError::Book {
                    rule: "reaction bars out of order",
                });
            }
            reaction.measured_through = index;
            let excursion = compute_excursion(track.side, member.observation.anchor, bar);
            if excursion > reaction.excursion {
                reaction.excursion = excursion;
                reaction.published_at = at;
                changed = true;
            }
        }
        let band = self.band;
        if let Some(held) = self.held.as_mut()
            && held.tf == tf
            && held.facts.intact
            && held.next_index == index
        {
            if after_gap {
                held.run = 0;
            }
            changed |= update_held(held, bar, band, needed);
        }
        if changed {
            self.changed = true;
        }
        Ok(())
    }
}
