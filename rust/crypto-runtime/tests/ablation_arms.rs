//! Ablation arms ①~⑱ as config variants — no code branches (PLAN I30 C70-10 · §1-7 수용 "절제 arm
//! ①~⑱ 각 config 변형이 NUMERIC 경계를 통과하고 기본값과 다른 decision hash를 냄"; STRATEGY §10
//! EVID-00 절제 축 · 튜닝 규약; §12 PARAM-00 · R07-a; ARCHITECTURE §5-6 · §5-7; T135 analogue).
//!
//! Fast half of the acceptance: (a) every arm file passes its owners' validators, (b) its config
//! hash differs from the baseline's. The real-window decision hash (c) is
//! `crypto-runtime ablation check --window C70_10` (`crypto_runtime::config::check`).
//!
//! The fixture tape runs the campaign/scenario decisions whose inputs an arm key feeds without a
//! replay (PYRAMID eligibility, card target plan, card gate, `manage_decide` on R7 ·
//! T1_NEAR_REJECT · REJECT · APPROACH fixtures) and chains the outputs (`DecisionChain` with a
//! fixed RunKey, so only the decisions differ). It is the only decision evidence for the
//! management arms before the 80 % shadow fills. Variants whose keys the tape does not read are
//! listed in [`NOT_IN_TAPE`] with where they act; the assertion is exact both ways.
use std::collections::BTreeSet;

use crypto_campaign::manage::{ManageReason, manage_decide};
use crypto_domain::campaign::{ExitReason, ManageAction};
use crypto_runtime::config::ablation::{
    AblationArm, AblationError, ArmConfig, REGISTRY, build_arm_config, load_arm_config,
};
use crypto_runtime::config::check::compute_arm_config_hash;
use crypto_runtime::config::check::fixture::{build_manage_fixtures, compute_fixture_hash};
use crypto_runtime::config::check::registry::{AXIS_RANGE_ARMS, FILL_DEPENDENT, PENDING_80};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

macro_rules! arm_file {
    ($name:literal) => {
        (
            $name,
            include_str!(concat!("../../../config/v3/ablation/", $name)),
        )
    };
}

/// Every file of `config/v3/ablation/`.
const ARM_FILES: &[(&str, &str)] = &[
    arm_file!("arm_01_h4_h1_only.toml"),
    arm_file!("arm_02_off.toml"),
    arm_file!("arm_03_single_entry.toml"),
    arm_file!("arm_04_no_pyramid.toml"),
    arm_file!("arm_05_fixed_40_60.toml"),
    arm_file!("arm_06_m3.toml"),
    arm_file!("arm_07_a.toml"),
    arm_file!("arm_07_b.toml"),
    arm_file!("arm_07_lower_tf_trail.toml"),
    arm_file!("arm_08_one_bar.toml"),
    arm_file!("arm_09_mid_one_close.toml"),
    arm_file!("arm_10_lower_half.toml"),
    arm_file!("arm_10_peg_0_35.toml"),
    arm_file!("arm_10_peg_0_50.toml"),
    arm_file!("arm_10_retest_hold_confirm.toml"),
    arm_file!("arm_11_i.toml"),
    arm_file!("arm_12_off.toml"),
    arm_file!("arm_13_half_resting.toml"),
    arm_file!("arm_14_churn_on.toml"),
    arm_file!("arm_14_major_only.toml"),
    arm_file!("arm_14_tau_inf.toml"),
    arm_file!("arm_15_minus_0_10a.toml"),
    arm_file!("arm_15_plus_0_25w.toml"),
    arm_file!("arm_16_raw_width.toml"),
    arm_file!("arm_17_exit.toml"),
    arm_file!("arm_18_secondary.toml"),
    arm_file!("arm_20_funding_off.toml"),
    arm_file!("arm_21_providers_off.toml"),
    arm_file!("arm_22_micro_off.toml"),
    arm_file!("arm_23_liquidation_off.toml"),
    arm_file!("arm_24_event_window_off.toml"),
    arm_file!("arm_25_macro_regime_off.toml"),
    arm_file!("arm_26_macro_surprise_off.toml"),
    arm_file!("arm_27_text_layer_off.toml"),
    arm_file!("arm_28_options_off.toml"),
    arm_file!("arm_29_cross_venue_off.toml"),
];

