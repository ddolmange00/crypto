//! PLAN I27 C50-08 (package schema, compiler, the nine D-19 recipe packages) and C50-10 (a new
//! Tier A package needs no core change). Behaviour against STRATEGY §5 PB-CORE / SC-CORE, §15.
use std::collections::BTreeSet;

use crypto_domain::canonical::tagged_hash;
use crypto_domain::ids::Digest32;
use crypto_domain::level::{LevelEventKind, LsmPhase};
use crypto_domain::scenario::CardVariant;
use crypto_domain::trigger::TriggerEventKind;
use crypto_scenario::recipe::{
    CampaignCommonBounds, PACKAGE_TAG, RecipeCatalog, RecipeError, compile_package,
    load_frozen_package,
};
use serde_json::Value;

macro_rules! package {
    ($id:literal) => {
        (
            $id,
            include_str!(concat!(
                "../../../strategies/packages/",
                $id,
                "/1.0.0/strategy.toml"
            )),
        )
    };
}

/// The nine D-19 recipes (STRATEGY §15 "트리거 레시피로 흡수 9").
const D19: [(&str, &str); 9] = [
    package!("A"),
    package!("A5"),
    package!("A6"),
    package!("B"),
    package!("BM2"),
    package!("C1"),
    package!("C2"),
    package!("L1"),
    package!("S"),
];
const EXTRA: &str = include_str!("fixtures/recipe_extra/strategy.toml");
const SCHEMA: &str = include_str!("../../../strategies/schema/strategy_package.v1.json");
const BASE: &str = D19[8].1;

fn variants(names: &[&str]) -> Result<BTreeSet<CardVariant>, serde_json::Error> {
    names
        .iter()
        .map(|name| serde_json::from_value(Value::String((*name).to_string())))
        .collect()
}

#[test]
fn every_d19_package_compiles_to_one_deterministic_frozen_form() {
    for (id, text) in D19 {
        let first = compile_package(text).unwrap_or_else(|e| panic!("{id}: {e}"));
        let second = compile_package(text).unwrap();
        assert_eq!(first.frozen, second.frozen, "{id}");
        assert_eq!(first.manifest, second.manifest, "{id}");
        assert_eq!(first.manifest.id.0, id);
        assert_eq!(first.manifest.version, "1.0.0");
        // The fingerprint is the tagged hash of the frozen bytes (§5-6), so the manifest pins them.
        assert_eq!(
            first.manifest.fingerprint,
            Digest32(tagged_hash(PACKAGE_TAG, &first.frozen))
        );
        let loaded = load_frozen_package(&first.frozen, &CampaignCommonBounds::INITIAL).unwrap();
        assert_eq!(loaded, first.package, "{id}");
    }
}

#[test]
fn d19_recipes_map_onto_the_canon_cards_and_never_name_a_retired_weapon() {
    // STRATEGY §5 SC-CORE 하위 변형 table and §15 rows; where they disagree the package records
    // 미확인 (A6 RF, BM2 SX, C1 RB excluded; B SX-A and L1 SB-S/RF-U/RF-R included).
    let expected = [
        ("A", &["SB-R"][..]),
        ("A5", &["SB-R"]),
        ("A6", &["SX-A"]),
        ("B", &["RB-R", "SX-A"]),
        ("BM2", &["RB-R"]),
        ("C1", &["SX-A"]),
        ("C2", &["SX-A", "RB-R"]),
        ("L1", &["SB-R", "SB-S", "RF-R", "RF-U"]),
        ("S", &["SB-R", "RF-R"]),
    ];
    let retired = [
        "BM1", "BM3", "L2", "L3", "L4", "R_gex", "RF1", "RF3", "RF4", "RF6",
    ];
    for ((id, text), (expected_id, names)) in D19.iter().zip(expected) {
        assert_eq!(*id, expected_id);
        let package = compile_package(text).unwrap().package;
        assert_eq!(package.scope.variants, variants(names).unwrap(), "{id}");
        for weapon in &package.lineage.weapons {
            assert!(
                !retired
                    .iter()
                    .any(|name| weapon.starts_with(&format!("{name}_"))),
                "{id} names retired or evidence weapon {weapon}"
            );
        }
    }
}

