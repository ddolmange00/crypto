//! Explicit resident source, storage and memory budgets. No runtime path or authority from env.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use crypto_data::barrier::BarrierPolicy;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::producers::StreamLimits;
use serde::{Deserialize, Serialize};

use super::{ResidentPolicy, refuse};
use crate::kernel::{FaultPlan, KernelPolicies};
use crate::live::policy::LivePolicy;
use crate::live::recorder::{RecorderPolicy, inputs::DecisionInputPolicy};
use crate::replay::{ReplayError, kernel_run::KernelRunSpec};

const MAX_CONFIG_BYTES: u64 = 128 << 10;
/// # unverified initial: fixed-capacity storage indices only, never native trading/history state.
pub(super) const CHECKPOINT_REUSE_INDEX_BYTES: usize = 16 << 20;

fn initial_margin_source_limit() -> usize {
    crate::kernel::INITIAL_MARGIN_SOURCE_LIMIT
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResidentConfig {
    pub schema: String,
    pub name: String,
    pub seed_at_us: i64,
    pub history_starts_us: BTreeMap<Symbol, i64>,
    pub stfs: Vec<Tf>,
    pub trend_bars: u32,
    pub tick_e8: i64,
    pub lake_root: PathBuf,
    pub holdout_ledger: PathBuf,
    pub mmr_table: PathBuf,
    pub strategies_root: PathBuf,
    pub registry_manifest: PathBuf,
    pub storage_policy: PathBuf,
    pub architecture: PathBuf,
    pub ledger_path: PathBuf,
    pub genesis_path: PathBuf,
    pub origin_path: PathBuf,
    pub checkpoint_root: PathBuf,
    pub checkpoint_directory: String,
    pub readmodel_root: PathBuf,
    pub control_inbox: PathBuf,
    pub stream: StreamLimits,
    pub max_pending_events: usize,
    pub max_pending_bytes: usize,
    pub retained_minutes: usize,
    pub checkpoint_every_us: i64,
    pub max_checkpoint_file_bytes: u64,
    pub max_checkpoint_tokens: u64,
    pub max_snapshot_entries: usize,
    #[serde(default = "initial_margin_source_limit")]
    pub margin_source_limit: usize,
    pub max_snapshot_text_bytes: usize,
}


/// The resident's live cut barrier: the REST 1m poll runs at +8 s (`RestPollPolicy`), so the
/// barrier closes when every bar arrived or at +12 s (8 s + 4 s fetch budget). The replay identity
/// keeps `BarrierPolicy::INITIAL` (3 s); live Tapes record their actual `closed_at`.
pub const LIVE_BARRIER: BarrierPolicy = BarrierPolicy {
    barrier_timeout: crypto_domain::num::Dur(12 * crypto_domain::num::Dur::SECOND.0),
};

impl ResidentConfig {
    /// Validate a report destination through existing ancestors without creating it.
    /// Canonical Windows paths and ordinary absolute paths name the same owned root.
    pub fn validate_report_path(root: &Path, path: &Path) -> Result<PathBuf, ReplayError> {
        let root = root.canonicalize().map_err(refuse)?;
        confine_path(&root, path)
    }

    pub fn read(path: &Path, root: &Path) -> Result<Self, ReplayError> {
        let mut config = Self::read_config(path)?;
        let root = root.canonicalize().map_err(refuse)?;
        config.bind_paths(|path| confine_path(&root, path))?;
        Ok(config)
    }

    /// Read caller-trusted resource ceilings with the same bounded parser. Configured source
    /// paths remain inert strings: this does not resolve paths or authorize source loading.
    pub fn read_resource_config(path: &Path) -> Result<Self, ReplayError> {
        Self::read_config(path)
    }

    /// Bind current original paths and pin the exact bounded bytes used by the parser.
    /// The external source inspection must recheck this pin before publishing its report.
    pub fn read_source_config_pin(
        path: &Path,
        root: &Path,
    ) -> Result<(Self, String, u64), ReplayError> {
        use std::io::Read;
        let file = std::fs::File::open(path).map_err(refuse)?;
        let mut reader =
            crypto_store::retention::HashingReader::new(file.take(MAX_CONFIG_BYTES + 1));
        let mut bytes = Vec::new();
        reader.read_to_end(&mut bytes).map_err(refuse)?;
        let mut config = Self::decode_config(&bytes)?;
        let (sha256, length) = reader.finish().map_err(refuse)?;
        let root = root.canonicalize().map_err(refuse)?;
        config.bind_paths(|path| confine_path(&root, path))?;
        Ok((
            config,
            crypto_domain::canonical::encode_hex(&sha256),
            length,
        ))
    }

    /// Read a pinned replica without probing any original filesystem ancestor.
    /// The configured paths still name the immutable origin, never the replica namespace.
    pub fn read_with_cold_replica(
        origin: &Path,
        root: &Path,
        replica: &crypto_store::retention::CheckedColdReplica,
    ) -> Result<Self, ReplayError> {
        replica.read_root(root).map_err(refuse)?;
        let path = replica.read_file(origin).map_err(refuse)?;
        let mut config = Self::read_config(&path)?;
        config.bind_paths(|path| confine_origin_path(root, path))?;
        Ok(config)
    }

    fn read_config(path: &Path) -> Result<Self, ReplayError> {
        use std::io::Read;
        let mut bytes = Vec::new();
        std::fs::File::open(path)
            .map_err(refuse)?
            .take(MAX_CONFIG_BYTES + 1)
            .read_to_end(&mut bytes)
            .map_err(refuse)?;
        Self::decode_config(&bytes)
    }

    fn decode_config(bytes: &[u8]) -> Result<Self, ReplayError> {
        if bytes.len() as u64 > MAX_CONFIG_BYTES {
            return Err(refuse("resident config byte limit"));
        }
        let config: Self =
            toml::from_str(std::str::from_utf8(bytes).map_err(refuse)?).map_err(refuse)?;
        config.validate()?;
        Ok(config)
    }

    fn bind_paths(
        &mut self,
        mut bind: impl FnMut(&Path) -> Result<PathBuf, ReplayError>,
    ) -> Result<(), ReplayError> {
        let config = self;
        for path in [
            &mut config.lake_root,
            &mut config.holdout_ledger,
            &mut config.mmr_table,
            &mut config.strategies_root,
            &mut config.registry_manifest,
            &mut config.storage_policy,
            &mut config.architecture,
            &mut config.ledger_path,
            &mut config.genesis_path,
            &mut config.origin_path,
            &mut config.checkpoint_root,
            &mut config.readmodel_root,
            &mut config.control_inbox,
        ] {
            *path = bind(path)?;
        }
        let distinct = [
            &config.ledger_path,
            &config.genesis_path,
            &config.origin_path,
            &config.control_inbox,
        ];
        if distinct
            .into_iter()
            .collect::<std::collections::BTreeSet<_>>()
            .len()
            != distinct.len()
        {
            return Err(refuse("resident writer/source paths alias"));
        }
        Ok(())
    }

    fn validate(&self) -> Result<(), ReplayError> {
        if self.schema != "crypto.v3.resident.v1"
            || self.name.trim().is_empty()
            || self.name.len() > 128
            || self.seed_at_us < 0
            || self.history_starts_us.keys().copied().collect::<Vec<_>>() != CORE_SYMBOLS
            || self
                .history_starts_us
                .values()
                .any(|t| *t < 0 || *t >= self.seed_at_us)
            || self.stfs.is_empty()
            || self.stfs.windows(2).any(|w| w[0] >= w[1])
            || self
                .stfs
                .iter()
                // Base lanes only. A 15m lane is opt-in per package binding (D-50): the resident
                // adds it from the registry's active `scenario_tfs` (`compute_run_stfs`).
                .any(|tf| !matches!(tf, Tf::H1 | Tf::H4 | Tf::D1))
            || self.trend_bars == 0
            || self.tick_e8 <= 0
            || self.checkpoint_every_us <= 0
            || self.max_checkpoint_file_bytes < 65536
            || self.max_checkpoint_tokens < 4096
            || self.max_snapshot_entries == 0
            || self.margin_source_limit == 0
            || self.margin_source_limit > self.max_snapshot_entries
            || self.max_snapshot_text_bytes == 0
            || self.max_pending_events == 0
            || self.max_pending_bytes == 0
            || self.retained_minutes == 0
            || self.checkpoint_directory.is_empty()
            || self.checkpoint_directory.contains(['\\', ':'])
            || self.checkpoint_directory.starts_with('/')
            || self
                .checkpoint_directory
                .split('/')
                .any(|p| p.is_empty() || p == "." || p == "..")
        {
            return Err(refuse("invalid resident config/schema/resource bounds"));
        }
        Ok(())
    }

    pub fn spec(&self) -> KernelRunSpec {
        let mut policies = KernelPolicies::v3_initial();
        policies.margin_source_limit = self.margin_source_limit;
        KernelRunSpec {
            name: self.name.clone(),
            venue: Venue::BinanceUm,
            symbols: CORE_SYMBOLS.to_vec(),
            from_us: self.seed_at_us,
            to_us: self.seed_at_us,
            stfs: self.stfs.clone(),
            trend_bars: self.trend_bars,
            tick: Px(self.tick_e8),
            lake_root: self.lake_root.clone(),
            ledger: self.holdout_ledger.clone(),
            mmr_table: self.mmr_table.clone(),
            strategies_root: self.strategies_root.clone(),
            registry_manifest: self.registry_manifest.clone(),
            clear_at: None,
            policies,
            faults: FaultPlan::default(),
            injection: None,
        }
    }

    pub fn policy(&self) -> ResidentPolicy {
        let recorder = RecorderPolicy::initial();
        ResidentPolicy {
            stream: self.stream,
            inputs: DecisionInputPolicy {
                barrier: LIVE_BARRIER,
                max_pending_events: self.max_pending_events,
                max_pending_bytes: self.max_pending_bytes,
                retained_minutes: self.retained_minutes,
                official_mark_window: recorder.mark_official_window,
                mark_close_grace: recorder.rollup_close_grace,
            },
            live: LivePolicy::initial(),
            recorder,
        }
    }

    pub fn starts(&self) -> BTreeMap<Symbol, Ts> {
        self.history_starts_us
            .iter()
            .map(|(symbol, at)| (*symbol, Ts(*at)))
            .collect()
    }
}

fn confine_origin_path(root: &Path, path: &Path) -> Result<PathBuf, ReplayError> {
    // Unlike Components, this preserves a raw parent segment before Windows join can erase it.
    if path
        .as_os_str()
        .as_encoded_bytes()
        .split(|byte| *byte == b'/' || (cfg!(windows) && *byte == b'\\'))
        .any(|part| part == b"..")
    {
        return Err(refuse("resident path escapes original repository"));
    }
    let mut resolved = if path.is_absolute() {
        PathBuf::new()
    } else {
        root.to_path_buf()
    };
    for component in path.components() {
        match component {
            std::path::Component::CurDir => {}
            std::path::Component::ParentDir => {
                return Err(refuse("resident path escapes original repository"));
            }
            component => resolved.push(component.as_os_str()),
        }
    }
    if !resolved.starts_with(root) {
        return Err(refuse("resident path escapes original repository"));
    }
    Ok(resolved)
}

/// Resolve each existing ancestor before allowing creation below it; links cannot escape root.
fn confine_path(root: &Path, path: &Path) -> Result<PathBuf, ReplayError> {
    let path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        root.join(path)
    };
    if path
        .components()
        .any(|p| matches!(p, std::path::Component::ParentDir))
    {
        return Err(refuse("resident path escapes repository"));
    }
    let mut existing = path.as_path();
    let mut suffix = Vec::new();
    while !existing.try_exists().map_err(refuse)? {
        suffix.push(
            existing
                .file_name()
                .ok_or_else(|| refuse("invalid resident path"))?
                .to_owned(),
        );
        existing = existing
            .parent()
            .ok_or_else(|| refuse("resident ancestor missing"))?;
    }
    let mut resolved = existing.canonicalize().map_err(refuse)?;
    if !resolved.starts_with(root) {
        return Err(refuse("resident path link escapes repository"));
    }
    for part in suffix.into_iter().rev() {
        resolved.push(part);
    }
    Ok(resolved)
}
