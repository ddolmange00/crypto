mod kernel_fixture;

use crypto_domain::ids::{CampaignId, ViewId};
use crypto_domain::level::EpisodeGeom;
use crypto_domain::num::Ts;
use crypto_domain::scenario::ScenarioCard;
use crypto_runtime::kernel::state::snapshot::{
    CampaignSnapshotLimits, CampaignStateSnapshot, TargetPinSnapshot,
};
use crypto_runtime::kernel::state::{BlueSkyTarget, CampaignState, TargetPin};
use crypto_shadow::protection::ProtectionSnapshotLimits;
use kernel_fixture::*;

fn limits() -> CampaignSnapshotLimits {
    CampaignSnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
        protection: ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    }
}

fn snapshot() -> Fallible<(crypto_runtime::kernel::KernelConfig, CampaignStateSnapshot)> {
    let config = synthetic_config()?;
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 1_000_000,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let c = state.campaigns[&CAMPAIGN].clone();
    let s = c.capture_snapshot(Ts(SYNTH_START), limits())?;
    Ok((config, s))
}

#[test]
fn exact_float_and_nondefault_management_memory_survive_wire() -> Fallible<()> {
    let (config, snapshot) = snapshot()?;
    let mut original = CampaignState::restore_snapshot_checked(
        snapshot,
        Ts(SYNTH_START),
        &config.policies.protection,
        limits(),
    )?;
    let mut geometry = *original.geometry;
    geometry.a_f64 = 1.234_567_891_234_568;
    original.geometry = EpisodeGeom::try_from(geometry)?;
    let mut card = original.card.clone().into_fields();
    card.pinned_geometry = Some(original.geometry);
    card.evidence_score_f64 = -0.12345678912345678;
    original.card = ScenarioCard::try_from(card)?;
    original.pending_stop = Some(crypto_campaign::ratchet::PendingRealtimeStop {
        px: px(98.5),
        expected_version: 1,
        effective_from: Ts(SYNTH_START + MINUTE),
    });
    original.mgmt.checkpoint = Some(crypto_campaign::checkpoint::CheckpointState {
        extensions: 1,
        reduce_used: true,
        due_bars: 12,
    });
    original.mgmt.target_reached = true;
    original.mgmt.last_proof_at = Some(Ts(SYNTH_START));
    original.mgmt.htf_flip_seen = Some(Ts(SYNTH_START));
    original.htf_latch = true;
    original.mgmt.scenario_change_refusal = Some("PIN_KEPT".into());
    original.mgmt.package_refusal = Some("UNKNOWN_INPUT".into());
    original.mgmt.package_permissions =
        Some(crypto_scenario::bundle::management::ManagementPermissions::DENIED);
    original.mgmt.blocking_inside = Some([original.entry_view].into_iter().collect());
    original.target = Some(TargetPin {
        view_id: ViewId {
            sub_index: 1,
            ..original.entry_view
        },
        zone: original.card.anchor_zone,
        eps: px(0.25),
    });
    original.mgmt.pyramid_retest = Some((1, original.card.anchor_zone));
    let bytes = serde_json::to_vec(&original.capture_snapshot(Ts(SYNTH_START), limits())?)?;
    let restored = CampaignState::restore_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        Ts(SYNTH_START),
        &config.policies.protection,
        limits(),
    )?;
    assert_eq!(
        restored.geometry.a_f64.to_bits(),
        original.geometry.a_f64.to_bits()
    );
    assert_eq!(
        restored.card.evidence_score_f64.to_bits(),
        original.card.evidence_score_f64.to_bits()
    );
    assert_eq!(restored.mgmt, original.mgmt);
    assert_eq!(restored.pending_stop, original.pending_stop);
    assert_eq!(restored.target, original.target);
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot(Ts(SYNTH_START), limits())?)?,
        bytes
    );
    Ok(())
}

/// L-3 (2026-10-14): the BLUE_SKY target survives the wire, is absent from snapshots that never
/// set it (older snapshots read), and never sits beside a view pin.
#[test]
fn blue_sky_target_survives_wire_and_is_refused_beside_a_pin() -> Fallible<()> {
    let (config, snapshot) = snapshot()?;
    assert!(
        serde_json::to_value(&snapshot)?["mgmt"]
            .get("blue_sky")
            .is_none()
    );
    let mut original = CampaignState::restore_snapshot_checked(
        snapshot,
        Ts(SYNTH_START),
        &config.policies.protection,
        limits(),
    )?;
    original.target = None;
    original.mgmt.blue_sky = Some(BlueSkyTarget {
        px: px(107.5),
        approach_due: true,
    });
    let sky = original.capture_snapshot(Ts(SYNTH_START), limits())?;
    let bytes = serde_json::to_vec(&sky)?;
    let restored = CampaignState::restore_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        Ts(SYNTH_START),
        &config.policies.protection,
        limits(),
    )?;
    assert_eq!(restored.mgmt, original.mgmt);
    assert_eq!(restored.target, None);
    let mut both = sky.clone();
    both.target = Some(TargetPinSnapshot {
        view_id: both.entry_view,
        zone: original.card.anchor_zone,
        eps: px(0.25),
    });
    let mut zero = sky;
    if let Some(b) = zero.mgmt.blue_sky.as_mut() {
        b.px = crypto_domain::num::Px(0);
    }
    for (bad, rule) in [
        (both, "a view pin or a BLUE_SKY target, not both"),
        (zero, "BLUE_SKY target price"),
    ] {
        let error = CampaignState::restore_snapshot_checked(
            bad,
            Ts(SYNTH_START),
            &config.policies.protection,
            limits(),
        )
        .err()
        .ok_or("refused")?;
        assert!(error.to_string().contains(rule), "{error}");
    }
    Ok(())
}

#[test]
fn mixed_owners_cursor_reuse_future_and_missing_protection_are_refused() -> Fallible<()> {
    let (config, valid) = snapshot()?;
    let mut cases = Vec::new();
    let mut bad = valid.clone();
    bad.geometry.a_bits = 2.0_f64.to_bits();
    cases.push(bad);
    let mut bad = valid.clone();
    bad.ledger.campaign_id = CampaignId(90);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.pin.card_revision.0 += 1;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.next_reservation = 1;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.next_reservation = 0;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.protection_book = None;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.opened_at = Some(Ts(SYNTH_START + 1));
    cases.push(bad);
    let mut bad = valid.clone();
    bad.mgmt.last_proof_at = Some(Ts(SYNTH_START + 1));
    cases.push(bad);
    let mut bad = valid.clone();
    bad.stages_filled.push(bad.stages_filled[0]);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.mgmt.blocking_inside = Some(vec![bad.entry_view, bad.entry_view]);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.ledger.layers[0].last_filled_at = Ts(SYNTH_START + 1);
    cases.push(bad);
    for (index, bad) in cases.into_iter().enumerate() {
        assert!(
            CampaignState::restore_snapshot_checked(
                bad,
                Ts(SYNTH_START),
                &config.policies.protection,
                limits()
            )
            .is_err(),
            "case {index}"
        );
    }
    assert!(
        CampaignState::restore_snapshot_checked(
            valid.clone(),
            Ts(SYNTH_START + 1),
            &config.policies.protection,
            limits()
        )
        .is_err()
    );
    let mut small = limits();
    small.max_entries = 0;
    assert!(
        CampaignState::restore_snapshot_checked(
            valid,
            Ts(SYNTH_START),
            &config.policies.protection,
            small
        )
        .is_err()
    );
    Ok(())
}
