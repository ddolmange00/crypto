use super::{Rows, refuse};
use crate::replay::{
    ReplayError,
    context::{
        ContextSwitches, TextContext,
        text_ctx::{self, LoadedText, TextRow},
    },
};
use crypto_campaign::promotion::{FallbackAlert, evaluate_llm_fallback};
use crypto_domain::{
    ids::Digest32,
    num::Ts,
    semantic::{ClassificationEnvelopeV1, FallbackReason},
    symbol::Symbol,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Serialize)]
pub(super) struct TextCapture<'a> {
    loaded: Option<LoadedCapture<'a>>,
}
#[derive(Serialize)]
struct LoadedCapture<'a> {
    rows: Rows<'a, TextRow, (&'a [String], &'a ClassificationEnvelopeV1)>,
    alerts: Rows<'a, FallbackAlert, (&'a BTreeSet<Symbol>, Ts, Option<FallbackReason>)>,
    digest: Digest32,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Snapshot {
    loaded: Option<LoadedSnapshot>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LoadedSnapshot {
    rows: Vec<(Vec<String>, ClassificationEnvelopeV1)>,
    alerts: Vec<(BTreeSet<Symbol>, Ts, Option<FallbackReason>)>,
    digest: Digest32,
}
impl<'a> TextCapture<'a> {
    pub(super) fn capture(c: &'a TextContext) -> Self {
        Self {
            loaded: c.loaded.as_ref().map(|c| LoadedCapture {
                rows: Rows {
                    rows: &c.rows,
                    project: |r| (r.instrument_ids.as_slice(), &r.envelope),
                },
                alerts: Rows {
                    rows: &c.alerts,
                    project: |a| (&a.symbols, a.available_at, a.reason),
                },
                digest: c.digest,
            }),
        }
    }
}
impl Snapshot {
    pub(super) fn restore(
        self,
        switches: ContextSwitches,
        end: Ts,
    ) -> Result<TextContext, ReplayError> {
        if self.loaded.is_some() != switches.text_layer {
            return Err(refuse("original text switch"));
        }
        let loaded = self
            .loaded
            .map(|c| -> Result<_, ReplayError> {
                let rows: Vec<_> = c
                    .rows
                    .into_iter()
                    .map(|(instrument_ids, envelope)| TextRow {
                        instrument_ids,
                        envelope,
                    })
                    .collect();
                if rows.iter().any(|r| {
                    r.envelope.available_at > end
                        || r.envelope.classification.as_ref().is_some_and(|b| {
                            b.affected.iter().any(|id| !r.instrument_ids.contains(id))
                        })
                }) || rows
                    .windows(2)
                    .any(|p| p[1].envelope.available_at < p[0].envelope.available_at)
                {
                    return Err(refuse("original text receipt/affected/order"));
                }
                let alerts: Vec<_> = c
                    .alerts
                    .into_iter()
                    .map(|(symbols, available_at, reason)| FallbackAlert {
                        symbols,
                        available_at,
                        reason,
                    })
                    .collect();
                let expected: Vec<_> = rows
                    .iter()
                    .filter_map(|r| evaluate_llm_fallback(&r.envelope, &r.instrument_ids))
                    .collect();
                if alerts != expected || text_ctx::compute_digest(&rows)? != c.digest {
                    return Err(refuse("original text alerts/digest"));
                }
                Ok(LoadedText {
                    rows,
                    alerts,
                    digest: c.digest,
                })
            })
            .transpose()?;
        Ok(TextContext { loaded })
    }
}