/// The refusal of `text`; a package that compiles yields `None`.
fn compile_error(text: &str) -> Option<RecipeError> {
    compile_package(text).err()
}

fn replaced(from: &str, to: &str) -> String {
    assert!(BASE.contains(from), "base package lacks `{from}`");
    BASE.replacen(from, to, 1)
}

#[test]
fn toml_float_is_refused() {
    let text = replaced("width_a = \"0.5\"", "width_a = 0.5");
    assert!(matches!(
        compile_error(&text),
        Some(RecipeError::ConfigTree(_))
    ));
}

#[test]
fn card_owned_fields_are_refused_anywhere() {
    // PB-CORE: targets, pair card, alignment tag, I and E belong to the ScenarioCard.
    for (from, to) in [
        ("[scope]\n", "[scope]\nalignment = \"WITH\"\n"),
        ("[management]\n", "[management]\nemergency_px = \"100\"\n"),
        ("[pyramid]\n", "[pyramid]\ntargets = [\"T1\"]\n"),
    ] {
        let error = compile_error(&replaced(from, to)).unwrap();
        assert!(
            matches!(error, RecipeError::CardOwnedKey { .. }),
            "{to}: {error}"
        );
    }
}

#[test]
fn predicates_outside_the_closed_vocabulary_are_refused() {
    let text = replaced(
        "predicate = { trigger = \"SWEEP_RECLAIM\" }",
        "predicate = { trigger = \"MOMENTUM_BURST\" }",
    );
    assert!(matches!(
        compile_error(&text),
        Some(RecipeError::Shape { .. })
    ));
    let text = replaced(
        "predicate = { trigger = \"SWEEP_RECLAIM\" }",
        "predicate = \"rsi < 30\"",
    );
    assert!(matches!(
        compile_error(&text),
        Some(RecipeError::Shape { .. })
    ));
}

#[test]
fn policy_deltas_only_tighten() {
    let tighter = replaced(
        "[policy_delta]\n",
        "[policy_delta]\npyramid_allowed = false\n",
    );
    // S declares no pyramid event (미확인), so forbidding pyramids is a pure tightening.
    compile_package(&tighter).unwrap();
    let looser = replaced(
        "[policy_delta]\n",
        "[policy_delta]\npyramid_allowed = true\n",
    );
    assert!(matches!(
        compile_error(&looser),
        Some(RecipeError::Loosening { .. })
    ));
    let common = CampaignCommonBounds::INITIAL.max_pyramid_adds;
    let more_adds = replaced(
        "[policy_delta]\n",
        &format!("[policy_delta]\nmax_pyramid_adds = {}\n", common + 1),
    );
    assert!(matches!(
        compile_error(&more_adds),
        Some(RecipeError::Loosening { .. })
    ));
    let unknown_knob = replaced("[policy_delta]\n", "[policy_delta]\nmax_adds = 3\n");
    assert!(matches!(
        compile_error(&unknown_knob),
        Some(RecipeError::Shape { .. })
    ));
}

#[test]
fn build_zone_may_narrow_but_not_widen_the_common_bound() {
    compile_package(&replaced("width_a = \"0.5\"", "width_a = \"0.25\"")).unwrap();
    let wider = replaced("width_a = \"0.5\"", "width_a = \"0.51\"");
    assert!(matches!(
        compile_error(&wider),
        Some(RecipeError::Loosening { .. })
    ));
}

#[test]
fn default_disabled_no_retest_variants_are_refused() {
    // D-31: RB-C / SX-C only in an experiment arm.
    let text = replaced(
        "card_kinds = [\"SC-SB\", \"SC-RF\"]\nvariants = [\"SB-R\", \"RF-R\"]",
        "card_kinds = [\"SC-SB\", \"SC-RF\", \"SC-RB\"]\nvariants = [\"SB-R\", \"RF-R\", \"RB-C\"]",
    );
    assert!(matches!(
        compile_error(&text),
        Some(RecipeError::Loosening { .. })
    ));
}

