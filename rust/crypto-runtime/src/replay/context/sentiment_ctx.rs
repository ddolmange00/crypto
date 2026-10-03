//! I47 A8 daily sentiment artifact reader. Missing/malformed/unordered files refuse ON runs.
use super::axis_artifact::{LoadedAxis, load_axis};
use crate::replay::ReplayError;
use crypto_domain::num::Ts;
use crypto_scenario::data_axes::AxisReading;
use crypto_scenario::sentiment_ctx::{SentimentPolicy, SentimentRow, evaluate_sentiment};
use std::path::Path;

pub const FILE: &str = "sentiment/fear_greed.v1.json";
pub const SCHEMA: &str = "crypto.v3.fear_greed.v1";
pub type SentimentContext = LoadedAxis<SentimentRow>;
impl SentimentContext {
    pub fn load(root: &Path, window_end: i64) -> Result<Self, ReplayError> {
        load_axis(
            &root.join(FILE),
            SCHEMA,
            None,
            window_end,
            |r: &SentimentRow| r.value <= 100,
        )
    }
    pub fn read(&self, at: Ts) -> Option<AxisReading> {
        evaluate_sentiment(&self.rows, at, &SentimentPolicy::INITIAL)
    }
}
