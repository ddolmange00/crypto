//! C30-05 Python reference parity (PLAN I23; plan §1-3 "`pycompat.rs`를 운영 커널에 사용 금지"): replays
//! the Arm A golden rows of `scripts/research/golden_export_map.py`
//! (`tests/v3/golden/map/{swing,profile}/cases.jsonl`, golden.v1, `legacy_git_sha` = the export HEAD)
//! through the Rust twins and counts mismatches. Test-only: the rows are compiled in with
//! `include_str!`; no kernel code reads them.
//!
//! | golden | Arm A | Rust twin | compare |
//! |---|---|---|---|
//! | swing highs / lows | `market_data/indicators.py` `confirmed_swing_highs` / `_lows` | `producers::pivots::compute_confirmed_pivots` | (index, price e8) exact |
//! | swing ATR | `market_data/indicators.py` `wilder_atr_series` | `atr::compute_wilder_atr_series` | f64 bits |
//! | profile | `structure/profile.py` `build_volume_profile` | `producers::profile::build_volume_profile` | price_min · bin_size · poc · hvn f64 bits, abstained exact |
//!
//! No tolerance anywhere: every value is an integer or one the Rust doc claims bit for bit (atr.rs on
//! contiguous bars, profile.rs). The golden bars are contiguous; a profile row carries its Arm A
//! `LevelConfig` values, and a `kernel_config` row must equal `MapPolicy::v3_initial()`.
use std::collections::BTreeMap;
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Px, Rate, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::compute_wilder_atr_series;
use crypto_map::policy::{MapPolicy, VpNodeRule};
use crypto_map::producers::pivots::compute_confirmed_pivots;
use crypto_map::producers::profile::build_volume_profile;

type TestResult = Result<(), Box<dyn Error>>;

const SWING: &str = include_str!("../../../tests/v3/golden/map/swing/cases.jsonl");
const PROFILE: &str = include_str!("../../../tests/v3/golden/map/profile/cases.jsonl");
const HIGHS: &str = "market_data/indicators.py::confirmed_swing_highs";
const LOWS: &str = "market_data/indicators.py::confirmed_swing_lows";
const ATR: &str = "market_data/indicators.py::wilder_atr_series";
const VOLUME_PROFILE: &str = "structure/profile.py::build_volume_profile";
const DETAIL_LIMIT: usize = 20;

/// The canonical golden JSON subset: no floats (f64 travel as `{"f64b": "<16 hex>"}`).
#[derive(Debug, Clone, PartialEq, Eq)]
enum Json {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    Arr(Vec<Json>),
    Obj(BTreeMap<String, Json>),
}

