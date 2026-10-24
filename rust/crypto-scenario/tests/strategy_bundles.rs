//! Full bundle compiler contracts. All inputs are declarations/fixtures; no lake, ledger or runtime.
use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::ids::Digest32;
use crypto_domain::strategy::{AvailablePrimitives, PackageRef, Primitive};
use crypto_scenario::bundle::compile::BUNDLE_IR_TAG;
use crypto_scenario::bundle::expression::{Expression, Fact, Instruction};
use crypto_scenario::bundle::source::{BundleDeclaration, EntryBinding, ManagementBinding};
use crypto_scenario::bundle::{BundleCatalog, CompiledBundle, compile_bundle, load_frozen_bundle};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use serde_json::Value;
use std::collections::BTreeSet;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const A: &str = include_str!("../../../strategies/packages/REFERENCE_A/0.1.0/bundle.toml");
const B: &str = include_str!("../../../strategies/packages/REFERENCE_B/0.1.0/bundle.toml");
macro_rules! recipe {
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
const RECIPES: [(&str, &str); 9] = [
    recipe!("A"),
    recipe!("A5"),
    recipe!("A6"),
    recipe!("B"),
    recipe!("BM2"),
    recipe!("C1"),
    recipe!("C2"),
    recipe!("L1"),
    recipe!("S"),
];

fn catalog() -> Fallible<RecipeCatalog> {
    let mut result = RecipeCatalog::default();
    for (_, text) in RECIPES {
        result.insert(compile_package(text)?)?;
    }
    Ok(result)
}
fn compile(text: &str) -> Fallible<CompiledBundle> {
    Ok(compile_bundle(
        text,
        &catalog()?,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}
fn declaration(text: &str) -> Fallible<BundleDeclaration> {
    let table: toml::Table = text.parse()?;
    Ok(serde_json::from_value(serde_json::to_value(table)?)?)
}
fn compile_changed(change: impl FnOnce(&mut BundleDeclaration)) -> Fallible<CompiledBundle> {
    let mut source = declaration(A)?;
    change(&mut source);
    compile(&toml::to_string(&source)?)
}

#[test]
fn a_b_preserve_all_sections_and_are_canonical_reproducible_complete_bodies() -> Fallible<()> {
    let mut hashes = BTreeSet::new();
    for text in [A, B] {
        let first = compile(text)?;
        let second = compile(&format!("# unrelated comment\n{text}"))?;
        assert_eq!(first.frozen(), second.frozen());
        assert_eq!(
            first.manifest().content_hash,
            second.manifest().content_hash
        );
        assert_eq!(
            first.manifest().ir_hash,
            Digest32(tagged_hash(BUNDLE_IR_TAG, first.frozen()))
        );
        assert_ne!(first.manifest().source_hash, second.manifest().source_hash);
        assert_eq!(first.ir().declaration, declaration(text)?);
        assert!(!first.ir().regime.instructions.is_empty());
        assert!(!first.ir().scenario.create.instructions.is_empty());
        assert_eq!(first.ir().entry.len(), 3);
        assert_eq!(first.ir().management.len(), 1);
        assert!(!first.ir().conditions.is_empty());
        let loaded = load_frozen_bundle(
            first.frozen(),
            &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::v3_initial(),
        )?;
        assert_eq!(first.ir(), loaded.ir());
        assert_eq!(loaded.manifest().source_hash, None);
        hashes.insert(first.manifest().content_hash);
    }
    assert_eq!(hashes.len(), 2);
    assert_eq!(
        compile(A)?.manifest().content_hash,
        compile(&A.replace("\"1.2\"", "\"1.20\""))?
            .manifest()
            .content_hash
    );
    Ok(())
}

#[test]
fn every_existing_recipe_is_adapted_without_losing_stage_or_management_semantics() -> Fallible<()> {
    let catalog = catalog()?;
    for (id, _) in RECIPES {
        let old = catalog.fetch(id, "1.0.0").ok_or("recipe")?;
        let mut source = declaration(A)?;
        source.id = format!("ADAPTED_{id}");
        source.recipes = vec![PackageRef {
            key: crypto_domain::strategy::PackageKey {
                id: id.to_string(),
                version: "1.0.0".to_string(),
            },
            content_hash: old.manifest.fingerprint,
        }];
        source.scope.variants = old.package.scope.variants.clone();
        source.scope.scenario_tfs = old.package.scope.scenario_tfs.clone();
        source.entry.stages = old
            .package
            .stages
            .feeds
            .iter()
            .map(|feed| EntryBinding {
                recipe_id: id.to_string(),
                stage: feed.stage,
                when: Expression::Fact(Fact::Always(true)),
            })
            .collect();
        source.management.bindings = vec![ManagementBinding {
            recipe_id: id.to_string(),
            build_when: Expression::Fact(Fact::Always(true)),
            pyramid_when: Expression::Fact(Fact::Always(true)),
            promote_when: Expression::Fact(Fact::Always(true)),
            replan_when: Expression::Fact(Fact::Always(true)),
        }];
        let bundle = compile_bundle(
            &toml::to_string(&source)?,
            &catalog,
            &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::v3_initial(),
        )?;
        let adapted = bundle.ir().recipes.get(id).ok_or("adapted")?;
        assert_eq!(
            adapted.package, old.package,
            "all original axes/parameters remain owned by this recipe"
        );
        let names = |indices: &[u32]| -> Fallible<Vec<String>> {
            indices
                .iter()
                .map(|index| {
                    Ok(bundle
                        .ir()
                        .conditions
                        .get(*index as usize)
                        .ok_or("index")?
                        .condition
                        .id
                        .clone())
                })
                .collect()
        };
        for feed in &old.package.stages.feeds {
            assert_eq!(
                names(adapted.stages.get(&feed.stage).ok_or("feed")?)?,
                feed.any_of
            );
        }
        let axes = &adapted.axes;
        let management = &old.package.management;
        for (resolved, original) in [
            (&axes.hard_invalidations, &management.hard_invalidations),
            (
                &axes.emergency_invalidations,
                &management.emergency_invalidations,
            ),
            (&axes.soft_disqualifiers, &management.soft_disqualifiers),
            (&axes.add_blockers, &management.add_blockers),
            (&axes.continuation_proofs, &management.continuation_proofs),
        ] {
            assert_eq!(names(resolved)?, *original);
        }
    }
    Ok(())
}

#[test]
fn missing_sections_unknown_keys_and_forbidden_authority_fail_instead_of_inheriting() -> Fallible<()>
{
    for field in [
        "regime",
        "scenario",
        "entry",
        "management",
        "compatibility",
        "verification",
    ] {
        let mut table: toml::Table = A.parse()?;
        table.remove(field);
        assert!(
            compile(&toml::to_string(&table)?).is_err(),
            "missing {field}"
        );
    }
    assert!(compile(&format!("manual_kill = true\n{A}")).is_err());
    assert!(compile(&format!("external_executor = \"CUSTOM\"\n{A}")).is_err());
    assert!(compile(&A.replace("CAMPAIGN_COMMON_POLICY", "CUSTOM")).is_err());
    assert!(compile(&A.replace("min_room_r = \"1.2\"", "min_room_r = 1.2")).is_err());
    assert!(
        compile_changed(|source| {
            source.entry.stages.pop();
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.management.bindings.clear();
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scope.symbols.clear();
        })
        .is_err()
    );
    assert!(compile(&A.replace("\"BTC\"", "\"ADA\"")).is_err());
    Ok(())
}

#[test]
fn unsupported_versions_changed_references_and_loosened_bounds_are_refused() -> Fallible<()> {
    assert!(
        compile_changed(|source| {
            source.compatibility.engine_versions.clear();
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source
                .compatibility
                .primitives
                .insert(Primitive::Management, "unknown".to_string());
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.recipes[0].content_hash = Digest32([0; 32]);
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.recipes.push(source.recipes[0].clone());
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scenario.limits.min_room_r.e8 = 0;
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scenario.limits.max_ttl_bars = Some(25);
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.lifecycle = crypto_scenario::recipe::package::Lifecycle::Accepted;
        })
        .is_err()
    );
    Ok(())
}

#[test]
fn condition_resolution_is_phase_specific_and_unsupported_evidence_has_no_gate_authority()
-> Fallible<()> {
    let capability = Expression::Fact(Fact::Capability(
        crypto_scenario::bundle::expression::CapabilityFact {
            capability: crypto_domain::capability::Capability::BookTicker,
            state: crypto_domain::capability::CapabilityState::Missing,
        },
    ));
    assert!(
        compile_changed(|source| {
            source.regime.eligible_when = capability.clone();
        })
        .is_ok()
    );
    assert!(
        compile_changed(|source| {
            source
                .scope
                .optional_capabilities
                .remove(&crypto_domain::capability::Capability::BookTicker);
            source.regime.eligible_when = Expression::Not(Box::new(capability));
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.regime.eligible_when = source.entry.stages[2].when.clone();
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.entry.stages[2].when =
                Expression::Condition(crypto_scenario::bundle::expression::ConditionRef {
                    recipe_id: "A".to_string(),
                    condition_id: "missing".to_string(),
                });
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.regime.eligible_when = Expression::All(vec![]);
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scenario.create_when = Expression::Fact(Fact::Evidence(
                crypto_scenario::bundle::expression::EvidenceFact {
                    source: crypto_domain::scenario::EvidenceSource::EventImpact,
                    stance: crypto_domain::scenario::EvidenceStance::Supporting,
                    phase: None,
                    optional: false,
                },
            ));
        })
        .is_err()
    );
    let bundle = compile(A)?;
    let condition = bundle.ir().entry[2]
        .when
        .instructions
        .first()
        .ok_or("entry condition")?;
    let Instruction::Condition(index) = condition else {
        return Err("condition not resolved".into());
    };
    let resolved = bundle
        .ir()
        .conditions
        .get(*index as usize)
        .ok_or("resolved condition")?;
    assert_eq!(
        (&resolved.recipe_id, resolved.condition.id.as_str()),
        (&"A".to_string(), "swing_k_trail")
    );
    Ok(())
}

#[test]
fn canonical_tampered_ir_and_duplicate_id_version_are_not_admitted() -> Fallible<()> {
    let bundle = compile(A)?;
    let mut value: Value = serde_json::from_slice(bundle.frozen())?;
    value["entry"][2]["when"]["instructions"][0] = serde_json::json!({"condition": 999999});
    let bytes = encode_canonical(&value)?;
    assert!(
        load_frozen_bundle(
            &bytes,
            &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::v3_initial()
        )
        .is_err()
    );
    let mut catalog = BundleCatalog::default();
    catalog.insert(bundle)?;
    let changed = compile_changed(|source| {
        source.scenario.limits.max_ttl_bars = Some(23);
    })?;
    assert!(catalog.insert(changed).is_err());
    assert_eq!(catalog.len(), 1);
    Ok(())
}

#[test]
fn schema_roots_match_complete_contracts_and_common_policy_changes_cannot_reuse_ir() -> Fallible<()>
{
    let bundle = compile(A)?;
    let declaration_schema: Value = serde_json::from_str(include_str!(
        "../../../strategies/schema/strategy_bundle.v1.json"
    ))?;
    let ir_schema: Value = serde_json::from_str(include_str!(
        "../../../strategies/schema/strategy_bundle_ir.v1.json"
    ))?;
    for (schema, value) in [
        (
            &declaration_schema,
            serde_json::to_value(&bundle.ir().declaration)?,
        ),
        (&ir_schema, serde_json::from_slice(bundle.frozen())?),
    ] {
        let actual: BTreeSet<_> = value
            .as_object()
            .ok_or("object")?
            .keys()
            .map(String::as_str)
            .collect();
        let properties: BTreeSet<_> = schema["properties"]
            .as_object()
            .ok_or("schema properties")?
            .keys()
            .map(String::as_str)
            .collect();
        let required: BTreeSet<_> = schema["required"]
            .as_array()
            .ok_or("required")?
            .iter()
            .filter_map(Value::as_str)
            .collect();
        assert_eq!(actual, properties);
        assert_eq!(actual, required);
        assert_eq!(schema["additionalProperties"], Value::Bool(false));
    }
    let mut common = ScenarioPolicy::v3_initial();
    common.room_min_r.with.0 += 1_000_000;
    let changed = compile_bundle(
        A,
        &catalog()?,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
        &CampaignCommonBounds::INITIAL,
        &common,
    )?;
    assert_eq!(
        changed.manifest().content_hash,
        bundle.manifest().content_hash
    );
    assert_ne!(
        changed.ir().common_policy_hash,
        bundle.ir().common_policy_hash
    );
    assert_ne!(changed.manifest().ir_hash, bundle.manifest().ir_hash);
    assert!(
        load_frozen_bundle(
            bundle.frozen(),
            &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v9"),
            &CampaignCommonBounds::INITIAL,
            &common
        )
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scenario.limits.min_room_r.e8 = i128::MAX;
        })
        .is_err()
    );
    Ok(())
}

/// D-89: exactly one TTL unit — both or neither is refused; an hours cap of 0, or one that leaves a
/// scope TF without a whole bar (REFERENCE_A scopes H1 · H4: 3 h = 0 H4 bars), is refused; 12 h
/// compiles and keeps `max_ttl_bars` out of the declaration.
#[test]
fn d89_ttl_hours_and_bars_are_exclusive_and_hours_cover_every_scope_tf() -> Fallible<()> {
    assert!(
        compile_changed(|source| {
            source.scenario.limits.max_ttl_hours = Some(12);
        })
        .is_err()
    );
    assert!(
        compile_changed(|source| {
            source.scenario.limits.max_ttl_bars = None;
        })
        .is_err()
    );
    for hours in [0, 3] {
        assert!(
            compile_changed(|source| {
                source.scenario.limits.max_ttl_bars = None;
                source.scenario.limits.max_ttl_hours = Some(hours);
            })
            .is_err(),
            "{hours} h"
        );
    }
    let hours = compile_changed(|source| {
        source.scenario.limits.max_ttl_bars = None;
        source.scenario.limits.max_ttl_hours = Some(12);
    })?;
    let limits = &hours.ir().declaration.scenario.limits;
    assert_eq!((limits.max_ttl_bars, limits.max_ttl_hours), (None, Some(12)));
    let declared = serde_json::to_value(limits)?;
    assert!(declared.get("max_ttl_bars").is_none());
    assert_eq!(declared["max_ttl_hours"], Value::from(12));
    assert_ne!(
        hours.manifest().content_hash,
        compile(A)?.manifest().content_hash
    );
    Ok(())
}

/// D-89: card TTL = min(common TTL, floor(hours × 60 / TF minutes)). 12 h: M15 min(24, 48) = 24
/// (6 h, D-50 common), H1 min(24, 12) = 12, H4 min(30, 3) = 3; a bars cap is the same count on
/// every TF (12 = 3 h on M15 — the v63 defect).
#[test]
fn d89_ttl_hours_convert_per_scenario_tf() -> Fallible<()> {
    use crypto_domain::time::Tf;
    use crypto_scenario::bundle::source::ScenarioLimits;
    use crypto_scenario::recipe::decimal::DecimalText;
    let limits = |bars: Option<u32>, hours: Option<u32>| ScenarioLimits {
        min_room_r: DecimalText { e8: 0 },
        max_ttl_bars: bars,
        max_ttl_hours: hours,
        target: Default::default(),
    };
    let common = ScenarioPolicy::v3_initial().ttl_bars;
    let card_ttl = |l: &ScenarioLimits, tf: Tf| -> Fallible<u32> {
        let cap = l.compute_ttl_cap_bars(tf).ok_or("cap")?;
        Ok(common.read(tf).ok_or("common")?.min(cap))
    };
    let hours = limits(None, Some(12));
    assert_eq!(hours.compute_ttl_cap_bars(Tf::M15), Some(48));
    assert_eq!(hours.compute_ttl_cap_bars(Tf::H1), Some(12));
    assert_eq!(hours.compute_ttl_cap_bars(Tf::H4), Some(3));
    assert_eq!(card_ttl(&hours, Tf::M15)?, 24);
    assert_eq!(card_ttl(&hours, Tf::H1)?, 12);
    assert_eq!(card_ttl(&hours, Tf::H4)?, 3);
    // Floor: 5 h = 1 H4 bar, 20 M15 bars.
    let five = limits(None, Some(5));
    assert_eq!(five.compute_ttl_cap_bars(Tf::H4), Some(1));
    assert_eq!(five.compute_ttl_cap_bars(Tf::M15), Some(20));
    let bars = limits(Some(12), None);
    for tf in [Tf::M15, Tf::H1, Tf::H4] {
        assert_eq!(bars.compute_ttl_cap_bars(tf), Some(12));
    }
    assert_eq!(limits(Some(12), Some(12)).compute_ttl_cap_bars(Tf::H1), None);
    assert_eq!(limits(None, None).compute_ttl_cap_bars(Tf::H1), None);
    assert_eq!(limits(None, Some(u32::MAX)).compute_ttl_cap_bars(Tf::M15), None);
    Ok(())
}
