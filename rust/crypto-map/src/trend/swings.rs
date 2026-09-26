//! Confirmed swing structure and trend legs (STATE-01 ① "확정 스윙 구조(HH/HL vs LH/LL)" · ④ legs ·
//! STATE-02 `opposite_structure_confirmed`).
//!
//! Swings are the confirmed pivots of [`compute_confirmed_pivots`] with `map.pivot_k`, found inside
//! each contiguous run of bars (a GAPPED or missing interval is never bridged, as in the producers),
//! reduced to an alternating high/low sequence: a pivot of the same kind as the last swing replaces
//! it when it is more extreme and is dropped otherwise (the usual zig-zag reduction; a tie keeps the
//! earlier swing). A swing exists from the close of its `k`-th confirming bar (OBS-04 PIT 표).
//!
//! Structure side (persistent): after every swing the last two highs and the last two lows are
//! compared; HH ∧ HL is an up pattern, LH ∧ LL a down pattern, anything else is mixed. The side
//! changes only when the opposite pattern is confirmed — that change is
//! `opposite_structure_confirmed`, and its `available_at` dates the trend origin (STATE-01 ④). The
//! origin swing is the earlier of the two compared swings of the opposite kind: the low the up
//! structure started from (the LL that ended the down trend), mirrored for a down side. A mixed
//! pattern or a flickering EMA does not move the side, so the leg count survives (T76).
use crypto_domain::bar::Bar;
use crypto_domain::num::{Px, Ts};

use super::{TrendError, TrendSide};
use crate::producers::pivots::compute_confirmed_pivots;

/// One swing of the alternating sequence.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Swing {
    /// Bar index of the pivot within the bars passed in.
    pub index: usize,
    pub high: bool,
    pub price: Px,
    /// Close of the `k`-th confirming bar.
    pub available_at: Ts,
}

/// Pattern of the last two highs and the last two lows.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SwingPattern {
    /// HH ∧ HL.
    Up,
    /// LH ∧ LL.
    Down,
    /// Any other combination (expanding, contracting or equal swings).
    Mixed,
}

/// A structure side change.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StructureFlip {
    pub side: TrendSide,
    /// The trend origin swing (module docs).
    pub origin: Swing,
    /// Availability of the swing that completed the pattern.
    pub available_at: Ts,
    /// `true` when it replaced the opposite side (STATE-02 `opposite_structure_confirmed`);
    /// `false` for the first side ever established in the input.
    pub opposite: bool,
}

/// Swing structure at the decision time.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StructureState {
    pub swings: Vec<Swing>,
    /// `None` below two highs and two lows.
    pub pattern: Option<SwingPattern>,
    /// The last side change; `None` while no pattern was ever up or down.
    pub flip: Option<StructureFlip>,
}

impl StructureState {
    pub fn side(&self) -> Option<TrendSide> {
        self.flip.map(|flip| flip.side)
    }

    /// The swing that defends the trend (STATE-01 ⑤): the last low of an up side (HL), the last
    /// high of a down side (LH).
    pub fn defending_swing(&self) -> Option<Swing> {
        let want_high = self.side()? == TrendSide::Down;
        self.swings
            .iter()
            .rev()
            .find(|swing| swing.high == want_high)
            .copied()
    }
}

/// Contiguous runs `[start, end)` of `bars` (a bar opening after the previous close starts a run).
pub(crate) fn compute_runs(bars: &[Bar]) -> Result<Vec<(usize, usize)>, TrendError> {
    let mut runs = Vec::new();
    let mut start = 0;
    for index in 1..bars.len() {
        if bars[index].open_time != bars[index - 1].close_time()? {
            runs.push((start, index));
            start = index;
        }
    }
    if !bars.is_empty() {
        runs.push((start, bars.len()));
    }
    Ok(runs)
}

/// Swing structure of `bars` (confirmed bars of one TF, ascending) with pivot confirmation `k`.
pub fn build_structure(bars: &[Bar], k: usize) -> Result<StructureState, TrendError> {
    let mut state = StructureState {
        swings: Vec::new(),
        pattern: None,
        flip: None,
    };
    for (start, end) in compute_runs(bars)? {
        for pivot in compute_confirmed_pivots(&bars[start..end], k) {
            let index = pivot.index + start;
            let swing = Swing {
                index,
                high: pivot.high,
                price: pivot.price,
                available_at: bars[index + k].close_time()?,
            };
            if record_swing(&mut state.swings, swing) {
                apply_pattern(&mut state, swing.available_at);
            }
        }
    }
    Ok(state)
}