#[test]
fn a_stage_can_only_be_fed_by_an_event_the_sc_core_table_qualifies() {
    let text = replaced(
        "stage = \"SCOUT\"\nany_of = [\"scout_sweep_reclaim_1m\", \"scout_sweep_return_1m\"]",
        "stage = \"SCOUT\"\nany_of = [\"scout_sweep_reclaim_1m\", \"scout_sweep_return_1m\", \"confirm_held\"]",
    );
    let error = compile_error(&text).unwrap();
    assert!(
        matches!(
            error,
            RecipeError::Rule {
                rule: "sc_core.stage_table",
                ..
            }
        ),
        "{error}"
    );
}

#[test]
fn every_stage_is_fed_or_explicitly_skipped() {
    let text = replaced(
        "\n[[stages.feeds]]\nstage = \"CONVICTION\"\nany_of = [\"swing_k_trail\"]\n",
        "\n",
    );
    let error = compile_error(&text).unwrap();
    assert!(
        matches!(
            error,
            RecipeError::Rule {
                rule: "pb_core.no_blank",
                ..
            }
        ),
        "{error}"
    );
}

#[test]
fn hard_invalidations_are_exactly_the_pair_fire_rule() {
    // Dropping part of the thesis death loosens the exit.
    let dropped = replaced(
        "hard_invalidations = [\"hard_accept_against\", \"hard_retest_reject\", \"hard_retest_hold\"]",
        "hard_invalidations = [\"hard_accept_against\", \"hard_retest_hold\"]",
    );
    assert!(matches!(
        compile_error(&dropped),
        Some(RecipeError::Loosening { .. })
    ));
    // A weapon disqualifier as an exit is not a pair-fire event (MGMT-00, §14-8 D37).
    let extra = replaced(
        "hard_invalidations = [\"hard_accept_against\", \"hard_retest_reject\", \"hard_retest_hold\"]",
        "hard_invalidations = [\"hard_accept_against\", \"hard_retest_reject\", \"hard_retest_hold\", \"anchor_risk\"]",
    );
    let error = compile_error(&extra).unwrap();
    assert!(
        matches!(
            error,
            RecipeError::Rule {
                rule: "mgmt.hard_invalidation",
                ..
            }
        ),
        "{error}"
    );
}

#[test]
fn freezing_hashes_parsed_values_not_source_bytes() {
    let base = compile_package(BASE).unwrap();
    let respelled = compile_package(&replaced("width_a = \"0.5\"", "width_a = \"0.50\"")).unwrap();
    assert_eq!(base.frozen, respelled.frozen);
    assert_eq!(base.manifest.fingerprint, respelled.manifest.fingerprint);
    assert_ne!(base.manifest.source_hash, respelled.manifest.source_hash);
    let crlf = compile_package(&BASE.replace('\n', "\r\n")).unwrap();
    assert_eq!(base.manifest.source_hash, crlf.manifest.source_hash);
}

#[test]
fn a_frozen_file_that_is_not_canonical_is_refused() {
    let compiled = compile_package(BASE).unwrap();
    let value: Value = serde_json::from_slice(&compiled.frozen).unwrap();
    let pretty = serde_json::to_vec_pretty(&value).unwrap();
    let error = load_frozen_package(&pretty, &CampaignCommonBounds::INITIAL).unwrap_err();
    assert!(matches!(error, RecipeError::NotCanonical { .. }));
}

#[test]
fn an_extra_tier_a_package_loads_through_the_same_api() {
    // C50-10: a package unknown to the code base compiles, loads and is offered to its variant.
    let mut catalog = RecipeCatalog::default();
    for (_, text) in D19 {
        catalog.insert(compile_package(text).unwrap()).unwrap();
    }
    let extra = compile_package(EXTRA).unwrap();
    let loaded = load_frozen_package(&extra.frozen, &CampaignCommonBounds::INITIAL).unwrap();
    assert_eq!(loaded, extra.package);
    catalog.insert(extra.clone()).unwrap();
    assert_eq!(catalog.len(), 10);
    assert!(
        catalog.insert(extra).is_err(),
        "a published version is immutable"
    );
    let spring: Vec<String> = catalog
        .recipes_for_variant(CardVariant::SbS)
        .into_iter()
        .map(|id| id.0)
        .collect();
    assert_eq!(spring, ["L1", "ZZ_SYNTH_SPRING"]);
    assert!(catalog.fetch("ZZ_SYNTH_SPRING", "0.1.0").is_some());
}

