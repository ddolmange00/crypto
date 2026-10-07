//! Original operator inbox rows enter the native authority reducer; no second cursor/writer.
use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::num::Ts;
use crypto_store::control_inbox::{InboxReadError, InboxReadLimits, read_inbox_rows};
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

pub type ControlReadLimits = InboxReadLimits;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ControlStatus {
    Readable,
    Unreadable { reason: String },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ControlRead {
    pub status: ControlStatus,
    pub commands: Vec<OperatorCommand>,
    /// Original validated rows observed by this read, including the first future/deferred row.
    /// Observation is not native consumption; no cursor is advanced by this list.
    pub observed_commands: Vec<OperatorCommand>,
    pub more_pending: bool,
    pub deferred_sequence: Option<i64>,
}

pub struct ControlReader {
    path: PathBuf,
    limits: ControlReadLimits,
}

impl ControlReader {
    pub fn new(path: impl Into<PathBuf>, limits: ControlReadLimits) -> Self {
        Self {
            path: path.into(),
            limits,
        }
    }
    pub fn path(&self) -> &Path {
        &self.path
    }
    pub fn read_limits(&self) -> ControlReadLimits {
        self.limits
    }

    /// Always supply DecisionState.last_inbox_seq. Until its native step is durable, rereading
    /// returns the same original commands; enqueueing or a query never consumes a command.
    pub fn read_after(
        &self,
        last_inbox_seq: Option<i64>,
        genesis_at: Ts,
        observed_at: Ts,
    ) -> ControlRead {
        let result = self.read_commands(last_inbox_seq, genesis_at, observed_at);
        result.unwrap_or_else(|reason| ControlRead {
            status: ControlStatus::Unreadable { reason },
            commands: Vec::new(),
            observed_commands: Vec::new(),
            more_pending: false,
            deferred_sequence: None,
        })
    }

    fn read_commands(&self, last: Option<i64>, genesis: Ts, at: Ts) -> Result<ControlRead, String> {
        if last.is_some_and(|seq| seq <= 0) {
            return Err("invalid_durable_inbox_cursor".into());
        }
        if genesis.0 < 0 || at < genesis {
            return Err("invalid_inbox_observation_time".into());
        }
        let raw = read_inbox_rows(&self.path, last.unwrap_or(0), genesis.0, self.limits).map_err(
            |error| -> String {
                match error {
                    InboxReadError::Missing => "inbox_missing".into(),
                    InboxReadError::Io => "inbox_io".into(),
                    InboxReadError::Sqlite => "inbox_sqlite".into(),
                    InboxReadError::Schema => "inbox_schema".into(),
                    InboxReadError::Budget => "inbox_budget".into(),
                    InboxReadError::Malformed => "inbox_column_type".into(),
                    InboxReadError::Cursor => "inbox_durable_cursor_missing".into(),
                }
            },
        )?;
        let mut commands = Vec::new();
        let mut observed_commands = Vec::new();
        let mut previous = last.unwrap_or(0);
        let mut nonces = BTreeSet::new();
        let mut deferred_sequence = None;
        for row in raw.rows {
            let command = match row.command.as_str() {
                "KILL_ENTRIES" => OperatorCommandKind::KillEntries,
                "KILL_FLATTEN" => OperatorCommandKind::KillFlatten,
                "KILL_CLEAR" => OperatorCommandKind::KillClear,
                _ => return Err("inbox_command_schema".into()),
            };
            let command = OperatorCommand::try_from(OperatorCommandFields {
                seq: row.seq,
                nonce: row.nonce,
                command,
                reason: row.reason,
                requested_by: row.requested_by,
                requested_at_us: Ts(row.requested_at_us),
            })
            .map_err(|_| "inbox_command_schema".to_string())?;
            if command.seq <= previous || !nonces.insert(command.nonce.clone()) {
                return Err("inbox_sequence_or_nonce_conflict".into());
            }
            previous = command.seq;
            observed_commands.push(command.clone());
            if command.requested_at_us > at {
                deferred_sequence = Some(command.seq);
                break;
            }
            if command.applies_after_genesis(genesis) {
                commands.push(command);
            }
        }
        Ok(ControlRead {
            status: ControlStatus::Readable,
            commands,
            observed_commands,
            more_pending: raw.more_pending,
            deferred_sequence,
        })
    }
}

#[cfg(test)]
mod tests;