/// Variants whose keys the fixture tape does not read (decision hash = baseline), and where they act.
const NOT_IN_TAPE: &[(AblationArm, &str, &str)] = &[
    (
        AblationArm::MapHigherLevels,
        "H4_H1_ONLY",
        "crypto-map views (ablation check)",
    ),
    (AblationArm::StfManagement, "M3", "PENDING(80%)"),
    (AblationArm::RunnerRule, "LOWER_TF_TRAIL", "PENDING(80%)"),
    (
        AblationArm::RejectionThesis,
        "ONE_BAR",
        "crypto-scenario thesis (ablation check)",
    ),
    (
        AblationArm::AcceptanceThesis,
        "MID_ONE_CLOSE",
        "crypto-scenario thesis (ablation check)",
    ),
    (AblationArm::PricePlacement, "LOWER_HALF", "PENDING(80%)"),
    (
        AblationArm::PricePlacement,
        "RETEST_HOLD_CONFIRM",
        "PENDING(80%)",
    ),
    (
        AblationArm::RDenominator,
        "I",
        "crypto-campaign sizing (ablation check)",
    ),
    (
        AblationArm::MapDensity,
        "TAU_INF",
        "crypto-map blocking (ablation check)",
    ),
    (
        AblationArm::MapDensity,
        "CHURN_ON",
        "crypto-map blocking (ablation check)",
    ),
    (
        AblationArm::MapDensity,
        "MAJOR_ONLY",
        "crypto-map blocking (ablation check)",
    ),
    (
        AblationArm::ZoneGeometry,
        "RAW_WIDTH",
        "crypto-map views · LSM ε (ablation check)",
    ),
    (
        AblationArm::ContextFunding,
        "OFF",
        "crypto-runtime replay context: FUNDING capability · fund_rate (ablation check)",
    ),
    (
        AblationArm::ContextProviders,
        "OFF",
        "crypto-runtime replay context: RF3 · RF4 · RF6 card evidence (ablation check)",
    ),
    (
        AblationArm::ContextMicro,
        "OFF",
        "crypto-runtime replay context: micro card evidence (ablation check)",
    ),
    (
        AblationArm::ContextLiquidation,
        "OFF",
        "crypto-runtime replay context: liquidation map LIQ_PRESSURE card evidence (ablation check)",
    ),
    (
        AblationArm::ContextEventWindow,
        "OFF",
        "crypto-runtime macro context: D-30 windows (card tag, campaign probe; kernel T85 in tests/event_window_kernel.rs)",
    ),
    (
        AblationArm::ContextMacroRegime,
        "OFF",
        "crypto-runtime macro context: MACRO_REGIME card evidence (ablation check)",
    ),
    (
        AblationArm::ContextMacroSurprise,
        "OFF",
        "crypto-runtime macro context: MACRO_SURPRISE card evidence (ablation check; tests/macro_context.rs)",
    ),
    (
        AblationArm::ContextText,
        "OFF",
        "crypto-runtime replay context: EVENT_IMPACT card evidence · text_fallback capability (ablation check; tests/text_context.rs)",
    ),
    (
        AblationArm::ContextOptions,
        "OFF",
        "crypto-runtime replay context: VOL_REGIME · OPTIONS_GAMMA card evidence (ablation check; tests/options_cross_venue_context.rs)",
    ),
    (
        AblationArm::ContextCrossVenue,
        "OFF",
        "crypto-runtime replay context: CROSS_VENUE card evidence (ablation check; tests/options_cross_venue_context.rs)",
    ),
];

fn loaded() -> Vec<(&'static str, Result<ArmConfig, AblationError>)> {
    ARM_FILES
        .iter()
        .map(|(name, text)| (*name, load_arm_config(text)))
        .collect()
}

fn key_of(config: &ArmConfig) -> Fallible<(AblationArm, &'static str)> {
    let variant = config.variant.ok_or("an arm file loads a variant")?;
    Ok((variant.arm, variant.name))
}

#[test]
fn every_file_is_a_registered_variant_and_the_registry_covers_arms_1_to_18_and_20_to_29()
-> TestResult {
    let mut seen = BTreeSet::new();
    for (name, result) in loaded() {
        let config = result.map_err(|error| format!("{name}: {error}"))?;
        let key = key_of(&config)?;
        assert!(
            name.starts_with(&format!("arm_{:02}_", key.0.number())),
            "{name} is named after its arm"
        );
        assert!(seen.insert(key), "{name}: one file per variant");
    }
    let registered: BTreeSet<_> = REGISTRY.iter().map(|v| (v.arm, v.name)).collect();
    assert_eq!(seen, registered);
    let arms: BTreeSet<u8> = registered.iter().map(|(arm, _)| arm.number()).collect();
    assert_eq!(arms, (1..=18).chain(20..=29).collect());
    Ok(())
}

#[test]
fn every_arm_variant_passes_the_owners_numeric_bounds() {
    for (name, result) in loaded() {
        assert!(result.is_ok(), "{name}: {:?}", result.err());
    }
}

#[test]
fn every_loaded_arm_has_its_own_config_hash() -> TestResult {
    let baseline = ArmConfig::baseline()?;
    let baseline_hash = compute_arm_config_hash(&baseline)?;
    let mut hashes = BTreeSet::new();
    for (name, result) in loaded() {
        let config = result?;
        assert_ne!(config.section_hashes, baseline.section_hashes, "{name}");
        let hash = compute_arm_config_hash(&config)?;
        assert_ne!(hash, baseline_hash, "{name}: combined config hash");
        assert!(hashes.insert(hash), "{name}: distinct");
    }
    Ok(())
}

