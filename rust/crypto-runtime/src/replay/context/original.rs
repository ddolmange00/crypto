//! Original loaded owners, never provider re-admission. The resident artifact authenticates
//! these typed states against its immutable genesis before construction can consume them.
mod axes;
mod macro_state;
mod options;
mod text;

use super::{ContextSwitches, CrossVenueContext, MacroContext, OptionsContext, TextContext};
use crate::replay::ReplayError;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use serde::ser::SerializeSeq;
use serde::{Deserialize, Serialize, Serializer};

pub(crate) struct Rows<'a, T, U> {
    pub rows: &'a [T],
    pub project: fn(&'a T) -> U,
}
impl<'a, T: 'a, U: Serialize> Serialize for Rows<'a, T, U> {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let mut rows = s.serialize_seq(Some(self.rows.len()))?;
        for row in self.rows {
            rows.serialize_element(&(self.project)(row))?;
        }
        rows.end()
    }
}

#[derive(Serialize)]
pub(crate) struct ContextCapture<'a> {
    macro_context: macro_state::MacroCapture<'a>,
    text_context: text::TextCapture<'a>,
    options_context: options::CaptureOptions<'a>,
    cross_venue_context: options::CaptureCross<'a>,
}
impl<'a> ContextCapture<'a> {
    pub(crate) fn capture(
        m: &'a MacroContext,
        t: &'a TextContext,
        o: &'a OptionsContext,
        c: &'a CrossVenueContext,
    ) -> Self {
        Self {
            macro_context: macro_state::MacroCapture::capture(m),
            text_context: text::TextCapture::capture(t),
            options_context: options::CaptureOptions::capture(o),
            cross_venue_context: options::CaptureCross::capture(c),
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Snapshot {
    macro_context: macro_state::Snapshot,
    text_context: text::Snapshot,
    options_context: options::SnapshotOptions,
    cross_venue_context: options::SnapshotCross,
}
impl Snapshot {
    pub(crate) fn restore(
        self,
        switches: ContextSwitches,
        window: (Ts, Ts),
        symbols: &[Symbol],
    ) -> Result<(MacroContext, TextContext, OptionsContext, CrossVenueContext), ReplayError> {
        Ok((
            self.macro_context.restore(switches, window, symbols)?,
            self.text_context.restore(switches, window.1)?,
            self.options_context.restore(switches, window.1)?,
            self.cross_venue_context
                .restore(switches, window.1, symbols)?,
        ))
    }
}
fn refuse(detail: impl std::fmt::Display) -> ReplayError {
    ReplayError::Campaign(format!("original auxiliary owner: {detail}"))
}
