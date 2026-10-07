//! Optional metadata from the original encoder pass. No scalar values or identities are retained.
use serde::Serialize;

use super::token::{TextClass, Token, TokenSink};
use super::{CheckpointError, Result};

// Observation-only bounds; they never admit a token or change caller resource fences.
// # unverified initial metadata ceilings; no performance or trading threshold is inferred.
const MAX_STRUCTS: usize = 64;
const MAX_PHASES: usize = 16;
const MAX_SCOPE_DEPTH: usize = 64;
const MAX_LABEL_BYTES: usize = 64;
const MAX_FAILURE_INDICES: usize = 8;

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct EncodingTokenUsage {
    pub tokens: u64,
    pub field_key_bytes: u64,
    pub enum_tag_bytes: u64,
    /// Includes dynamic map keys and flattened fields whose static role serde does not expose.
    pub value_text_bytes: u64,
    pub binary_bytes: u64,
    pub integer128_bytes: u64,
    pub variable_bytes: u64,
}

fn add(counter: &mut u64, amount: u64, overflowed: &mut bool) {
    match counter.checked_add(amount) {
        Some(value) => *counter = value,
        None => {
            *counter = u64::MAX;
            *overflowed = true;
        }
    }
}

impl EncodingTokenUsage {
    fn record(&mut self, token: Token<'_>, class: TextClass, overflowed: &mut bool) {
        add(&mut self.tokens, 1, overflowed);
        let bytes = match token {
            Token::Text(value) => {
                let counter = match class {
                    TextClass::FieldKey => &mut self.field_key_bytes,
                    TextClass::EnumTag => &mut self.enum_tag_bytes,
                    TextClass::Value => &mut self.value_text_bytes,
                };
                add(counter, value.len() as u64, overflowed);
                value.len() as u64
            }
            Token::Bytes(value) => {
                add(&mut self.binary_bytes, value.len() as u64, overflowed);
                value.len() as u64
            }
            Token::I128(_) | Token::U128(_) => {
                add(&mut self.integer128_bytes, 16, overflowed);
                16
            }
            _ => 0,
        };
        add(&mut self.variable_bytes, bytes, overflowed);
    }
}

#[derive(Debug, Serialize)]
pub struct EncodingStructUsage {
    pub schema: &'static str,
    pub calls: u64,
    /// Tokens are attributed to their innermost active static serde schema, without duplication.
    pub accepted_tokens: u64,
    pub accepted_variable_bytes: u64,
}

#[derive(Debug, Serialize)]
pub struct EncodingPhaseUsage {
    pub schema: &'static str,
    pub field: &'static str,
    /// Usage belongs to the deepest of the first two active field levels, without duplication.
    pub accepted: EncodingTokenUsage,
}

#[derive(Debug, Serialize)]
pub struct EncodingFailureLocation {
    pub stage: &'static str,
    pub kind: &'static str,
    pub limit: Option<&'static str>,
    pub schema: Option<&'static str>,
    pub field: Option<&'static str>,
    pub element_indices: Vec<u64>,
    pub element_indices_truncated: bool,
}

#[derive(Debug)]
struct SchemaScope {
    label: Option<&'static str>,
    usage: Option<usize>,
}

#[derive(Debug)]
struct FieldScope {
    label: Option<&'static str>,
    previous_phase: Option<usize>,
}

/// Accepted means accepted by the original token buffer, not fsynced or published. Failed
/// observations describe only the visited prefix, never the full unvisited native state.
#[derive(Debug, Serialize)]
pub struct CheckpointEncodingObservation {
    pub schema: &'static str,
    pub scope: &'static str,
    pub serialization_completed: bool,
    pub artifact_published: bool,
    pub attempted: EncodingTokenUsage,
    pub accepted: EncodingTokenUsage,
    pub structs: Vec<EncodingStructUsage>,
    pub phases: Vec<EncodingPhaseUsage>,
    pub failure: Option<EncodingFailureLocation>,
    pub counter_overflowed: bool,
    pub truncated_struct_events: u64,
    pub truncated_phase_events: u64,
    pub truncated_label_events: u64,
    pub truncated_scope_events: u64,
    pub max_structs: usize,
    pub max_phases: usize,
    pub max_scope_depth: usize,
    pub max_label_bytes: usize,
    pub max_failure_indices: usize,
    #[serde(skip)]
    schemas: Vec<SchemaScope>,
    #[serde(skip)]
    schema_depth: usize,
    #[serde(skip)]
    fields: Vec<FieldScope>,
    #[serde(skip)]
    field_depth: usize,
    #[serde(skip)]
    elements: Vec<u64>,
    #[serde(skip)]
    element_depth: usize,
    #[serde(skip)]
    phase: Option<usize>,
}

