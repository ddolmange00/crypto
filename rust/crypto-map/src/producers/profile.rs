//! Volume profile of one closed-bar window or session (STRATEGY §3 OBS-03 #2): the Rust twin of
//! Arm A `structure/profile.py` — `_range_overlap_histogram` (`map.vp_bins` bins over the window
//! range, each bar's volume spread over the bins its range overlaps), POC = first maximal bin,
//! `_nodes` (HVN peaks) and `structure_abstained` — with the same float operations in the same
//! order, prices through [`Px::to_f64`] and every Python `sum()` through
//! [`compute_neumaier_sum`](crate::float_sum::compute_neumaier_sum), so C30-05 can compare the two bit for bit. Only ARCHITECTURE §5-4
//! float operations.
//!
//! HVN / LVN rule (OBS-03 #2 leaves the HVN kind to I23; decided by porting Arm A):
//! - separation `s = max(1, ⌊peak_separation · bins⌋, ⌈min_structure_separation · mid / bin⌉)`
//!   bins (`peak_separation_bins`); the histogram is smoothed with a moving mean of radius `s`;
//! - HVN candidates are smoothed bins `>= hvn_mean_factor ×` the mean non-zero smoothed bin that
//!   are the maximum within `± s`; candidates closer than `s` keep the larger smoothed one; each
//!   survivor snaps to the largest raw bin within `± s` and the snapped peaks are merged once more
//!   on raw volume (`_nodes` B6 re-merge);
//! - HVN member kind = CENTER: the Arm A node band is `[price − bin/2, price + bin/2]`, symmetric
//!   around the bin centre, and its support/resistance label came from the mark, which v3 forbids
//!   (ARCHITECTURE §2 Level 역할 불변식);
//! - LVN = the lowest raw bin between two adjacent HVN peaks at least two bins apart: a pass-through
//!   corridor that is never a member (OBS-03 · OBS-04 blocking table), so it is not computed;
//! - a window whose range is at most `min_structure_separation × mid` abstains (Arm A LV-1): no
//!   POC and no HVN member.
use std::collections::BTreeSet;

use crypto_domain::bar::Bar;

use crate::float_sum::compute_neumaier_sum;
use crate::policy::VpNodeRule;

/// Profile facts the producers use (Arm A `VolumeProfile` subset).
#[derive(Debug, Clone, PartialEq)]
pub struct VolumeProfile {
    pub price_min: f64,
    pub bin_size: f64,
    /// Centre of the first maximal bin.
    pub poc: f64,
    /// HVN bin centres in ascending price.
    pub hvn: Vec<f64>,
    /// The window is narrower than one structural separation: no member may come from it.
    pub abstained: bool,
}

/// Profile of `bars` with `bins` bins; `None` when the bars have no range, no positive volume, or
/// `bins` is zero (Arm A returns no profile for the first two).
pub fn build_volume_profile(bars: &[Bar], bins: u32, rule: &VpNodeRule) -> Option<VolumeProfile> {
    let bins = usize::try_from(bins).ok().filter(|bins| *bins > 0)?;
    let (histogram, price_min, bin_size) = build_histogram(bars, bins)?;
    let poc_index = compute_first_max_index(&histogram)?;
    let price_max = price_min + bins as f64 * bin_size;
    let hvn = compute_hvn_peaks(&histogram, price_min, bin_size, rule)
        .into_iter()
        .map(|index| compute_bin_center(price_min, bin_size, index))
        .collect();
    Some(VolumeProfile {
        price_min,
        bin_size,
        poc: compute_bin_center(price_min, bin_size, poc_index),
        hvn,
        abstained: is_abstained(price_min, price_max, rule),
    })
}

fn compute_bin_center(price_min: f64, bin_size: f64, index: usize) -> f64 {
    price_min + (index as f64 + 0.5) * bin_size
}

fn build_histogram(bars: &[Bar], bins: usize) -> Option<(Vec<f64>, f64, f64)> {
    let price_min = bars.iter().map(|bar| bar.low.to_f64()).reduce(f64::min)?;
    let price_max = bars.iter().map(|bar| bar.high.to_f64()).reduce(f64::max)?;
    if price_max <= price_min {
        return None;
    }
    let bin_size = (price_max - price_min) / bins as f64;
    if !bin_size.is_finite() || bin_size <= 0.0 {
        return None;
    }
    let mut histogram = vec![0.0_f64; bins];
    for bar in bars {
        apply_bar_volume(&mut histogram, bar, price_min, bin_size);
    }
    if compute_neumaier_sum(histogram.iter().copied()) <= 0.0 {
        return None;
    }
    Some((histogram, price_min, bin_size))
}

/// Python `min(bins - 1, max(0, int(position)))` for a non-negative position.
fn compute_bin_index(position: f64, last: usize) -> usize {
    if position <= 0.0 {
        return 0;
    }
    let floored = position.floor();
    if floored >= last as f64 {
        last
    } else {
        floored as usize
    }
}