struct Parser<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl Parser<'_> {
    fn parse(text: &str) -> Result<Json, String> {
        let mut parser = Parser {
            bytes: text.as_bytes(),
            pos: 0,
        };
        let value = parser.value()?;
        parser.skip_ws();
        if parser.pos != parser.bytes.len() {
            return Err(format!("trailing bytes at {}", parser.pos));
        }
        Ok(value)
    }

    fn skip_ws(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\r' | b'\n')) {
            self.pos += 1;
        }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.pos).copied()
    }

    fn expect(&mut self, byte: u8) -> Result<(), String> {
        self.skip_ws();
        if self.peek() != Some(byte) {
            return Err(format!("expected `{}` at {}", char::from(byte), self.pos));
        }
        self.pos += 1;
        Ok(())
    }

    fn value(&mut self) -> Result<Json, String> {
        self.skip_ws();
        match self.peek() {
            Some(b'{') => self.object(),
            Some(b'[') => self.array(),
            Some(b'"') => self.string().map(Json::Str),
            Some(b't') => self.literal("true", Json::Bool(true)),
            Some(b'f') => self.literal("false", Json::Bool(false)),
            Some(b'n') => self.literal("null", Json::Null),
            Some(b'-' | b'0'..=b'9') => self.integer(),
            other => Err(format!("unexpected {other:?} at {}", self.pos)),
        }
    }

    fn literal(&mut self, word: &str, value: Json) -> Result<Json, String> {
        if !self.bytes[self.pos..].starts_with(word.as_bytes()) {
            return Err(format!("expected `{word}` at {}", self.pos));
        }
        self.pos += word.len();
        Ok(value)
    }

    fn integer(&mut self) -> Result<Json, String> {
        let start = self.pos;
        if self.peek() == Some(b'-') {
            self.pos += 1;
        }
        while matches!(self.peek(), Some(b'0'..=b'9')) {
            self.pos += 1;
        }
        if matches!(self.peek(), Some(b'.' | b'e' | b'E')) {
            return Err(format!("float at {start}: golden rows carry f64 as f64b"));
        }
        let text = std::str::from_utf8(&self.bytes[start..self.pos]).map_err(|e| e.to_string())?;
        text.parse::<i64>()
            .map(Json::Int)
            .map_err(|e| format!("integer `{text}` at {start}: {e}"))
    }

    fn string(&mut self) -> Result<String, String> {
        self.expect(b'"')?;
        let mut out: Vec<u8> = Vec::new();
        loop {
            let byte = self.peek().ok_or("unterminated string")?;
            self.pos += 1;
            match byte {
                b'"' => break,
                b'\\' => {
                    let escape = self.peek().ok_or("unterminated escape")?;
                    self.pos += 1;
                    let decoded = match escape {
                        b'"' | b'\\' | b'/' => char::from(escape),
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => self.unicode_escape()?,
                        other => return Err(format!("bad escape `{}`", char::from(other))),
                    };
                    let mut buffer = [0u8; 4];
                    out.extend_from_slice(decoded.encode_utf8(&mut buffer).as_bytes());
                }
                other => out.push(other),
            }
        }
        String::from_utf8(out).map_err(|e| e.to_string())
    }

    fn unicode_escape(&mut self) -> Result<char, String> {
        let hex = self
            .bytes
            .get(self.pos..self.pos + 4)
            .ok_or("short \\u escape")?;
        self.pos += 4;
        let text = std::str::from_utf8(hex).map_err(|e| e.to_string())?;
        let code = u32::from_str_radix(text, 16).map_err(|e| e.to_string())?;
        char::from_u32(code).ok_or_else(|| format!("\\u{text} is not a scalar value"))
    }

    /// Items of a `[…]` or `{…}` body up to `close`, separated by `,` (the opener already read).
    fn sequence(
        &mut self,
        close: u8,
        mut item: impl FnMut(&mut Self) -> Result<(), String>,
    ) -> Result<(), String> {
        self.skip_ws();
        if self.peek() == Some(close) {
            self.pos += 1;
            return Ok(());
        }
        loop {
            item(self)?;
            self.skip_ws();
            match self.peek() {
                Some(b',') => self.pos += 1,
                Some(byte) if byte == close => {
                    self.pos += 1;
                    return Ok(());
                }
                other => return Err(format!("bad separator {other:?} at {}", self.pos)),
            }
        }
    }

    fn array(&mut self) -> Result<Json, String> {
        self.expect(b'[')?;
        let mut items = Vec::new();
        self.sequence(b']', |parser| parser.value().map(|value| items.push(value)))?;
        Ok(Json::Arr(items))
    }

    fn object(&mut self) -> Result<Json, String> {
        self.expect(b'{')?;
        let mut fields = BTreeMap::new();
        self.sequence(b'}', |parser| {
            parser.skip_ws();
            let key = parser.string()?;
            parser.expect(b':')?;
            let value = parser.value()?;
            match fields.insert(key, value) {
                None => Ok(()),
                Some(_) => Err(format!("duplicate key before {}", parser.pos)),
            }
        })?;
        Ok(Json::Obj(fields))
    }
}

impl Json {
    fn get(&self, key: &str) -> Result<&Json, String> {
        match self {
            Json::Obj(fields) => fields.get(key).ok_or_else(|| format!("missing `{key}`")),
            _ => Err(format!("`{key}` looked up on a non-object")),
        }
    }

    fn as_i64(&self) -> Result<i64, String> {
        match self {
            Json::Int(value) => Ok(*value),
            other => Err(format!("{other:?} is not an integer")),
        }
    }

    fn as_str(&self) -> Result<&str, String> {
        match self {
            Json::Str(value) => Ok(value),
            other => Err(format!("{other:?} is not a string")),
        }
    }

    fn as_bool(&self) -> Result<bool, String> {
        match self {
            Json::Bool(value) => Ok(*value),
            other => Err(format!("{other:?} is not a bool")),
        }
    }

    fn as_array(&self) -> Result<&[Json], String> {
        match self {
            Json::Arr(items) => Ok(items),
            other => Err(format!("{other:?} is not an array")),
        }
    }

    /// Bits of a `{"f64b": "<16 hex>"}` value (the harness encodes big-endian IEEE-754 bytes).
    fn as_f64_bits(&self) -> Result<u64, String> {
        let hex = self.get("f64b")?.as_str()?;
        if hex.len() != 16 {
            return Err(format!("f64b `{hex}` is not 16 hex digits"));
        }
        u64::from_str_radix(hex, 16).map_err(|e| e.to_string())
    }
}

