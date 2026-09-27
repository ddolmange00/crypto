//! Core symbols, venues and trade side (ARCHITECTURE.md §2 · §5-5 · §6-3 rule 6). No IO.
//!
//! [`Symbol`] holds exactly the five core symbols (STRATEGY §5 SC-CORE ⑧, §8 RISK-00 5): a
//! non-core symbol has no value of this type, so text that names one is refused where it becomes a
//! `Symbol` (envelope load, intent parsing) with `SYMBOL_NOT_ALLOWED` (T45).
use std::fmt;

use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

/// The five core symbols. Declaration order = `symbol_rank` order (§5-5), so the derived `Ord`
/// sorts BTC, ETH, SOL, XRP, BNB.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Symbol {
    BTC,
    ETH,
    SOL,
    XRP,
    BNB,
}

/// Every core symbol in `symbol_rank` order.
pub const CORE_SYMBOLS: [Symbol; 5] = [
    Symbol::BTC,
    Symbol::ETH,
    Symbol::SOL,
    Symbol::XRP,
    Symbol::BNB,
];

/// Tape total-order key component (§5-5): BTC 0, ETH 1, SOL 2, XRP 3, BNB 4.
pub const fn symbol_rank(symbol: Symbol) -> u8 {
    match symbol {
        Symbol::BTC => 0,
        Symbol::ETH => 1,
        Symbol::SOL => 2,
        Symbol::XRP => 3,
        Symbol::BNB => 4,
    }
}

/// Text that names no core symbol (T45).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("SYMBOL_NOT_ALLOWED: `{code}` is not one of BTC·ETH·SOL·XRP·BNB (T45)")]
pub struct SymbolNotAllowed {
    pub code: String,
}

impl Symbol {
    /// Canonical code (`"BTC"` …), also the serialized form.
    pub const fn code(self) -> &'static str {
        match self {
            Self::BTC => "BTC",
            Self::ETH => "ETH",
            Self::SOL => "SOL",
            Self::XRP => "XRP",
            Self::BNB => "BNB",
        }
    }

    /// Exact canonical code only (no case folding, no venue suffix).
    pub fn parse(code: &str) -> Result<Symbol, SymbolNotAllowed> {
        CORE_SYMBOLS
            .into_iter()
            .find(|symbol| symbol.code() == code)
            .ok_or_else(|| SymbolNotAllowed {
                code: code.to_string(),
            })
    }

    /// Binance USDⓈ-M perpetual code (`"BTCUSDT"`), the Arm A `CORE_SYMBOLS` spelling
    /// (`00_auto_trade/src/auto_trade/storage/config.py`).
    pub const fn binance_um_code(self) -> &'static str {
        match self {
            Self::BTC => "BTCUSDT",
            Self::ETH => "ETHUSDT",
            Self::SOL => "SOLUSDT",
            Self::XRP => "XRPUSDT",
            Self::BNB => "BNBUSDT",
        }
    }

    /// Inverse of [`Symbol::binance_um_code`]; any other code is `SYMBOL_NOT_ALLOWED`.
    pub fn from_binance_um_code(code: &str) -> Result<Symbol, SymbolNotAllowed> {
        CORE_SYMBOLS
            .into_iter()
            .find(|symbol| symbol.binance_um_code() == code)
            .ok_or_else(|| SymbolNotAllowed {
                code: code.to_string(),
            })
    }
}

impl fmt::Display for Symbol {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.code())
    }
}

impl Serialize for Symbol {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(self.code())
    }
}

impl<'de> Deserialize<'de> for Symbol {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let code = String::deserialize(deserializer)?;
        Symbol::parse(&code).map_err(D::Error::custom)
    }
}

/// Market venue. Binance USDⓈ-M is the live and H1 source; Kraken enters only as archive data
/// (ARCHITECTURE.md §1-1 last paragraph); Hyperliquid enters only as public read-only context
/// (registry R13 asset contexts, PLAN I38-b — never an execution venue). Serialized as the lake
/// directory name (`binance_um`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum Venue {
    #[serde(rename = "binance_um")]
    BinanceUm,
    #[serde(rename = "kraken")]
    Kraken,
    #[serde(rename = "hyperliquid")]
    Hyperliquid,
}

/// Tape total-order key component (§5-5). The canon names no venue order; declaration order is
/// used (Binance USDⓈ-M first).
pub const fn venue_rank(venue: Venue) -> u8 {
    match venue {
        Venue::BinanceUm => 0,
        Venue::Kraken => 1,
        Venue::Hyperliquid => 2,
    }
}

/// Position direction (one-way account, D-27).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Side {
    Long,
    Short,
}
