//! Reporting counters retain exact names and values; no new stream labels are accepted.
use super::*;
use crate::live::census::CensusSourceSnapshot;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecorderCountersSnapshot {
    pub frames: Vec<(CensusSourceSnapshot, u64)>,
    pub rest_failures: Vec<(RestEndpoint, u64)>,
    pub context_rows: Vec<(String, u64)>,
    pub decode_errors: u64,
    pub ws_connects: u64,
    pub ws_ends: u64,
    pub ws_connect_failures: u64,
    pub bars: u64,
    pub marks: u64,
    pub trade_minutes: u64,
    pub open_interest_rows: u64,
    pub premium_rows: u64,
    pub tape_records: u64,
    pub tape_failures: u64,
    pub trade_gaps: u64,
    pub depth_gaps: u64,
    pub durable_transitions: u64,
    pub hl_failures: u64,
    pub positioning_unpaired: u64,
}
impl RecorderCountersSnapshot {
    pub(super) fn capture(c: &RecorderCounters) -> Self {
        Self {
            frames: c
                .frames
                .iter()
                .map(|(&k, &v)| (CensusSourceSnapshot::capture(k), v))
                .collect(),
            rest_failures: c.rest_failures.iter().map(|(&k, &v)| (k, v)).collect(),
            context_rows: c
                .context_rows
                .iter()
                .map(|(&k, &v)| (k.into(), v))
                .collect(),
            decode_errors: c.decode_errors,
            ws_connects: c.ws_connects,
            ws_ends: c.ws_ends,
            ws_connect_failures: c.ws_connect_failures,
            bars: c.bars,
            marks: c.marks,
            trade_minutes: c.trade_minutes,
            open_interest_rows: c.open_interest_rows,
            premium_rows: c.premium_rows,
            tape_records: c.tape_records,
            tape_failures: c.tape_failures,
            trade_gaps: c.trade_gaps,
            depth_gaps: c.depth_gaps,
            durable_transitions: c.durable_transitions,
            hl_failures: c.hl_failures,
            positioning_unpaired: c.positioning_unpaired,
        }
    }
    pub(super) fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let mut b = SnapshotLimits {
            max_entries: 0,
            max_string_bytes: 0,
        };
        for n in [
            self.frames.len(),
            self.rest_failures.len(),
            self.context_rows.len(),
        ] {
            add_usage(
                &mut b,
                SnapshotLimits {
                    max_entries: n,
                    max_string_bytes: 0,
                },
            )?;
        }
        for (label, _) in &self.context_rows {
            add_usage(
                &mut b,
                SnapshotLimits {
                    max_entries: 0,
                    max_string_bytes: label.len(),
                },
            )?;
        }
        Ok(b)
    }
    pub(super) fn restore(self, next: u64) -> Result<RecorderCounters, LiveError> {
        let frames = restore_map(
            self.frames.into_iter().map(|(k, v)| (k.restore(), v)),
            |_, v| {
                if *v == 0 {
                    Err(refuse("zero frame counter"))
                } else {
                    Ok(*v)
                }
            },
        )?;
        let frame_count = frames
            .values()
            .try_fold(0u64, |sum, n| sum.checked_add(*n))
            .ok_or_else(|| refuse("frame count overflow"))?;
        if frame_count > next {
            return Err(refuse("frame count exceeds dequeue cursor"));
        }
        let rest_failures = restore_map(self.rest_failures, |_, v| {
            if *v == 0 {
                Err(refuse("zero failure counter"))
            } else {
                Ok(*v)
            }
        })?;
        let labels = restore_map(self.context_rows, |_, v| {
            if *v == 0 {
                Err(refuse("zero context counter"))
            } else {
                Ok(*v)
            }
        })?;
        let mut context_rows = BTreeMap::new();
        for (label, value) in labels {
            let key = match label.as_str() {
                "open_interest_hist_1m" => "open_interest_hist_1m",
                "positioning_1m" => "positioning_1m",
                "funding_1m" => "funding_1m",
                "hl_asset_ctx_1m" => "hl_asset_ctx_1m",
                _ => return Err(refuse("unknown context counter label")),
            };
            context_rows.insert(key, value);
        }
        Ok(RecorderCounters {
            frames,
            rest_failures,
            context_rows,
            decode_errors: self.decode_errors,
            ws_connects: self.ws_connects,
            ws_ends: self.ws_ends,
            ws_connect_failures: self.ws_connect_failures,
            bars: self.bars,
            marks: self.marks,
            trade_minutes: self.trade_minutes,
            open_interest_rows: self.open_interest_rows,
            premium_rows: self.premium_rows,
            tape_records: self.tape_records,
            tape_failures: self.tape_failures,
            trade_gaps: self.trade_gaps,
            depth_gaps: self.depth_gaps,
            durable_transitions: self.durable_transitions,
            hl_failures: self.hl_failures,
            positioning_unpaired: self.positioning_unpaired,
        })
    }
}