/// Golden rows of one file after the golden.v1 header checks.
fn parse_rows(text: &str, primitive: &str) -> Result<Vec<Json>, Box<dyn Error>> {
    let mut rows = Vec::new();
    for (number, line) in text.lines().enumerate() {
        let row = Parser::parse(line).map_err(|e| format!("line {}: {e}", number + 1))?;
        let sha = row.get("legacy_git_sha")?.as_str()?;
        let header_ok = row.get("schema")?.as_str()? == "golden.v1"
            && row.get("primitive")?.as_str()? == primitive
            && row.get("compare")?.as_str()? == "exact"
            && sha.len() == 40
            && sha.bytes().all(|byte| byte.is_ascii_hexdigit());
        if !header_ok {
            return Err(format!("line {}: not golden.v1 {primitive} exact", number + 1).into());
        }
        rows.push(row);
    }
    if rows.is_empty() {
        return Err(format!("no {primitive} golden rows").into());
    }
    Ok(rows)
}

fn parse_tf(text: &str) -> Result<Tf, String> {
    match text {
        "H1" => Ok(Tf::H1),
        "H4" => Ok(Tf::H4),
        "D1" => Ok(Tf::D1),
        "W1" => Ok(Tf::W1),
        other => Err(format!("unsupported golden tf `{other}`")),
    }
}

/// Finalized bars of a row input: `[open_time_us, open_e8, high_e8, low_e8, close_e8, volume_e8]`.
fn build_bars(input: &Json) -> Result<Vec<Bar>, Box<dyn Error>> {
    let tf = parse_tf(input.get("tf")?.as_str()?)?;
    let mut bars = Vec::new();
    for row in input.get("bars")?.as_array()? {
        let cells: Vec<i64> = row
            .as_array()?
            .iter()
            .map(Json::as_i64)
            .collect::<Result<_, _>>()?;
        let &[open_time, open, high, low, close, volume] = cells.as_slice() else {
            return Err(format!("bar row {cells:?} is not 6 integers").into());
        };
        bars.push(Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Derived,
            },
            tf,
            open_time: Ts(open_time),
            open: Px(open),
            high: Px(high),
            low: Px(low),
            close: Px(close),
            volume: Vol(i128::from(volume)),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })?);
    }
    Ok(bars)
}

/// Compared values (one golden row can carry two checks) and mismatches with the first details.
#[derive(Default)]
struct Tally {
    checks: usize,
    mismatches: usize,
    details: Vec<String>,
}

impl Tally {
    fn record(&mut self, case_id: &str, matched: bool, detail: impl FnOnce() -> String) {
        self.checks += 1;
        if !matched {
            self.mismatches += 1;
            if self.details.len() < DETAIL_LIMIT {
                self.details.push(format!("{case_id}: {}", detail()));
            }
        }
    }
}

fn compare_pivots(row: &Json, bars: &[Bar], highs: bool, tally: &mut Tally) -> TestResult {
    let case_id = row.get("case_id")?.as_str()?;
    let k = usize::try_from(row.get("input")?.get("k")?.as_i64()?)?;
    let got: Vec<(i64, i64)> = compute_confirmed_pivots(bars, k)
        .into_iter()
        .filter(|pivot| pivot.high == highs)
        .map(|pivot| i64::try_from(pivot.index).map(|index| (index, pivot.price.0)))
        .collect::<Result<_, _>>()?;
    let mut expected = Vec::new();
    for pair in row.get("expected")?.get("pivots")?.as_array()? {
        let pair = pair.as_array()?;
        let [index, price] = pair else {
            return Err(format!("{case_id}: pivot {pair:?} is not [index, price]").into());
        };
        expected.push((index.as_i64()?, price.as_i64()?));
    }
    tally.record(case_id, got == expected, || {
        format!("rust {got:?} vs arm_a {expected:?}")
    });
    Ok(())
}

fn compare_atr(row: &Json, bars: &[Bar], tally: &mut Tally) -> TestResult {
    let case_id = row.get("case_id")?.as_str()?;
    let period = u32::try_from(row.get("input")?.get("period")?.as_i64()?)?;
    let got: Vec<Option<u64>> = compute_wilder_atr_series(bars, period)?
        .into_iter()
        .map(|value| value.map(f64::to_bits))
        .collect();
    let expected: Vec<Option<u64>> = row
        .get("expected")?
        .get("atr")?
        .as_array()?
        .iter()
        .map(|value| match value {
            Json::Null => Ok(None),
            other => other.as_f64_bits().map(Some),
        })
        .collect::<Result<_, _>>()?;
    let first = got.iter().zip(&expected).position(|(a, b)| a != b);
    tally.record(case_id, got == expected, || {
        format!(
            "{} vs {} values, first difference at {first:?}",
            got.len(),
            expected.len()
        )
    });
    Ok(())
}

