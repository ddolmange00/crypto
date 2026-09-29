//! `crypto-runtime ablation check --window C70_10` (PLAN I30 C70-10 · §1-7 수용 "절제 arm ①~⑱ 각
//! config 변형이 NUMERIC 경계를 통과하고 기본값과 다른 decision hash를 냄"; STRATEGY §10 EVID-00;
//! ARCHITECTURE §5-6 · §5-7): the baseline and every arm file of `config/v3/ablation/` over the
//! pre-registered real windows ([`registry`]), each through the scenario replay
//! (`replay::run_window_with`, map + LSM + ScenarioBook with the arm's map / LSM / trend / scenario
//! policies), the no-fill campaign path at every close (`perf::campaign::CampaignProbe::load_with`
//! with the arm's risk / reservation / sizing policies) and the pinned thesis of every TRIGGERED
//! card (`probe::ThesisProbe`, the arm's `ThesisPolicy`), plus the fixture decision tape
//! ([`fixture`]).
//!
//! Per arm: (a) the owners' validators pass (`load_arm_config` runs `validate_policies`), (b) the
//! config hash differs from the baseline's, (c) the decision hash on the arm's judging window
//! differs from that window's baseline. Decision hash = the `DecisionChain` head over every
//! revision, funnel, error and outcome line, the campaign tape and the thesis tape in arrival order
//! (`probe` module docs); the three sub-chains are reported beside it.
//!
//! Windows: every arm runs on [`registry::C70_10_WINDOW`]; the arms of
//! [`registry::AXIS_RANGE_ARMS`] are judged on [`registry::C70_10_RANGE_WINDOW`] (their primary
//! run is an INFO line).
//!
//! Status (checked in this order): FAIL on a run error or (b) false; PASS = (c);
//! `PASS_FIXTURE+PENDING_REAL(80%)` = a [`registry::FILL_DEPENDENT`] variant whose fixture hash
//! differs from the baseline's (the real-window proof needs the 80 % shadow fills); `PENDING(80%)`
//! = a [`registry::PENDING_80`] variant; FAIL otherwise. A listed variant that changes the real decisions is a PASS.
//!
//! Decisions (canon silent):
//! - **One replay identity for every run**: the plan's `config_hash` is the baseline policy set's
//!   (`replay::manifest::compute_config_hash`), so card revisions carry the same identity and the
//!   chains differ by decisions only. The arm's own identity is its config hash (b).
//! - **Config hash** = the domain digest of the per-section hashes (`ablation::hash`) under
//!   [`CONFIG_HASH_TAG`].
//! - **Measurement-only authority** (as `perf step --stage campaign`): the campaign probe approves
//!   under CLEAR; replay, shadow and live never do.
use std::path::{Path, PathBuf};
use std::time::Instant;

use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;

use super::ablation::{AblationArm, ArmConfig, load_arm_config};
use crate::dump::{DumpSource, LakeMonths, compute_elapsed_ms};
use crate::perf::campaign::{CampaignPolicies, CampaignProbe};
use crate::replay::manifest::{RunWindow, compute_config_hash, read_history_start};
use crate::replay::{ReplayError, ReplayPolicies, RunPlan, compute_grid_closes, run_window_with};

pub mod fixture;
pub mod lines;
pub mod probe;
pub mod registry;

use fixture::compute_fixture_hash;
use lines::{
    ArmCheckLine, CHECK_SCHEMA, CHECK_SUMMARY_SCHEMA, CheckReport, CheckSummary, CountDeltas,
    RunDigest, WindowSummary,
};
use probe::{DecisionSink, ThesisProbe};
use registry::{
    C70_10_RANGE_WINDOW, C70_10_WINDOW, CheckWindow, FILL_DEPENDENT, PENDING_80, find_listed,
    select_judging_window,
};

/// Tag of the combined config hash (decisions in the module docs).
pub const CONFIG_HASH_TAG: &str = "crypto.v3.AblationConfig.v1";

/// Inputs of `ablation check`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AblationCheckCommand {
    /// `config/v3/ablation/` (every `arm_*.toml`, name order).
    pub arms_dir: PathBuf,
    pub lake_root: PathBuf,
    pub ledger: PathBuf,
    pub mmr_table: PathBuf,
}

