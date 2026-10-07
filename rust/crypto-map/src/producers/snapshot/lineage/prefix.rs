//! Lossless sharing with the immediately preceding revision, including replacement/shrink.
use super::ProducerError;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct PrefixDelta<T> {
    pub prefix: usize,
    pub tail: Vec<T>,
}

impl<T> PrefixDelta<T> {
    /// Compare native slices first; only changed tails acquire snapshot allocations.
    pub fn capture<U>(
        previous: &[U],
        current: &[U],
        equal: impl Fn(&U, &U) -> bool,
        encode: impl Fn(&U) -> T,
    ) -> Self {
        let prefix = previous
            .iter()
            .zip(current)
            .take_while(|(a, b)| equal(a, b))
            .count();
        Self {
            prefix,
            tail: current[prefix..].iter().map(encode).collect(),
        }
    }

    /// This is the native expansion size, never merely the compact tail's size.
    pub fn expanded_len(&self, previous: usize) -> Option<usize> {
        (self.prefix <= previous)
            .then(|| self.prefix.checked_add(self.tail.len()))
            .flatten()
    }

    pub fn restore<U: Clone>(
        self,
        previous: &[U],
        decode: impl FnMut(T) -> Result<U, ProducerError>,
    ) -> Result<Vec<U>, ProducerError> {
        let count = self
            .expanded_len(previous.len())
            .ok_or(ProducerError::Book {
                rule: "snapshot prefix exceeds previous revision or overflows",
            })?;
        let mut result = Vec::new();
        result
            .try_reserve_exact(count)
            .map_err(|_| ProducerError::Book {
                rule: "snapshot prefix expansion allocation failed",
            })?;
        result.extend_from_slice(&previous[..self.prefix]);
        for item in self.tail.into_iter().map(decode) {
            result.push(item?);
        }
        Ok(result)
    }
}