#[test]
fn pycompat_swing_pivots_and_atr_match_arm_a() -> TestResult {
    let mut tally = Tally::default();
    let rows = parse_rows(SWING, "map_swing")?;
    for row in &rows {
        let bars = build_bars(row.get("input")?)?;
        match row.get("legacy_symbol")?.as_str()? {
            HIGHS => compare_pivots(row, &bars, true, &mut tally)?,
            LOWS => compare_pivots(row, &bars, false, &mut tally)?,
            ATR => compare_atr(row, &bars, &mut tally)?,
            other => return Err(format!("unknown swing legacy symbol `{other}`").into()),
        }
    }
    println!(
        "pycompat swing rows={} checks={} mismatch={}",
        rows.len(),
        tally.checks,
        tally.mismatches
    );
    assert_eq!(tally.mismatches, 0, "{}", tally.details.join("\n"));
    Ok(())
}

fn read_rule(config: &Json) -> Result<(u32, VpNodeRule, usize), Box<dyn Error>> {
    let bins = u32::try_from(config.get("bins")?.as_i64()?)?;
    let rule = VpNodeRule {
        peak_separation: Rate(config.get("peak_separation_e8")?.as_i64()?),
        min_structure_separation: Rate(config.get("min_structure_separation_e8")?.as_i64()?),
        hvn_mean_factor: Rate(config.get("hvn_mean_factor_e8")?.as_i64()?),
    };
    let minimum = usize::try_from(config.get("minimum_candles")?.as_i64()?)?;
    Ok((bins, rule, minimum))
}

fn compare_profile(row: &Json, policy: &MapPolicy, tally: &mut Tally) -> TestResult {
    let case_id = row.get("case_id")?.as_str()?;
    let input = row.get("input")?;
    let bars = build_bars(input)?;
    let (bins, rule, minimum) = read_rule(input.get("config")?)?;
    if bars.len() < minimum {
        return Err(
            format!("{case_id}: below Arm A minimum_candles (no Rust twin of that gate)").into(),
        );
    }
    if input.get("kernel_config")?.as_bool()? {
        let kernel = bins == policy.vp_bins && rule == policy.vp_nodes;
        tally.record(case_id, kernel, || {
            "Arm A LevelConfig differs from MapPolicy::v3_initial() VP rule".to_string()
        });
    }
    let got = build_volume_profile(&bars, bins, &rule);
    let expected = row.get("expected")?.get("profile")?;
    let matched = match (&got, expected) {
        (None, Json::Null) => true,
        (Some(profile), Json::Obj(_)) => {
            let hvn: Vec<u64> = expected
                .get("hvn")?
                .as_array()?
                .iter()
                .map(Json::as_f64_bits)
                .collect::<Result<_, _>>()?;
            profile.price_min.to_bits() == expected.get("price_min")?.as_f64_bits()?
                && profile.bin_size.to_bits() == expected.get("bin_size")?.as_f64_bits()?
                && profile.poc.to_bits() == expected.get("poc")?.as_f64_bits()?
                && profile
                    .hvn
                    .iter()
                    .map(|price| price.to_bits())
                    .collect::<Vec<_>>()
                    == hvn
                && profile.abstained == expected.get("abstained")?.as_bool()?
        }
        _ => false,
    };
    tally.record(case_id, matched, || {
        format!("rust {got:?} vs arm_a {expected:?}")
    });
    Ok(())
}

#[test]
fn pycompat_volume_profile_matches_arm_a() -> TestResult {
    let policy = MapPolicy::v3_initial();
    let mut tally = Tally::default();
    let rows = parse_rows(PROFILE, "map_profile")?;
    for row in &rows {
        let symbol = row.get("legacy_symbol")?.as_str()?;
        if symbol != VOLUME_PROFILE {
            return Err(format!("unknown profile legacy symbol `{symbol}`").into());
        }
        compare_profile(row, &policy, &mut tally)?;
    }
    println!(
        "pycompat profile rows={} checks={} mismatch={}",
        rows.len(),
        tally.checks,
        tally.mismatches
    );
    assert_eq!(tally.mismatches, 0, "{}", tally.details.join("\n"));
    Ok(())
}