/// The combined config hash (module docs).
pub fn compute_arm_config_hash(config: &ArmConfig) -> Result<Digest32, ReplayError> {
    let sections: Vec<(String, String)> = config
        .section_hashes
        .iter()
        .map(|(section, digest)| (section.clone(), digest.to_hex()))
        .collect();
    Ok(canonical_digest(CONFIG_HASH_TAG, &sections)?)
}

fn refuse(detail: String) -> ReplayError {
    ReplayError::Manifest {
        rule: "ablation check",
        detail,
    }
}

/// The plan, window and lake source of `window` (holdout read guard as `perf step`).
fn plan_window(
    command: &AblationCheckCommand,
    window: &CheckWindow,
) -> Result<(RunPlan, RunWindow, DumpSource, HoldoutLedger), ReplayError> {
    let tick = Px(1);
    let plan = RunPlan {
        venue: window.venue,
        stfs: window.stfs.to_vec(),
        tick,
        trend_bars: window.trend_bars,
        config_hash: compute_config_hash(tick, window.trend_bars)?,
    };
    let grid = window.stfs.first().copied().unwrap_or(Tf::H1);
    let (first, _) = compute_grid_closes(grid, window.from_us, window.to_us)?;
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let history_start = read_history_start(&command.ledger, window.symbol, first)?;
    ledger.validate_read(window.symbol, history_start.0, window.to_us)?;
    ledger.validate_evaluation(window.symbol, window.from_us, window.to_us)?;
    let run = RunWindow {
        symbol: window.symbol,
        from_us: window.from_us,
        to_us: window.to_us,
        history_start,
    };
    let source = DumpSource {
        venue: window.venue,
        symbol: window.symbol,
        lake_root: command.lake_root.clone(),
        ledger: command.ledger.clone(),
        from_us: window.from_us,
        to_us: window.to_us,
    };
    Ok((plan, run, source, ledger))
}

/// Shared inputs of every run of one window.
struct CheckContext<'a> {
    name: &'static str,
    plan: RunPlan,
    window: RunWindow,
    lake: LakeMonths<'a>,
    mmr_table: &'a Path,
}

fn run_arm(ctx: &CheckContext<'_>, config: &ArmConfig) -> Result<RunDigest, ReplayError> {
    let set = &config.policies;
    let replay = ReplayPolicies {
        map: set.map,
        lsm: set.lsm,
        trend: set.trend,
        scenario: set.scenario,
        context: set.context,
    };
    let campaign = CampaignPolicies {
        risk: set.risk,
        reservation: set.reservation,
        sizing: set.sizing,
    };
    let probe =
        CampaignProbe::load_with(ctx.mmr_table, ctx.plan.venue, ctx.window.symbol, campaign)?;
    let mut sink = DecisionSink::new(probe, ThesisProbe::new(set.thesis));
    run_window_with(&ctx.plan, &ctx.window, &ctx.lake, &[], &mut sink, &replay)?;
    if let Some(failure) = sink.failure.take() {
        return Err(refuse(failure));
    }
    Ok(RunDigest {
        decision_hash: sink.combined.head().to_hex(),
        scenario_hash: sink.scenario_chain.head().to_hex(),
        campaign_hash: sink.campaign_chain.head().to_hex(),
        thesis_hash: sink.thesis_chain.head().to_hex(),
        counts: sink.counts,
    })
}

/// One arm file: its loaded config (or the validator refusal) and hashes.
struct LoadedArm {
    file: String,
    config: Result<ArmConfig, String>,
    config_hash: Option<Digest32>,
    fixture_hash: Option<Digest32>,
}

impl LoadedArm {
    fn key(&self) -> Option<(AblationArm, &'static str)> {
        let variant = self.config.as_ref().ok()?.variant?;
        Some((variant.arm, variant.name))
    }

    /// Runs on `window`: every arm on the primary window, the axis arms on their own.
    fn runs_on(&self, window: &CheckWindow) -> bool {
        window.name == C70_10_WINDOW.name
            || self
                .key()
                .is_some_and(|key| select_judging_window(key.0).name == window.name)
    }
}