impl Default for CheckpointEncodingObservation {
    fn default() -> Self {
        Self {
            schema: "crypto.v3.checkpoint_encoding_observation.v1",
            scope: "ORIGINAL_SINGLE_PASS; METADATA_ONLY; ACCEPTED_TOKEN_BUFFER_NOT_PUBLICATION; OTHER_TEXT_INCLUDES_DYNAMIC_KEYS",
            serialization_completed: false,
            artifact_published: false,
            attempted: EncodingTokenUsage::default(),
            accepted: EncodingTokenUsage::default(),
            structs: Vec::new(),
            phases: Vec::new(),
            failure: None,
            counter_overflowed: false,
            truncated_struct_events: 0,
            truncated_phase_events: 0,
            truncated_label_events: 0,
            truncated_scope_events: 0,
            max_structs: MAX_STRUCTS,
            max_phases: MAX_PHASES,
            max_scope_depth: MAX_SCOPE_DEPTH,
            max_label_bytes: MAX_LABEL_BYTES,
            max_failure_indices: MAX_FAILURE_INDICES,
            schemas: Vec::new(),
            schema_depth: 0,
            fields: Vec::new(),
            field_depth: 0,
            elements: Vec::new(),
            element_depth: 0,
            phase: None,
        }
    }
}

impl CheckpointEncodingObservation {
    fn label(&mut self, label: &'static str) -> Option<&'static str> {
        if label.len() <= MAX_LABEL_BYTES {
            Some(label)
        } else {
            add(
                &mut self.truncated_label_events,
                1,
                &mut self.counter_overflowed,
            );
            None
        }
    }

    fn schema_scope(&self) -> Option<&SchemaScope> {
        (self.schema_depth <= MAX_SCOPE_DEPTH)
            .then(|| self.schemas.last())
            .flatten()
    }

    fn begin_schema(&mut self, name: &'static str) {
        let label = self.label(name);
        let usage = label.and_then(|name| {
            if let Some(index) = self.structs.iter().position(|row| row.schema == name) {
                return Some(index);
            }
            if self.structs.len() == MAX_STRUCTS {
                add(
                    &mut self.truncated_struct_events,
                    1,
                    &mut self.counter_overflowed,
                );
                return None;
            }
            self.structs.push(EncodingStructUsage {
                schema: name,
                calls: 0,
                accepted_tokens: 0,
                accepted_variable_bytes: 0,
            });
            Some(self.structs.len() - 1)
        });
        if let Some(index) = usage {
            add(
                &mut self.structs[index].calls,
                1,
                &mut self.counter_overflowed,
            );
        }
        self.schema_depth += 1;
        if self.schema_depth <= MAX_SCOPE_DEPTH {
            self.schemas.push(SchemaScope { label, usage });
        } else {
            add(
                &mut self.truncated_scope_events,
                1,
                &mut self.counter_overflowed,
            );
        }
    }

    fn end_schema(&mut self) {
        if self.schema_depth <= MAX_SCOPE_DEPTH {
            self.schemas.pop();
        }
        self.schema_depth = self.schema_depth.saturating_sub(1);
    }

    fn begin_field(&mut self, name: &'static str) {
        let label = self.label(name);
        let previous_phase = self.phase;
        if self.field_depth < 2 {
            self.phase = match (self.schema_scope().and_then(|s| s.label), label) {
                (Some(schema), Some(field)) => {
                    if let Some(index) = self
                        .phases
                        .iter()
                        .position(|row| row.schema == schema && row.field == field)
                    {
                        Some(index)
                    } else if self.phases.len() < MAX_PHASES {
                        self.phases.push(EncodingPhaseUsage {
                            schema,
                            field,
                            accepted: EncodingTokenUsage::default(),
                        });
                        Some(self.phases.len() - 1)
                    } else {
                        add(
                            &mut self.truncated_phase_events,
                            1,
                            &mut self.counter_overflowed,
                        );
                        None
                    }
                }
                _ => None,
            };
        }
        self.field_depth += 1;
        if self.field_depth <= MAX_SCOPE_DEPTH {
            self.fields.push(FieldScope {
                label,
                previous_phase,
            });
        } else {
            add(
                &mut self.truncated_scope_events,
                1,
                &mut self.counter_overflowed,
            );
        }
    }

    fn end_field(&mut self) {
        if self.field_depth <= MAX_SCOPE_DEPTH
            && let Some(scope) = self.fields.pop()
        {
            self.phase = scope.previous_phase;
        }
        self.field_depth = self.field_depth.saturating_sub(1);
    }

    fn begin_element(&mut self, index: u64) {
        self.element_depth += 1;
        if self.element_depth <= MAX_SCOPE_DEPTH {
            self.elements.push(index);
        } else {
            add(
                &mut self.truncated_scope_events,
                1,
                &mut self.counter_overflowed,
            );
        }
    }

    fn end_element(&mut self) {
        if self.element_depth <= MAX_SCOPE_DEPTH {
            self.elements.pop();
        }
        self.element_depth = self.element_depth.saturating_sub(1);
    }

    pub(super) fn record_failure(&mut self, error: &CheckpointError, stage: &'static str) {
        let (kind, limit) = match error {
            CheckpointError::Limit(label) => ("LIMIT", self.label(label)),
            CheckpointError::Format(_) => ("FORMAT", None),
            CheckpointError::Io(_) => ("IO", None),
            CheckpointError::Arrow(_) => ("ARROW", None),
        };
        if let Some(failure) = &mut self.failure {
            // The writer may classify an underlying IO error as the original file-byte fence.
            // Keep the first failure location while matching the error actually returned.
            failure.kind = kind;
            failure.limit = limit;
            return;
        }
        self.failure = Some(EncodingFailureLocation {
            stage,
            kind,
            limit,
            schema: self.schema_scope().and_then(|s| s.label),
            field: (self.field_depth <= MAX_SCOPE_DEPTH)
                .then(|| self.fields.last().and_then(|s| s.label))
                .flatten(),
            element_indices: self
                .elements
                .iter()
                .take(MAX_FAILURE_INDICES)
                .copied()
                .collect(),
            element_indices_truncated: self.element_depth > MAX_FAILURE_INDICES,
        });
    }

    fn accept(&mut self, token: Token<'_>, class: TextClass) {
        let before = self.accepted.variable_bytes;
        self.accepted
            .record(token, class, &mut self.counter_overflowed);
        if let Some(index) = self.schema_scope().and_then(|s| s.usage) {
            let row = &mut self.structs[index];
            add(&mut row.accepted_tokens, 1, &mut self.counter_overflowed);
            add(
                &mut row.accepted_variable_bytes,
                self.accepted.variable_bytes.saturating_sub(before),
                &mut self.counter_overflowed,
            );
        }
        if let Some(index) = self.phase {
            self.phases[index]
                .accepted
                .record(token, class, &mut self.counter_overflowed);
        }
    }
}

pub(super) struct ObservedSink<'a, S> {
    pub sink: &'a mut S,
    pub observation: &'a mut CheckpointEncodingObservation,
}

