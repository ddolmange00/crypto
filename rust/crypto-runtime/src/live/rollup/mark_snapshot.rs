//! Exact observed mark recurrence; importing it does not authorize a writer.
use super::*;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenMarkSnapshot {
    pub open_time: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkMinuteBuilderSnapshot {
    pub interrupted_through: Option<Ts>,
    pub schema: String,
    pub source: MarkSource,
    pub open: Option<OpenMarkSnapshot>,
    pub last_emitted: Option<Ts>,
    pub first_is_partial: bool,
    pub dropped_late: u64,
    pub dropped_partial: u64,
}

impl MarkMinuteBuilder {
    pub fn capture_snapshot(&self) -> MarkMinuteBuilderSnapshot {
        MarkMinuteBuilderSnapshot {
            schema: "crypto.v3.MarkMinuteBuilder.v2".into(),
            interrupted_through: self.interrupted_through,
            source: self.source,
            open: self.open.map(|x| OpenMarkSnapshot {
                open_time: x.open_time,
                open: x.open,
                high: x.high,
                low: x.low,
                close: x.close,
            }),
            last_emitted: self.last_emitted,
            first_is_partial: self.first_is_partial,
            dropped_late: self.dropped_late,
            dropped_partial: self.dropped_partial,
        }
    }

    pub fn restore_snapshot_checked(
        dto: MarkMinuteBuilderSnapshot,
        at: Ts,
        expected: MarkSource,
    ) -> Result<Self, LiveError> {
        let refuse = || LiveError::frame("invalid mark builder snapshot");
        if dto.schema != "crypto.v3.MarkMinuteBuilder.v2"
            || dto.source != expected
            || !matches!(expected, MarkSource::MarkWs | MarkSource::MarkSampled)
            || (dto.interrupted_through.is_none()
                && (dto.dropped_partial > 1
                    || dto.first_is_partial != (dto.last_emitted.is_none())
                    || dto.dropped_partial != u64::from(!dto.first_is_partial)
                    || (dto.open.is_none() && dto.last_emitted.is_none() && dto.dropped_late != 0)))
            || (!dto.first_is_partial && (dto.last_emitted.is_none() || dto.dropped_partial == 0))
            || (dto.last_emitted.is_some() && dto.dropped_partial == 0)
            || dto
                .last_emitted
                .is_some_and(|x| !Tf::M1.is_bar_open(x).unwrap_or(false))
        {
            return Err(refuse());
        }
        if let Some(fence) = dto.interrupted_through
            && (fence > at || Tf::M1.bar_open(fence).is_err())
        {
            return Err(refuse());
        }
        if let Some(last) = dto.last_emitted
            && minute_close(last)? > at
        {
            return Err(refuse());
        }
        let open = dto.open.map(|x| MinuteOhlc {
            open_time: x.open_time,
            open: x.open,
            high: x.high,
            low: x.low,
            close: x.close,
        });
        if let Some(x) = open
            && (!Tf::M1.is_bar_open(x.open_time)?
                || x.open_time > at
                || dto.last_emitted.is_some_and(|last| x.open_time <= last)
                || dto
                    .interrupted_through
                    .map(|fence| Tf::M1.bar_open(fence))
                    .transpose()?
                    .is_some_and(|floor| x.open_time < floor)
                || x.low.0 <= 0
                || x.low > x.open
                || x.low > x.close
                || x.high < x.open
                || x.high < x.close
                || x.high < x.low)
        {
            return Err(refuse());
        }
        Ok(Self {
            interrupted_through: dto.interrupted_through,
            source: expected,
            open,
            last_emitted: dto.last_emitted,
            first_is_partial: dto.first_is_partial,
            dropped_late: dto.dropped_late,
            dropped_partial: dto.dropped_partial,
        })
    }
}
