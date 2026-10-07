//! One caller-owned expanded allocation budget across the original seed, before native restore.
//! Named outer/source/context DTOs and legacy book bodies retain their original field contracts.
use super::*;
use crate::dump::book::artifact::{Budget, Plain, PlainVec, Text, fields};
use serde::de::{DeserializeSeed, MapAccess, SeqAccess, Visitor};
use std::fmt;
use std::marker::PhantomData;

pub(super) struct Seed(pub SnapshotLimits);
impl<'de> DeserializeSeed<'de> for Seed {
    type Value = OriginalSeed;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        SeedBody(&mut Budget::new(self.0)).deserialize(d)
    }
}
struct SeedBody<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for SeedBody<'_> {
    type Value = OriginalSeed;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("caller-bounded original resident seed v1")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let budget = self.0;
        let (schema, seed_at, venue, bindings, sources) = fields!(map, {
            schema: String => Text(budget),
            seed_at: Ts => Plain(PhantomData),
            venue: Venue => Plain(PhantomData),
            bindings: Vec<ResidentSourceIdentity> => PlainVec::new(budget),
            sources: Vec<OriginalSource> => Sources(budget),
        });
        Ok(OriginalSeed {
            schema,
            seed_at,
            venue,
            bindings,
            sources,
        })
    }
}
impl<'de> DeserializeSeed<'de> for SeedBody<'_> {
    type Value = OriginalSeed;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_map(self)
    }
}
struct Sources<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for Sources<'_> {
    type Value = Vec<OriginalSource>;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("caller-bounded original source owners")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        self.0.check_hint(seq.size_hint())?;
        let mut rows = Vec::new();
        while let Some(row) = seq.next_element_seed(Source(self.0))? {
            self.0.reserve(&mut rows)?;
            rows.push(row);
        }
        Ok(rows)
    }
}
impl<'de> DeserializeSeed<'de> for Sources<'_> {
    type Value = Vec<OriginalSource>;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_seq(self)
    }
}
struct Source<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for Source<'_> {
    type Value = OriginalSource;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original symbol/book/context owner")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let budget = self.0;
        let (symbol, history_start, book, context) = fields!(map, {
            symbol: Symbol => Plain(PhantomData),
            history_start: Ts => Plain(PhantomData),
            book: BarBookSnapshot => book::Seed(budget),
            context: OriginalContext => Context(budget),
        });
        Ok(OriginalSource {
            symbol,
            history_start,
            book,
            context,
        })
    }
}
impl<'de> DeserializeSeed<'de> for Source<'_> {
    type Value = OriginalSource;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        self.0.charge::<D::Error>(1)?;
        d.deserialize_map(self)
    }
}
struct Context<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for Context<'_> {
    type Value = OriginalContext;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original bounded positional context rows")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let budget = self.0;
        let (
            trades,
            trade_coverage,
            funding,
            funding_coverage,
            positioning,
            positioning_coverage,
            liquidation,
        ) = fields!(map, {
            trades: Vec<TradeTuple> => PlainVec::new(budget),
            trade_coverage: Vec<(Ts, Ts)> => PlainVec::new(budget),
            funding: Vec<FundingTuple> => PlainVec::new(budget),
            funding_coverage: Vec<(Ts, Ts)> => PlainVec::new(budget),
            positioning: Vec<PositioningTuple> => PlainVec::new(budget),
            positioning_coverage: Vec<(Ts, Ts)> => PlainVec::new(budget),
            liquidation: Option<OriginalLiquidation> => MaybeLiquidation(budget),
        });
        Ok(OriginalContext {
            trades,
            trade_coverage,
            funding,
            funding_coverage,
            positioning,
            positioning_coverage,
            liquidation,
        })
    }
}
impl<'de> DeserializeSeed<'de> for Context<'_> {
    type Value = OriginalContext;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_map(self)
    }
}
struct MaybeLiquidation<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for MaybeLiquidation<'_> {
    type Value = Option<OriginalLiquidation>;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original optional liquidation owner")
    }
    fn visit_none<E: serde::de::Error>(self) -> Result<Self::Value, E> {
        Ok(None)
    }
    fn visit_unit<E: serde::de::Error>(self) -> Result<Self::Value, E> {
        Ok(None)
    }
    fn visit_some<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        Liquidation(self.0).deserialize(d).map(Some)
    }
}
impl<'de> DeserializeSeed<'de> for MaybeLiquidation<'_> {
    type Value = Option<OriginalLiquidation>;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_option(self)
    }
}
struct Liquidation<'a>(&'a mut Budget);
impl<'de> Visitor<'de> for Liquidation<'_> {
    type Value = OriginalLiquidation;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original bounded liquidation rows")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let budget = self.0;
        let (data_start, minutes, oi, top, hyperliquid) = fields!(map, {
            data_start: Ts => Plain(PhantomData),
            minutes: Vec<MinuteTuple> => PlainVec::new(budget),
            oi: Vec<OiTuple> => PlainVec::new(budget),
            top: Vec<TopTuple> => PlainVec::new(budget),
            hyperliquid: Vec<VenueTuple> => PlainVec::new(budget),
        });
        Ok(OriginalLiquidation {
            data_start,
            minutes,
            oi,
            top,
            hyperliquid,
        })
    }
}
impl<'de> DeserializeSeed<'de> for Liquidation<'_> {
    type Value = OriginalLiquidation;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_map(self)
    }
}