/// Spreads one bar's volume over the bins its `[low, high]` overlaps, the rounding remainder to
/// the last receiving bin; a flat bar puts it all in its close's bin.
fn apply_bar_volume(histogram: &mut [f64], bar: &Bar, price_min: f64, bin_size: f64) {
    let volume = bar.volume.to_f64();
    let Some(last) = histogram.len().checked_sub(1) else {
        return;
    };
    if volume <= 0.0 {
        return;
    }
    let (low, high) = (bar.low.to_f64(), bar.high.to_f64());
    let span = high - low;
    if span <= 0.0 {
        let index = compute_bin_index((bar.close.to_f64() - price_min) / bin_size, last);
        histogram[index] += volume;
        return;
    }
    let low_index = compute_bin_index((low - price_min) / bin_size, last);
    let high_index = compute_bin_index((high - price_min) / bin_size, last);
    let mut assigned = 0.0_f64;
    let mut allocations: Vec<(usize, f64)> = Vec::new();
    for index in low_index..=high_index {
        let bin_low = price_min + index as f64 * bin_size;
        let bin_high = bin_low + bin_size;
        let overlap = (high.min(bin_high) - low.max(bin_low)).max(0.0);
        let amount = volume * overlap / span;
        if amount > 0.0 {
            allocations.push((index, amount));
            assigned += amount;
        }
    }
    for (index, amount) in &allocations {
        histogram[*index] += amount;
    }
    if let Some((index, _)) = allocations.last() {
        histogram[*index] += volume - assigned;
    }
}

/// Index of the first maximal value (Python `max(range(n), key=...)`).
fn compute_first_max_index(values: &[f64]) -> Option<usize> {
    let mut best: Option<(usize, f64)> = None;
    for (index, value) in values.iter().enumerate() {
        if best.is_none_or(|(_, top)| *value > top) {
            best = Some((index, *value));
        }
    }
    best.map(|(index, _)| index)
}

/// Arm A `structure_abstained`: the range is at most one structural separation at the mid price.
fn is_abstained(price_min: f64, price_max: f64, rule: &VpNodeRule) -> bool {
    (price_max - price_min)
        <= rule.min_structure_separation.to_f64() * ((price_min + price_max) / 2.0)
}

/// Arm A `peak_separation_bins`.
fn compute_separation_bins(bins: usize, price_min: f64, bin_size: f64, rule: &VpNodeRule) -> usize {
    let legacy = (rule.peak_separation.to_f64() * bins as f64).floor();
    let reference_price = price_min + bins as f64 * bin_size / 2.0;
    let structural = (rule.min_structure_separation.to_f64() * reference_price / bin_size).ceil();
    1usize.max(legacy as usize).max(structural as usize)
}

/// Arm A `_smooth`: moving mean of radius `radius`, truncated at the edges.
fn compute_smoothed(histogram: &[f64], radius: usize) -> Vec<f64> {
    let len = histogram.len();
    (0..len)
        .map(|index| {
            let low = index.saturating_sub(radius);
            let high = (index + radius + 1).min(len);
            compute_neumaier_sum(histogram[low..high].iter().copied()) / (high - low) as f64
        })
        .collect()
}

/// Greedy left-to-right merge: an index within `separation` of the last kept one replaces it only
/// when its value is strictly larger. `indices` ascend.
fn compute_merged_peaks(
    indices: impl IntoIterator<Item = usize>,
    values: &[f64],
    separation: usize,
) -> Vec<usize> {
    let mut merged: Vec<usize> = Vec::new();
    for index in indices {
        match merged.last_mut() {
            Some(kept) if index - *kept <= separation => {
                if values[index] > values[*kept] {
                    *kept = index;
                }
            }
            _ => merged.push(index),
        }
    }
    merged
}

/// Arm A `_nodes` HVN peaks as bin indices (ascending).
fn compute_hvn_peaks(
    histogram: &[f64],
    price_min: f64,
    bin_size: f64,
    rule: &VpNodeRule,
) -> Vec<usize> {
    let len = histogram.len();
    let poc_volume = histogram.iter().copied().fold(0.0_f64, f64::max);
    if poc_volume <= 0.0 || is_abstained(price_min, price_min + len as f64 * bin_size, rule) {
        return Vec::new();
    }
    let separation = compute_separation_bins(len, price_min, bin_size, rule);
    let smooth = compute_smoothed(histogram, separation);
    let smooth_nonzero: Vec<f64> = smooth
        .iter()
        .copied()
        .filter(|value| *value > 0.0)
        .collect();
    if smooth_nonzero.is_empty() {
        return Vec::new();
    }
    let threshold = rule.hvn_mean_factor.to_f64()
        * compute_neumaier_sum(smooth_nonzero.iter().copied())
        / smooth_nonzero.len() as f64;
    let window = |index: usize| index.saturating_sub(separation)..(index + separation + 1).min(len);
    let candidates = smooth.iter().enumerate().filter_map(|(index, value)| {
        let local_max = smooth[window(index)]
            .iter()
            .copied()
            .fold(f64::NEG_INFINITY, f64::max);
        (*value >= threshold && *value > 0.0 && *value >= local_max).then_some(index)
    });
    let merged = compute_merged_peaks(candidates, &smooth, separation);
    let snapped: BTreeSet<usize> = merged
        .iter()
        .filter_map(|index| {
            let range = window(*index);
            let start = range.start;
            compute_first_max_index(&histogram[range]).map(|offset| start + offset)
        })
        .collect();
    compute_merged_peaks(snapped, histogram, separation)
}
