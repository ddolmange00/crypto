//! The SemanticFingerprint of a kernel replay (ARCHITECTURE §5-7 SemanticFingerprint · RunKey;
//! `super::kernel_run` module docs "Identity").
//!
//! Sections of `config_hashes`: the four serde policy sections (map, LSM, trend, scenario — the
//! `config_hash` field rule of `super::manifest`), the `policy_delta` section when the other
//! policy owners differ from §12 ([`POLICY_DELTA_TAG`]), the kernel shape (sTFs, trend window, tick,
//! venue), the context switches (`super::context`, PLAN I38-a) and, for a contract vector, the
//! map injection, and — with a macro switch on — the macro section (artifact digests of the lake's
//! `macro/` files and the D-30 / regime / surprise constants, PLAN I38-c · I38-f) and — with the
//! TEXT switch on — a digest of the run's classification outbox rows (PLAN I38-d) and — with the
//! options/cross-venue switches on — the Deribit DVOL/GEX artifact digest and vol-regime constants,
//! and the Coinbase-vs-Binance premium artifact digest and threshold (PLAN I38-e). Policies without a
//! serde form enter as their version names with the engine version (the bump handle, T38).
//!
//! Capability mask = the declared tier of the run: the bar TFs READY, BOOK MISSING (no historical
//! book), FUNDING · TRADE · POSITIONING · MACRO_CALENDAR · MACRO_DAILY · MACRO_SURPRISE · TEXT ·
//! OPTIONS_DVOL · OPTIONS_GAMMA · CROSS_VENUE_PREMIUM = `LAKE_COVERAGE` when a context switch reads
//! them (READY exactly where the lake's series covers a step, `super::context`), else MISSING.
use std::collections::BTreeMap;

use crypto_domain::capability::CapabilityState;
use crypto_domain::fingerprint::SemanticFingerprint;
use crypto_domain::ids::{Digest32, canonical_digest};
use serde::Serialize;

use super::ReplayError;
use super::context::cross_venue_ctx::CrossVenueIdentity;
use super::context::macro_ctx::MacroIdentity;
use super::context::options_ctx::OptionsIdentity;
use super::context::text_ctx::TextContext;
use super::kernel_run::{KERNEL_ENGINE_VERSION, KernelRunSpec};
use crate::kernel::KernelPolicies;

/// Hash tag of a serde policy section.
pub const POLICY_SECTION_TAG: &str = "crypto.v3.PolicySection.v1";

fn digest_section<T: Serialize>(name: &str, value: &T) -> Result<(String, Digest32), ReplayError> {
    Ok((
        name.to_string(),
        canonical_digest(POLICY_SECTION_TAG, value)?,
    ))
}

/// Hash tag of the `policy_delta` section.
pub const POLICY_DELTA_TAG: &str = "crypto.v3.KernelPolicyDelta.v1";

/// The kernel policies outside the serde sections (entry, thesis, risk, reservation, sizing,
/// management, checkpoint, PYRAMID), as their `Debug` text.
fn format_policy_delta(p: &KernelPolicies) -> String {
    format!(
        "{:?}|{:?}|{:?}|{:?}|{:?}|{:?}|{:?}|{:?}|{:?}",
        p.entry,
        p.thesis,
        p.risk,
        p.reservation,
        p.sizing,
        p.management,
        p.checkpoint,
        p.pyramid,
        p.market_input
    )
}

/// The `policy_delta` section: present only when [`format_policy_delta`] differs from the §12
/// initial policies (an R07-a grid row or an arm on those owners,
/// `crate::config::ablation::grid`), so the baseline identity is unchanged — the default-off
/// switch rule of `super::manifest` — while two runs with different owner values never share a
/// RunKey.
fn digest_policy_delta(p: &KernelPolicies) -> Result<Option<Digest32>, ReplayError> {
    let text = format_policy_delta(p);
    if text == format_policy_delta(&KernelPolicies::v3_initial()) {
        return Ok(None);
    }
    Ok(Some(canonical_digest(POLICY_DELTA_TAG, &text)?))
}