#[test]
fn the_check_lists_name_registered_variants_once_and_fill_dependent_arms_change_the_tape()
-> TestResult {
    let registered: BTreeSet<_> = REGISTRY.iter().map(|v| (v.arm, v.name)).collect();
    let mut seen = BTreeSet::new();
    for (arm, variant, reason) in FILL_DEPENDENT.iter().chain(PENDING_80) {
        assert!(registered.contains(&(*arm, *variant)), "{arm:?} {variant}");
        assert!(
            seen.insert((*arm, *variant)),
            "{arm:?} {variant} in one list once"
        );
        assert!(!reason.is_empty());
    }
    assert!(
        AXIS_RANGE_ARMS
            .iter()
            .all(|arm| registered.iter().any(|(a, _)| a == arm))
    );
    let baseline = compute_fixture_hash(&ArmConfig::baseline()?.policies)?;
    for (arm, variant, _) in FILL_DEPENDENT {
        let variant = REGISTRY
            .iter()
            .find(|v| (v.arm, v.name) == (*arm, *variant))
            .ok_or("registered")?;
        let config = build_arm_config(variant)?;
        assert_ne!(compute_fixture_hash(&config.policies)?, baseline, "{arm:?}");
    }
    Ok(())
}

#[test]
fn tape_arms_change_the_fixture_decision_hash_and_the_not_in_tape_list_is_exact() -> TestResult {
    let baseline = compute_fixture_hash(&ArmConfig::baseline()?.policies)?;
    let mut pending = Vec::new();
    for (name, result) in loaded() {
        let Ok(config) = result else { continue };
        let key = key_of(&config)?;
        if compute_fixture_hash(&config.policies)? == baseline {
            pending.push(key);
        } else {
            assert!(
                !NOT_IN_TAPE.iter().any(|p| (p.0, p.1) == key),
                "{name} now changes decisions: take it off NOT_IN_TAPE"
            );
        }
    }
    pending.sort();
    let mut listed: Vec<_> = NOT_IN_TAPE.iter().map(|p| (p.0, p.1)).collect();
    listed.sort();
    assert_eq!(pending, listed);
    Ok(())
}

#[test]
fn arm_17_is_the_r7_exit_switch_read_by_manage_and_the_policy_path_never_exits() -> TestResult {
    let baseline = ArmConfig::baseline()?.policies;
    let r7 = &build_manage_fixtures(&baseline)[0];
    let policy = manage_decide(r7, &baseline.management)?;
    assert!(policy.set_htf_latch);
    assert!(!policy.bundle.actions.contains(&ManageAction::Exit), "D-38");
    let arm17 = ARM_FILES
        .iter()
        .find(|(name, _)| name.starts_with("arm_17_"))
        .ok_or("arm 17 file")?;
    let arm = manage_decide(r7, &load_arm_config(arm17.1)?.policies.management)?;
    assert_eq!(arm.reason, ManageReason::HtfReversal);
    assert_eq!(
        arm.bundle.exit.map(|cause| cause.reason),
        Some(ExitReason::HtfReversal)
    );
    Ok(())
}

#[test]
fn files_outside_the_registry_floats_and_forbidden_keys_are_refused() {
    let refuse = |text: &str| load_arm_config(text).err();
    let other_value =
        "[arm]\nid = 17\nvariant = \"EXIT\"\n\n[mgmt]\nr7_action = \"THESIS_DEGRADE\"\n";
    assert!(matches!(
        refuse(other_value),
        Some(AblationError::NotRegistered { .. })
    ));
    let second_axis = "[arm]\nid = 12\nvariant = \"OFF\"\n\n[mgmt]\nr7_action = \"EXIT\"\n\n\
                       [mgmt.near_reject]\nenabled = false\n";
    assert!(matches!(
        refuse(second_axis),
        Some(AblationError::NotRegistered { .. })
    ));
    let float = "[arm]\nid = 10\nvariant = \"PEG_0_35\"\n\n[exec]\npeg_cap = 0.35\n";
    assert!(matches!(refuse(float), Some(AblationError::Toml(_))));
    let forbidden = "[arm]\nid = 2\nvariant = \"OFF\"\n\n[manual_kill]\nenabled = false\n";
    assert!(matches!(
        refuse(forbidden),
        Some(AblationError::ForbiddenKey { .. })
    ));
    let unknown =
        "[arm]\nid = 2\nvariant = \"OFF\"\n\n[card]\nroom_gate = false\nroom_min_r = \"0.6\"\n";
    assert!(matches!(
        refuse(unknown),
        Some(AblationError::UnknownKey(_))
    ));
    assert!(matches!(
        refuse("[card]\nroom_gate = false\n"),
        Some(AblationError::ArmHeader)
    ));
}