/// Appends or replaces (module docs); `false` when the pivot changed nothing.
fn record_swing(swings: &mut Vec<Swing>, swing: Swing) -> bool {
    match swings.last_mut() {
        Some(last) if last.high == swing.high => {
            let more_extreme = if swing.high {
                swing.price > last.price
            } else {
                swing.price < last.price
            };
            if more_extreme {
                *last = swing;
            }
            more_extreme
        }
        _ => {
            swings.push(swing);
            true
        }
    }
}

/// `(earlier, later)` of the last two swings of one kind.
fn read_last_two(swings: &[Swing], high: bool) -> Option<(Swing, Swing)> {
    let mut kind = swings.iter().rev().filter(|swing| swing.high == high);
    let later = *kind.next()?;
    let earlier = *kind.next()?;
    Some((earlier, later))
}

fn apply_pattern(state: &mut StructureState, available_at: Ts) {
    let (Some(highs), Some(lows)) = (
        read_last_two(&state.swings, true),
        read_last_two(&state.swings, false),
    ) else {
        state.pattern = None;
        return;
    };
    let (up, down) = (
        highs.1.price > highs.0.price && lows.1.price > lows.0.price,
        highs.1.price < highs.0.price && lows.1.price < lows.0.price,
    );
    let (pattern, side, origin) = match (up, down) {
        (true, _) => (SwingPattern::Up, Some(TrendSide::Up), lows.0),
        (_, true) => (SwingPattern::Down, Some(TrendSide::Down), highs.0),
        _ => (SwingPattern::Mixed, None, lows.0),
    };
    state.pattern = Some(pattern);
    if let Some(side) = side
        && state.side() != Some(side)
    {
        state.flip = Some(StructureFlip {
            side,
            origin,
            available_at,
            opposite: state.flip.is_some(),
        });
    }
}

/// Impulse legs of the structure side (STATE-01 ④): a leg runs from a swing of the opposite kind
/// to the next swing of the side's kind (up: low → high).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LegState {
    pub side: TrendSide,
    /// Completed legs starting at or after the origin swing.
    pub confirmed_legs: u32,
    /// Size of the current leg: the leg in progress from the last swing when that swing is of
    /// the opposite kind (to the running extreme of the bars since), else the last completed leg.
    pub current_leg: Px,
    pub current_in_progress: bool,
    /// Completed same-direction legs before the current one (whole input), chronological — the
    /// median pool of STATE-01 ④.
    pub prior_legs: Vec<Px>,
    /// Completed legs since the origin, chronological (health leg symmetry).
    pub legs_since_origin: Vec<Px>,
}

/// `None` without a structure side.
pub fn compute_leg_state(
    bars: &[Bar],
    structure: &StructureState,
) -> Result<Option<LegState>, TrendError> {
    let Some(flip) = structure.flip else {
        return Ok(None);
    };
    let up = flip.side == TrendSide::Up;
    let size = |from: Px, to: Px| Px(if up { to.0 - from.0 } else { from.0 - to.0 });
    let completed: Vec<(usize, Px)> = structure
        .swings
        .windows(2)
        .filter(|pair| pair[0].high != up && pair[1].high == up)
        .map(|pair| (pair[0].index, size(pair[0].price, pair[1].price)))
        .collect();
    let legs_since_origin: Vec<Px> = completed
        .iter()
        .filter(|(start, _)| *start >= flip.origin.index)
        .map(|(_, leg)| *leg)
        .collect();
    let mut prior_legs: Vec<Px> = completed.iter().map(|(_, leg)| *leg).collect();
    let last = structure.swings.last().copied();
    let (current_leg, current_in_progress) = match last {
        Some(swing) if swing.high != up => {
            let extreme = compute_extreme(&bars[swing.index..], up).ok_or(TrendError::Input {
                rule: "a swing lies inside the bars",
            })?;
            (size(swing.price, extreme), true)
        }
        _ => (prior_legs.pop().unwrap_or(Px(0)), false),
    };
    Ok(Some(LegState {
        side: flip.side,
        confirmed_legs: u32::try_from(legs_since_origin.len()).unwrap_or(u32::MAX),
        current_leg,
        current_in_progress,
        prior_legs,
        legs_since_origin,
    }))
}

/// Highest high (`up`) or lowest low of `bars`.
pub(crate) fn compute_extreme(bars: &[Bar], up: bool) -> Option<Px> {
    if up {
        bars.iter().map(|bar| bar.high).max()
    } else {
        bars.iter().map(|bar| bar.low).min()
    }
}