impl<S: TokenSink> ObservedSink<'_, S> {
    fn push_class(&mut self, token: Token<'_>, class: TextClass) -> Result<()> {
        self.observation
            .attempted
            .record(token, class, &mut self.observation.counter_overflowed);
        let result = self.sink.push(token);
        match &result {
            Ok(()) => self.observation.accept(token, class),
            Err(error) => self.observation.record_failure(error, "TOKEN_BUFFER"),
        }
        result
    }
}

impl<S: TokenSink> TokenSink for ObservedSink<'_, S> {
    fn push(&mut self, token: Token<'_>) -> Result<()> {
        self.push_class(token, TextClass::Value)
    }
    fn push_text(&mut self, text: &str, class: TextClass) -> Result<()> {
        self.push_class(Token::Text(text), class)
    }
    fn begin_schema(&mut self, name: &'static str) {
        self.observation.begin_schema(name);
    }
    fn end_schema(&mut self) {
        self.observation.end_schema();
    }
    fn begin_field(&mut self, name: &'static str) {
        self.observation.begin_field(name);
    }
    fn end_field(&mut self) {
        self.observation.end_field();
    }
    fn begin_element(&mut self, index: u64) {
        self.observation.begin_element(index);
    }
    fn end_element(&mut self) {
        self.observation.end_element();
    }
}