fn resolve<'a>(schema: &'a Value, node: &'a Value) -> &'a Value {
    match node.get("$ref").and_then(Value::as_str) {
        Some(reference) => {
            let name = reference.trim_start_matches("#/$defs/");
            resolve(schema, &schema["$defs"][name])
        }
        None => node,
    }
}

/// `value` conforms to the schema subset this file uses (closed objects, all keys required,
/// enum/const, arrays, one-key oneOf) — the schema mirrors the Rust contract.
fn check_schema(schema: &Value, node: &Value, value: &Value, path: &str) -> Result<(), String> {
    let node = resolve(schema, node);
    if let Some(branches) = node.get("oneOf").and_then(Value::as_array) {
        let key = value
            .as_object()
            .and_then(|map| map.keys().next())
            .ok_or(format!("{path}: oneOf value is not a one-key object"))?;
        let branch = branches
            .iter()
            .find(|branch| branch["properties"].get(key).is_some())
            .ok_or(format!("{path}: no oneOf branch for {key}"))?;
        return check_schema(schema, branch, value, path);
    }
    if let Some(allowed) = node.get("enum").and_then(Value::as_array) {
        assert!(
            allowed.contains(value),
            "{path}: {value} not in schema enum"
        );
    }
    if let Some(constant) = node.get("const") {
        assert_eq!(constant, value, "{path}");
    }
    match value {
        Value::Object(map) => {
            assert_eq!(
                node["additionalProperties"],
                Value::Bool(false),
                "{path}: open object"
            );
            let properties = node["properties"]
                .as_object()
                .ok_or(format!("{path}: schema node has no properties"))?;
            let keys: BTreeSet<&String> = map.keys().collect();
            assert_eq!(
                keys,
                properties.keys().collect(),
                "{path}: keys differ from schema"
            );
            let required: BTreeSet<&str> = node["required"]
                .as_array()
                .ok_or(format!("{path}: schema node has no required list"))?
                .iter()
                .filter_map(Value::as_str)
                .collect();
            assert_eq!(
                required,
                map.keys().map(String::as_str).collect(),
                "{path}: required"
            );
            for (key, item) in map {
                check_schema(schema, &properties[key], item, &format!("{path}.{key}"))?;
            }
        }
        Value::Array(items) => {
            for (index, item) in items.iter().enumerate() {
                check_schema(schema, &node["items"], item, &format!("{path}[{index}]"))?;
            }
        }
        _ => {}
    }
    Ok(())
}

#[test]
fn json_schema_mirrors_the_package_contract() {
    let schema: Value = serde_json::from_str(SCHEMA).unwrap();
    for text in D19.iter().map(|(_, text)| *text).chain([EXTRA]) {
        let compiled = compile_package(text).unwrap();
        let frozen: Value = serde_json::from_slice(&compiled.frozen).unwrap();
        check_schema(&schema, &schema, &frozen, "$").unwrap();
    }
    // Every predicate enum value of the schema is a value of the domain vocabulary.
    for (name, parse) in [
        (
            "trigger_event",
            (|v| serde_json::from_value::<TriggerEventKind>(v).is_ok()) as fn(Value) -> bool,
        ),
        ("level_event", |v| {
            serde_json::from_value::<LevelEventKind>(v).is_ok()
        }),
        ("lsm_phase", |v| {
            serde_json::from_value::<LsmPhase>(v).is_ok()
        }),
    ] {
        for value in schema["$defs"][name]["enum"].as_array().unwrap() {
            assert!(
                parse(value.clone()),
                "schema {name} value {value} is not in the domain enum"
            );
        }
    }
}
