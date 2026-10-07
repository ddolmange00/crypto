//! Borrowed immutable seed plus bounded native observations admitted by the actual consuming cut.
use super::interval::{LiqInputs, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint};
use crypto_domain::num::Ts;

#[derive(Clone, Copy)]
pub struct LiqInputView<'a> {
    seed: &'a LiqInputs,
    native: Option<&'a LiqInputs>,
    cut: Ts,
}
impl<'a> LiqInputView<'a> {
    pub fn seed(seed: &'a LiqInputs) -> Self {
        Self {
            seed,
            native: None,
            cut: Ts(i64::MAX),
        }
    }
    pub fn with_native(seed: &'a LiqInputs, native: &'a LiqInputs, cut: Ts) -> Self {
        Self {
            seed,
            native: Some(native),
            cut,
        }
    }
    pub fn minutes(self, from: Ts, to: Ts) -> MinuteIter<'a> {
        let left = self.seed.minutes.partition_point(|m| m.open_time < from);
        let right = self.seed.minutes.partition_point(|m| m.open_time < to);
        let original = &self.seed.minutes[left..right];
        let native = if let Some(native) = self.native {
            let left = native.minutes.partition_point(|m| m.open_time < from);
            let right = native.minutes.partition_point(|m| m.open_time < to);
            &native.minutes[left..right]
        } else {
            &[]
        };
        MinuteIter {
            original,
            native,
            cut: self.cut,
        }
    }
    pub fn oi_at(self, at: Ts) -> Option<&'a LiqOiPoint> {
        let original = exact(&self.seed.oi, at, |p| p.at);
        let native = self
            .native
            .and_then(|n| exact(&n.oi, at, |p| p.at))
            .filter(|p| p.admitted_at <= self.cut);
        select(original, native, self.cut, |p| p.admitted_at)
    }
    pub fn first_oi_at_or_after(self, at: Ts) -> Option<&'a LiqOiPoint> {
        let original = self
            .seed
            .oi
            .get(self.seed.oi.partition_point(|p| p.at < at));
        let native = self.native.and_then(|n| {
            n.oi[n.oi.partition_point(|p| p.at < at)..]
                .iter()
                .find(|p| p.admitted_at <= self.cut)
        });
        match (original, native) {
            (Some(a), Some(b)) if a.at == b.at => {
                select(Some(a), Some(b), self.cut, |p| p.admitted_at)
            }
            (Some(a), Some(b)) if b.at < a.at => Some(b),
            (Some(a), _) => Some(a),
            (None, b) => b,
        }
    }
    pub fn top_at(self, at: Ts) -> Option<&'a LiqTopPoint> {
        let original = exact(&self.seed.top, at, |p| p.at);
        let native = self
            .native
            .and_then(|n| exact(&n.top, at, |p| p.at))
            .filter(|p| p.admitted_at <= self.cut);
        select(original, native, self.cut, |p| p.admitted_at)
    }
    pub fn venue_before(self, at: Ts, admitted: Ts, max_age: i64) -> Option<&'a LiqVenuePoint> {
        let original = self.seed.hyperliquid[..self
            .seed
            .hyperliquid
            .partition_point(|p| p.sample_time <= at)]
            .last();
        let native = self.native.and_then(|n| {
            n.hyperliquid[..n.hyperliquid.partition_point(|p| p.sample_time <= at)]
                .iter()
                .rev()
                .find(|p| p.admitted_at <= self.cut)
        });
        let selected = match (original, native) {
            (Some(a), Some(b)) if a.sample_time == b.sample_time => {
                select(Some(a), Some(b), self.cut, |p| p.admitted_at)
            }
            (Some(a), Some(b)) if a.sample_time < b.sample_time => Some(b),
            (Some(a), _) => Some(a),
            (None, b) => b,
        }?;
        (i128::from(at.0) - i128::from(selected.sample_time.0) <= i128::from(max_age)
            && selected.admitted_at <= admitted)
            .then_some(selected)
    }
}

pub struct MinuteIter<'a> {
    original: &'a [LiqMinute],
    native: &'a [LiqMinute],
    cut: Ts,
}
impl<'a> Iterator for MinuteIter<'a> {
    type Item = &'a LiqMinute;
    fn next(&mut self) -> Option<Self::Item> {
        while self
            .native
            .first()
            .is_some_and(|m| m.admitted_at > self.cut)
        {
            self.native = &self.native[1..];
        }
        let left = self.original.first();
        let right = self.native.first();
        match (left, right) {
            (Some(a), Some(b)) if a.open_time == b.open_time => {
                self.original = &self.original[1..];
                self.native = &self.native[1..];
                Some(if a.admitted_at <= self.cut { a } else { b })
            }
            (Some(a), Some(b)) if a.open_time < b.open_time => {
                self.original = &self.original[1..];
                Some(a)
            }
            (_, Some(b)) => {
                self.native = &self.native[1..];
                Some(b)
            }
            (Some(a), None) => {
                self.original = &self.original[1..];
                Some(a)
            }
            (None, None) => None,
        }
    }
}
fn exact<T>(rows: &[T], at: Ts, key: impl Fn(&T) -> Ts) -> Option<&T> {
    rows.get(rows.partition_point(|p| key(p) < at))
        .filter(|p| key(p) == at)
}
fn select<'a, T>(
    original: Option<&'a T>,
    native: Option<&'a T>,
    cut: Ts,
    admitted: impl Fn(&T) -> Ts,
) -> Option<&'a T> {
    match (original, native) {
        (Some(a), Some(b)) if admitted(a) > cut => Some(b),
        (Some(a), _) => Some(a),
        (None, b) => b,
    }
}