/// The baseline's identities.
struct Baseline {
    config: ArmConfig,
    config_hash: Digest32,
    fixture_hash: Digest32,
}

fn load_arms(files: Vec<(String, String)>) -> Result<Vec<LoadedArm>, ReplayError> {
    let mut arms = Vec::new();
    for (file, text) in files {
        let config = load_arm_config(&text).map_err(|error| error.to_string());
        let (config_hash, fixture_hash) = match &config {
            Ok(config) => (
                Some(compute_arm_config_hash(config)?),
                Some(compute_fixture_hash(&config.policies).map_err(|e| refuse(e.to_string()))?),
            ),
            Err(_) => (None, None),
        };
        arms.push(LoadedArm {
            file,
            config,
            config_hash,
            fixture_hash,
        });
    }
    Ok(arms)
}

/// Status and reason of an arm run on its judging window (module docs).
fn evaluate_status(
    key: (AblationArm, &'static str),
    config_differs: bool,
    run: &Result<RunDigest, ReplayError>,
    decision_differs: bool,
    fixture_differs: bool,
) -> (&'static str, Option<String>) {
    let with = |status, reason: &str| (status, Some(reason.to_string()));
    if let Err(error) = run {
        return ("FAIL", Some(format!("run: {error}")));
    }
    if !config_differs {
        return with("FAIL", "config hash equals the baseline's");
    }
    if decision_differs {
        return ("PASS", None);
    }
    if let Some(reason) = find_listed(FILL_DEPENDENT, key) {
        return if fixture_differs {
            with("PASS_FIXTURE+PENDING_REAL(80%)", reason)
        } else {
            with(
                "FAIL",
                "fill-dependent arm: fixture hash equals the baseline's",
            )
        };
    }
    if let Some(reason) = find_listed(PENDING_80, key) {
        return with("PENDING(80%)", reason);
    }
    with("FAIL", "decision hash equals the baseline's")
}

fn build_baseline_line(name: &'static str, base: &Baseline, digest: &RunDigest) -> ArmCheckLine {
    ArmCheckLine {
        schema: CHECK_SCHEMA,
        window: name,
        file: "BASELINE".to_string(),
        arm: None,
        variant: None,
        status: "BASELINE",
        reason: None,
        validators: "OK".to_string(),
        config_hash: Some(base.config_hash.to_hex()),
        config_differs: false,
        decisions: Some(digest.clone()),
        decision_differs: false,
        fixture_hash: Some(base.fixture_hash.to_hex()),
        fixture_differs: false,
        deltas: None,
    }
}

/// One arm on one window.
fn check_arm(
    ctx: &CheckContext<'_>,
    arm: &LoadedArm,
    base: (&Baseline, &RunDigest),
) -> ArmCheckLine {
    let mut line = ArmCheckLine {
        schema: CHECK_SCHEMA,
        window: ctx.name,
        file: arm.file.clone(),
        arm: arm.key().map(|k| k.0.number()),
        variant: arm.key().map(|k| k.1),
        status: "FAIL",
        reason: Some("validators".to_string()),
        validators: "OK".to_string(),
        config_hash: arm.config_hash.map(|hash| hash.to_hex()),
        config_differs: arm
            .config_hash
            .is_some_and(|hash| hash != base.0.config_hash),
        decisions: None,
        decision_differs: false,
        fixture_hash: arm.fixture_hash.map(|hash| hash.to_hex()),
        fixture_differs: arm
            .fixture_hash
            .is_some_and(|hash| hash != base.0.fixture_hash),
        deltas: None,
    };
    let (config, key) = match (&arm.config, arm.key()) {
        (Ok(config), Some(key)) => (config, key),
        (Err(error), _) => {
            line.validators = error.clone();
            return line;
        }
        (Ok(_), None) => return line,
    };
    let run = run_arm(ctx, config);
    line.decision_differs = run
        .as_ref()
        .is_ok_and(|digest| digest.decision_hash != base.1.decision_hash);
    let (status, reason) = if select_judging_window(key.0).name == ctx.name {
        evaluate_status(
            key,
            line.config_differs,
            &run,
            line.decision_differs,
            line.fixture_differs,
        )
    } else {
        let judged = select_judging_window(key.0).name;
        (
            "INFO",
            Some(format!("judged on {judged} (axis-presence window)")),
        )
    };
    (line.status, line.reason) = (status, reason);
    line.deltas = run
        .as_ref()
        .ok()
        .map(|digest| CountDeltas::compute(&digest.counts, &base.1.counts));
    line.decisions = run.ok();
    line
}

/// The baseline and the arms that run on `window` (module docs).
fn check_window(
    command: &AblationCheckCommand,
    window: &CheckWindow,
    arms: &[LoadedArm],
    base: &Baseline,
    lines: &mut Vec<ArmCheckLine>,
) -> Result<WindowSummary, ReplayError> {
    let (plan, run_window, source, ledger) = plan_window(command, window)?;
    let ctx = CheckContext {
        name: window.name,
        plan,
        window: run_window,
        lake: LakeMonths::open(&source, &ledger)?,
        mmr_table: &command.mmr_table,
    };
    let baseline_run = run_arm(&ctx, &base.config)?;
    lines.push(build_baseline_line(window.name, base, &baseline_run));
    let mut runs = 1;
    for arm in arms.iter().filter(|arm| arm.runs_on(window)) {
        lines.push(check_arm(&ctx, arm, (base, &baseline_run)));
        runs += 1;
    }
    Ok(WindowSummary {
        name: window.name,
        venue: venue_name(window.venue),
        symbol: window.symbol.code(),
        from_us: window.from_us,
        to_us: window.to_us,
        stfs: window.stfs.to_vec(),
        trend_bars: window.trend_bars,
        runs,
    })
}

/// `arm_*.toml` of `dir`, name order.
pub fn read_arm_files(dir: &Path) -> Result<Vec<(String, String)>, ReplayError> {
    let io = |source| ReplayError::Io {
        path: dir.to_path_buf(),
        source,
    };
    let mut files = Vec::new();
    for entry in std::fs::read_dir(dir).map_err(io)? {
        let path = entry.map_err(io)?.path();
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or_default()
            .to_string();
        if name.starts_with("arm_") && name.ends_with(".toml") {
            let text = std::fs::read_to_string(&path).map_err(|source| ReplayError::Io {
                path: path.clone(),
                source,
            })?;
            files.push((name, text));
        }
    }
    files.sort();
    Ok(files)
}

/// Runs the check (module docs).
pub fn execute_ablation_check(command: &AblationCheckCommand) -> Result<CheckReport, ReplayError> {
    let started = Instant::now();
    let arms = load_arms(read_arm_files(&command.arms_dir)?)?;
    let config = ArmConfig::baseline().map_err(|error| refuse(error.to_string()))?;
    let base = Baseline {
        config_hash: compute_arm_config_hash(&config)?,
        fixture_hash: compute_fixture_hash(&config.policies).map_err(|e| refuse(e.to_string()))?,
        config,
    };
    let mut lines = Vec::new();
    let mut windows = Vec::new();
    for window in [C70_10_WINDOW, C70_10_RANGE_WINDOW] {
        windows.push(check_window(command, &window, &arms, &base, &mut lines)?);
    }
    let judged: Vec<&ArmCheckLine> = lines
        .iter()
        .filter(|line| !matches!(line.status, "BASELINE" | "INFO"))
        .collect();
    let count = |prefix: &str| {
        judged
            .iter()
            .filter(|l| l.status.starts_with(prefix))
            .count()
    };
    let summary = CheckSummary {
        schema: CHECK_SUMMARY_SCHEMA,
        windows,
        arms: judged.len(),
        pass: judged.iter().filter(|l| l.status == "PASS").count(),
        pass_fixture_pending_real: count("PASS_FIXTURE"),
        pending: count("PENDING("),
        fail: count("FAIL"),
        authority: "CLEAR (measurement only; genesis is KILL_ENTRIES)",
        elapsed_ms: compute_elapsed_ms(started),
    };
    Ok(CheckReport { lines, summary })
}