/// `config_hashes` of `spec` (module docs).
fn build_config_hashes(
    spec: &KernelRunSpec,
    macro_identity: &MacroIdentity,
    text_identity: &Option<String>,
    options_identity: &OptionsIdentity,
    cross_venue_identity: &CrossVenueIdentity,
) -> Result<BTreeMap<String, Digest32>, ReplayError> {
    let p = &spec.policies;
    let shape = (
        spec.stfs.clone(),
        spec.trend_bars,
        spec.tick.0,
        format!("{:?}", spec.venue),
    );
    let mut hashes: BTreeMap<String, Digest32> = [
        digest_section("map", &p.map)?,
        digest_section("lsm", &p.lsm)?,
        digest_section("trend", &p.trend)?,
        digest_section("scenario", &p.scenario)?,
        digest_section("context", &p.context)?,
        digest_section("margin_source_limit", &p.margin_source_limit)?,
        (
            "kernel".to_string(),
            canonical_digest("crypto.v3.KernelShape.v1", &shape)?,
        ),
    ]
    .into_iter()
    .collect();
    if p.context.event_window || p.context.macro_regime || p.context.macro_surprise {
        let (name, digest) = digest_section("macro", macro_identity)?;
        hashes.insert(name, digest);
    }
    if let Some(digest_hex) = text_identity {
        let (name, digest) = digest_section("text", digest_hex)?;
        hashes.insert(name, digest);
    }
    if p.context.options_context {
        let (name, digest) = digest_section("options", options_identity)?;
        hashes.insert(name, digest);
    }
    if p.context.cross_venue_context {
        let (name, digest) = digest_section("cross_venue", cross_venue_identity)?;
        hashes.insert(name, digest);
    }
    if let Some(identity) = &macro_identity.data_axes {
        let (name, digest) = digest_section("i47_slow", identity)?;
        hashes.insert(name, digest);
    }
    if let Some(identity) = &cross_venue_identity.oi_aggregate {
        let (name, digest) = digest_section("oi_aggregate", identity)?;
        hashes.insert(name, digest);
    }
    if let Some(digest) = digest_policy_delta(p)? {
        hashes.insert("policy_delta".to_string(), digest);
    }
    if let Some((stf, injection)) = &spec.injection {
        let zones: Vec<(String, i64, i64, String, bool)> = injection
            .zones
            .iter()
            .map(|z| {
                (
                    format!("{:016x}", z.level_id.0),
                    z.lo.0,
                    z.hi.0,
                    format!("{:?}", z.grade),
                    z.blocking,
                )
            })
            .collect();
        let trend = injection.trend.map(|t| format!("{t:?}"));
        hashes.insert(
            "injection".to_string(),
            canonical_digest(
                "crypto.v3.MapInjection.v1",
                &(format!("{stf:?}"), zones, trend),
            )?,
        );
    }
    Ok(hashes)
}

/// The capability mask of `spec` (module docs): `(capability, state)` pairs in mask order, the
/// input of `capability_mask_hash`.
pub fn build_capability_mask(spec: &KernelRunSpec) -> Vec<(String, String)> {
    let capabilities = super::inputs::build_capabilities(CapabilityState::Missing);
    let mut mask: Vec<(String, String)> = capabilities
        .bars
        .iter()
        .map(|(tf, state)| (format!("{tf:?}"), format!("{state:?}")))
        .collect();
    let switches = spec.policies.context;
    let tier = |on: bool| if on { "LAKE_COVERAGE" } else { "MISSING" };
    for (name, state) in [
        ("BOOK", "MISSING"),
        ("FUNDING", tier(switches.funding)),
        ("TRADE", tier(switches.providers || switches.micro)),
        ("POSITIONING", tier(switches.providers)),
        ("MACRO_CALENDAR", tier(switches.event_window)),
        ("MACRO_DAILY", tier(switches.macro_regime)),
        ("MACRO_SURPRISE", tier(switches.macro_surprise)),
        ("TEXT", tier(switches.text_layer)),
        ("OPTIONS_DVOL", tier(switches.options_context)),
        ("OPTIONS_GAMMA", tier(switches.options_context)),
        ("CROSS_VENUE_PREMIUM", tier(switches.cross_venue_context)),
    ] {
        mask.push((name.to_string(), state.to_string()));
    }
    // Default-OFF axes add no legacy mask entries, preserving base fingerprint bytes.
    for (name, on) in [
        ("FEAR_GREED", switches.sentiment),
        ("STABLECOIN_SUPPLY", switches.liquidity),
        ("CFTC_TFF", switches.cot),
        ("OI_AGGREGATE", switches.oi_aggregate),
    ] {
        if on {
            mask.push((name.to_string(), tier(true).to_string()));
        }
    }
    mask
}

/// The SemanticFingerprint of `spec` (module docs).
pub fn build_fingerprint(
    spec: &KernelRunSpec,
    package_set_hash: Digest32,
    macro_identity: &MacroIdentity,
    text_ctx: &TextContext,
    options_identity: &OptionsIdentity,
    cross_venue_identity: &CrossVenueIdentity,
) -> Result<SemanticFingerprint, ReplayError> {
    let text_identity = text_ctx.identity();
    let mask = build_capability_mask(spec);
    let capability_mask_hash = canonical_digest("crypto.v3.CapabilityMask.v1", &mask)?;
    let version = |name: &str| format!("{name}:v3_initial:{KERNEL_ENGINE_VERSION}");
    let ordering = crypto_domain::envelope::ORDERING_CONTRACT_VERSION;
    Ok(SemanticFingerprint {
        engine_version: KERNEL_ENGINE_VERSION.to_string(),
        domain_schema_hash: canonical_digest("crypto.v3.DomainSchema.v1", &ordering)?,
        map_policy_version: version("map"),
        lsm_policy_version: version("lsm"),
        trend_policy_version: version("trend"),
        scenario_policy_version: version("scenario"),
        recipe_set_hash: package_set_hash,
        campaign_policy_version: version("campaign"),
        execution_model_version: version("shadow"),
        cost_model_version: version("costs"),
        config_hashes: build_config_hashes(
            spec,
            macro_identity,
            &text_identity,
            options_identity,
            cross_venue_identity,
        )?,
        calibration_versions: BTreeMap::new(),
        numeric_contract_version: "crypto.v3.numeric.v1".to_string(),
        time_contract_version: "crypto.v3.time.v1".to_string(),
        ordering_contract_version: ordering.to_string(),
        latency_model_version: "replay.pit.v1".to_string(),
        capability_mask_hash,
        calibration_set_hash: Digest32([0; 32]),
    })
}
