use super::*;
use crate::dump::book::artifact::{
    Artifact, Budget, Format, OwnerSeed, Plain, PlainOwnerVec, Ref, Text, Value, body, fields,
    required_seed,
};
use serde::de::{MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::marker::PhantomData;

#[derive(Serialize)]
struct View<'a>(
    &'a str,
    Ts,
    Venue,
    Symbol,
    crypto_domain::num::Px,
    Digest32,
    Ts,
    &'a [Tf],
    Ref<'a, FactsMemoSnapshot>,
);
#[derive(Deserialize)]
struct Wire(
    String,
    Ts,
    Venue,
    Symbol,
    crypto_domain::num::Px,
    Digest32,
    Ts,
    Vec<Tf>,
    Value<FactsMemoSnapshot>,
);
impl Artifact for BorrowedHistorySnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        View(
            &self.schema,
            self.captured_at,
            self.venue,
            self.symbol,
            self.tick,
            self.config_hash,
            self.history_start,
            &self.stfs,
            Ref(&self.memo),
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let Wire(
            schema,
            captured_at,
            venue,
            symbol,
            tick,
            config_hash,
            history_start,
            stfs,
            Value(memo),
        ) = Wire::deserialize(deserializer)?;
        Ok(Self {
            schema,
            captured_at,
            venue,
            symbol,
            tick,
            config_hash,
            history_start,
            stfs,
            memo,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, BorrowedHistorySnapshot, 9, {
            schema: String => Text(budget); Text(budget),
            captured_at: Ts => Plain(PhantomData); Plain(PhantomData),
            venue: Venue => Plain(PhantomData); Plain(PhantomData),
            symbol: Symbol => Plain(PhantomData); Plain(PhantomData),
            tick: crypto_domain::num::Px => Plain(PhantomData); Plain(PhantomData),
            config_hash: Digest32 => Plain(PhantomData); Plain(PhantomData),
            history_start: Ts => Plain(PhantomData); Plain(PhantomData),
            stfs: Vec<Tf> => PlainOwnerVec(budget.limits(), PhantomData); PlainOwnerVec(budget.limits(), PhantomData),
            memo: FactsMemoSnapshot => OwnerSeed::new(budget.limits(), format); OwnerSeed::new(budget.limits(), format)
        })
    }
}
