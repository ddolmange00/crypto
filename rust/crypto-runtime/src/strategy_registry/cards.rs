//! Bridge from the bounded registry to the scenario book's pure creation contract.
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{RecipeId, RecipeVersion};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::book::{
    BookError, CardPackageAssessment, CardPackageBinding, CardPackageRequest, CardPackageSelection,
    CardPackageSelector,
};
use crypto_scenario::bundle::program::{AtomReading, FactIssue, Truth, evaluate_program};
use crypto_scenario::recipe::package::ScenarioTf;
use std::collections::BTreeMap;

use super::PackageRegistry;

#[derive(Debug)]
pub struct RegistryCardSelector<'a> {
    pub current: &'a PackageRegistry,
    pub previous: &'a PackageRegistry,
    pub observed: &'a BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    pub previous_observed: &'a BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    /// Commands arriving at this barrier cannot bind earlier catch-up cards.
    pub barrier: Ts,
    pub previous_barrier: Option<Ts>,
}

impl CardPackageSelector for RegistryCardSelector<'_> {
    fn read_stage_plan(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
        request: &crypto_scenario::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<crypto_scenario::cards::StagePlanEntry>, BookError> {
        let bundle = self
            .current
            .fetch_pinned(pin)
            .map_err(|_| BookError::Input {
                rule: "pinned stage plan body is invalid",
            })?;
        crypto_scenario::bundle::stages::build_package_stage_plan(bundle.ir(), request).map_err(
            |_| BookError::Input {
                rule: "pinned stage plan is invalid",
            },
        )
    }
    fn read_limits(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
    ) -> Result<crypto_scenario::bundle::source::ScenarioLimits, BookError> {
        self.current
            .fetch_pinned(pin)
            .map(|b| b.ir().declaration.scenario.limits.clone())
            .map_err(|_| BookError::Input {
                rule: "pinned package limits are invalid",
            })
    }

    fn review(
        &self,
        r: crypto_scenario::book::CardPackageReviewRequest<'_>,
    ) -> Result<crypto_scenario::book::CardPackageReview, BookError> {
        if r.decision_at > self.barrier {
            return Err(BookError::Input {
                rule: "package review is after its barrier",
            });
        }
        let registry = if r.decision_at < self.barrier {
            self.previous
        } else {
            self.current
        };
        let bundle = registry.fetch_pinned(r.pin).map_err(|_| BookError::Input {
            rule: "pinned package review body is invalid",
        })?;
        let invalidate = evaluate_program(
            &bundle.ir().scenario.invalidate,
            &bundle.ir().conditions,
            None,
            r.decision_at,
            |fact| r.facts.read(fact, r.decision_at),
            |_| AtomReading::unknown(FactIssue::Unsupported),
        )
        .map_err(|_| BookError::Input {
            rule: "package invalidation program is invalid",
        })?;
        Ok(crypto_scenario::book::CardPackageReview {
            limits: bundle.ir().declaration.scenario.limits.clone(),
            invalidate,
        })
    }

    fn select(&self, r: CardPackageRequest<'_>) -> Result<CardPackageSelection, BookError> {
        if r.decision_at > self.barrier {
            return Err(BookError::Input {
                rule: "package request is after its barrier",
            });
        }
        if r.decision_at < self.barrier
            && self.previous_barrier.is_some_and(|at| r.decision_at <= at)
        {
            return Ok(CardPackageSelection::default());
        }
        let (registry, observed) = if r.decision_at < self.barrier {
            (self.previous, self.previous_observed)
        } else {
            (self.current, self.observed)
        };
        if registry.snapshot().active.is_empty() {
            return Ok(CardPackageSelection::default());
        }
        let pins = registry
            .select_pins(r.symbol, r.scenario_tf, r.variant, r.kind, observed)
            .map_err(|_| BookError::Input {
                rule: "package selection identity is invalid",
            })?;
        let tf = match r.scenario_tf {
            Tf::H1 => ScenarioTf::H1,
            Tf::H4 => ScenarioTf::H4,
            _ => return Ok(CardPackageSelection::default()),
        };
        let mut selected = CardPackageSelection::default();
        for pin in pins {
            let bundle = registry.fetch_pinned(&pin).map_err(|_| BookError::Input {
                rule: "selected package body is invalid",
            })?;
            let evaluate = |program| {
                evaluate_program(
                    program,
                    &bundle.ir().conditions,
                    None,
                    r.decision_at,
                    |fact| r.facts.read(fact, r.decision_at),
                    |_| AtomReading::unknown(FactIssue::Unsupported),
                )
                .map_err(|_| BookError::Input {
                    rule: "package creation program is invalid",
                })
            };
            let regime = evaluate(&bundle.ir().regime)?;
            let create = evaluate(&bundle.ir().scenario.create)?;
            let eligible = regime.truth == Truth::True && create.truth == Truth::True;
            selected.assessments.push(CardPackageAssessment {
                limits: bundle.ir().declaration.scenario.limits.clone(),
                package: Box::new(pin.clone()),
                regime,
                create,
                eligible,
            });
            if !eligible {
                continue;
            }
            // Order is the explicit entry declaration, never a file/directory iteration order.
            let mut recipes = Vec::new();
            for entry in &bundle.ir().entry {
                let recipe = &bundle.ir().recipes[&entry.recipe_id].package;
                if !recipe.scope.card_kinds.contains(&r.kind)
                    || !recipe.scope.variants.contains(&r.variant)
                    || !recipe.scope.scenario_tfs.contains(&tf)
                    || !recipe.scope.alignments.contains(&r.alignment)
                {
                    continue;
                }
                let version = RecipeVersion {
                    recipe_id: RecipeId(recipe.id.clone()),
                    version: recipe.version.clone(),
                };
                if !recipes.contains(&version) {
                    recipes.push(version);
                }
            }
            if !recipes.is_empty() {
                selected.binding = Some(CardPackageBinding {
                    pin,
                    recipes,
                    limits: bundle.ir().declaration.scenario.limits.clone(),
                });
                return Ok(selected);
            }
            if let Some(assessment) = selected.assessments.last_mut() {
                assessment.eligible = false;
            }
        }
        Ok(selected)
    }
}
