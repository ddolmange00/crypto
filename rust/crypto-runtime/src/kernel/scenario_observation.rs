//! Last actual native book evaluation per symbol/sTF. Display evidence never grants entry.
use crate::replay::driver::{ScenarioInputIssue, UnavailableScenarioInput};
use crypto_domain::ids::{LevelTrackId, ViewId};
use crypto_domain::level::{LevelEventKey, is_scenario_tf};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, ScenarioRevisionKind};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_domain::time::Tf;
use crypto_scenario::book::{FunnelRecord, PackageDecisionRecord, StepOutput, StfStep};
use serde::{Deserialize, Serialize};
use std::io::Write;

// # unverified initial display budgets, not trading/admission thresholds. At most CORE5 × H1/H4.
const MAX_ROWS: usize = 256;
const MAX_BYTES: usize = 128 << 10;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreationGate {
    pub entry_e8: i64,
    pub emergency_e8: i64,
    pub t1_e8: i64,
    pub risk_e16: i128,
    pub cost_e16: i128,
    pub net_room_e8: Option<i64>,
    pub verdict: crypto_scenario::risk_geometry::RoomVerdict,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreationRefusal {
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub kind: CardKind,
    pub cause: LevelEventKey,
    pub reason: String,
    pub gate: Option<CreationGate>,
}
impl From<&FunnelRecord> for CreationRefusal {
    fn from(record: &FunnelRecord) -> Self {
        Self {
            track_id: record.track_id,
            view_id: record.view_id,
            kind: record.kind,
            cause: record.cause,
            reason: crate::replay::lines::build_funnel_line(record).reason,
            gate: record.gate.map(|gate| CreationGate {
                entry_e8: gate.entry.0,
                emergency_e8: gate.emergency.0,
                t1_e8: gate.t1_near.0,
                risk_e16: gate.u.0,
                cost_e16: gate.cost.0,
                net_room_e8: gate.net_room_r.map(|value| value.0),
                verdict: gate.verdict,
            }),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioEvaluation {
    pub symbol: Symbol,
    pub stf: Tf,
    pub at: Ts,
    pub view_at: Option<Ts>,
    pub input_issue: Option<ScenarioInputIssue>,
    pub late: bool,
    pub gapped: bool,
    pub created: u64,
    pub omitted: u64,
    pub refusals: Vec<CreationRefusal>,
    pub packages: Vec<PackageDecisionRecord>,
}

struct ByteCount(usize, usize);
impl Write for ByteCount {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        let next = self
            .0
            .checked_add(bytes.len())
            .filter(|next| *next <= self.1)
            .ok_or_else(|| std::io::Error::other("scenario observation byte budget"))?;
        self.0 = next;
        Ok(bytes.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}
fn encoded_bytes(value: &impl Serialize, maximum: usize) -> Option<usize> {
    let mut count = ByteCount(0, maximum);
    serde_json::to_writer(&mut count, value).ok()?;
    Some(count.0)
}
fn package_rows(record: &PackageDecisionRecord) -> usize {
    1usize
        .saturating_add(record.assessment.regime.atoms.len())
        .saturating_add(record.assessment.create.atoms.len())
}

impl ScenarioEvaluation {
    pub(crate) fn unavailable(
        at: Ts,
        symbol: Symbol,
        late: bool,
        input: &UnavailableScenarioInput,
    ) -> Self {
        Self {
            symbol,
            stf: input.stf,
            at,
            view_at: input.view_at,
            input_issue: Some(input.issue),
            late,
            gapped: input.gapped,
            created: 0,
            omitted: 0,
            refusals: Vec::new(),
            packages: Vec::new(),
        }
    }

    pub(crate) fn capture(at: Ts, symbol: Symbol, step: &StfStep<'_>, out: &StepOutput) -> Self {
        let stf = step.views.stf;
        let mut value = Self {
            symbol,
            stf,
            at,
            view_at: Some(step.views.decision_at),
            input_issue: None,
            late: step.late,
            gapped: step.gapped,
            created: 0,
            omitted: 0,
            refusals: Vec::new(),
            packages: Vec::new(),
        };
        value.created = out
            .revisions
            .iter()
            .filter(|row| {
                row.card.symbol == symbol
                    && row.card.scenario_tf == stf
                    && row.revision.kind == ScenarioRevisionKind::Created
            })
            .count() as u64;
        // Reserve the fixed envelope and truncation counters before retaining any variable data.
        let mut bytes = 1024usize;
        let mut rows = 0usize;
        for record in out
            .funnel
            .iter()
            .filter(|row| row.symbol == symbol && row.stf == stf)
        {
            let refusal = CreationRefusal::from(record);
            if let Some(size) = encoded_bytes(&refusal, MAX_BYTES.saturating_sub(bytes))
                && rows < MAX_ROWS
                && record.at == at
            {
                bytes += size;
                rows += 1;
                value.refusals.push(refusal);
            } else {
                value.omitted = value.omitted.saturating_add(1);
            }
        }
        for record in out
            .package_decisions
            .iter()
            .filter(|row| row.symbol == symbol && row.stf == stf)
        {
            let count = package_rows(record);
            if let Some(size) = encoded_bytes(record, MAX_BYTES.saturating_sub(bytes))
                && count <= MAX_ROWS.saturating_sub(rows)
                && record.at == at
            {
                bytes += size;
                rows += count;
                value.packages.push(record.clone());
            } else {
                value.omitted = value.omitted.saturating_add(count as u64);
            }
        }
        value
    }

    pub(crate) fn rows(&self) -> usize {
        self.refusals
            .len()
            .saturating_add(self.packages.iter().map(package_rows).sum::<usize>())
    }
}

/// Replaces only this same lane's last evaluation; minute cuts never relabel an old refusal.
pub(crate) fn record_latest(rows: &mut Vec<ScenarioEvaluation>, value: ScenarioEvaluation) {
    if !CORE_SYMBOLS.contains(&value.symbol) || !is_scenario_tf(value.stf) {
        return;
    }
    let key = (value.symbol, value.stf);
    match rows.binary_search_by_key(&key, |row| (row.symbol, row.stf)) {
        Ok(index) if rows[index].at <= value.at => rows[index] = value,
        Err(index) => rows.insert(index, value),
        _ => {}
    }
}

pub(crate) fn validate_snapshot(
    rows: &[ScenarioEvaluation],
    at: Ts,
    limits: SnapshotLimits,
    symbols: &[Symbol],
) -> Result<(), &'static str> {
    if rows.len() > CORE_SYMBOLS.len() * crypto_domain::level::SCENARIO_TF_COUNT
        || rows.len() > limits.max_entries
        || !rows
            .windows(2)
            .all(|pair| (pair[0].symbol, pair[0].stf) < (pair[1].symbol, pair[1].stf))
    {
        return Err("scenario observations lane count/order differs");
    }
    let mut total_rows = rows.len();
    let mut total_bytes = 0usize;
    for row in rows {
        let bytes = encoded_bytes(row, MAX_BYTES).ok_or("scenario observation byte budget")?;
        total_bytes = total_bytes
            .checked_add(bytes)
            .ok_or("scenario observation bytes overflow")?;
        total_rows = total_rows
            .checked_add(row.rows())
            .ok_or("scenario observation rows overflow")?;
        if row.rows() > MAX_ROWS
            || total_rows > limits.max_entries
            || total_bytes > limits.max_string_bytes
            || !symbols.contains(&row.symbol)
            || !is_scenario_tf(row.stf)
            || row.at > at
            || row.view_at.is_some_and(|view_at| view_at > row.at)
        {
            return Err("scenario observation cut/symbol/budget differs");
        }
        let expects_view = matches!(
            row.input_issue,
            None | Some(ScenarioInputIssue::MissingPrice)
        );
        if row.view_at.is_some() != expects_view
            || (row.input_issue.is_some()
                && (row.created != 0 || row.omitted != 0 || row.rows() != 0))
        {
            return Err("scenario observation availability differs");
        }
        for refusal in &row.refusals {
            if refusal.cause.track_id != refusal.track_id
                || refusal.cause.stf != row.stf
                || refusal.cause.bar_close_time > row.at
                || refusal.reason.is_empty()
            {
                return Err("scenario refusal source differs");
            }
        }
        for record in &row.packages {
            if record.schema != "crypto.v3.package_decision.v1"
                || record.at != row.at
                || record.symbol != row.symbol
                || record.stf != row.stf
                || record.cause.track_id != record.track_id
                || record.cause.stf != row.stf
                || record.cause.bar_close_time > row.at
            {
                return Err("scenario package source differs");
            }
        }
    }
    Ok(())
}
