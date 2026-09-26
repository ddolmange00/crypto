//! Minimal JSON reader for the frozen golden rows (ARCHITECTURE §7-2 golden.v1). crypto-campaign
//! has no JSON dependency and adding one would change `Cargo.lock` (dependency changes need
//! approval, AGENTS §7), so the test reads the rows with this strict subset: objects, arrays,
//! strings (standard escapes), integers, `true`/`false`/`null`. Floats never occur in golden rows
//! (f64 values are carried as `{"f64b": "<hex bits>"}`) and are rejected.
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Json {
    Null,
    Bool(bool),
    Int(i128),
    Str(String),
    Arr(Vec<Json>),
    Obj(BTreeMap<String, Json>),
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl Reader<'_> {
    fn skip_ws(&mut self) {
        while self
            .bytes
            .get(self.at)
            .is_some_and(|b| b.is_ascii_whitespace())
        {
            self.at += 1;
        }
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.at).copied()
    }

    fn expect(&mut self, byte: u8) -> Result<(), String> {
        if self.peek() == Some(byte) {
            self.at += 1;
            Ok(())
        } else {
            Err(format!("expected `{}` at byte {}", byte as char, self.at))
        }
    }

    fn read_literal(&mut self, word: &str, value: Json) -> Result<Json, String> {
        if self.bytes[self.at..].starts_with(word.as_bytes()) {
            self.at += word.len();
            Ok(value)
        } else {
            Err(format!("bad literal at byte {}", self.at))
        }
    }

    fn read_value(&mut self) -> Result<Json, String> {
        self.skip_ws();
        match self.peek() {
            Some(b'{') => self.read_object(),
            Some(b'[') => self.read_array(),
            Some(b'"') => self.read_string().map(Json::Str),
            Some(b't') => self.read_literal("true", Json::Bool(true)),
            Some(b'f') => self.read_literal("false", Json::Bool(false)),
            Some(b'n') => self.read_literal("null", Json::Null),
            Some(b'-' | b'0'..=b'9') => self.read_int(),
            _ => Err(format!("unexpected byte at {}", self.at)),
        }
    }

    fn read_int(&mut self) -> Result<Json, String> {
        let start = self.at;
        if self.peek() == Some(b'-') {
            self.at += 1;
        }
        while self.peek().is_some_and(|b| b.is_ascii_digit()) {
            self.at += 1;
        }
        if matches!(self.peek(), Some(b'.' | b'e' | b'E')) {
            return Err(format!(
                "float at byte {start} (golden rows carry f64 as bits)"
            ));
        }
        let text = std::str::from_utf8(&self.bytes[start..self.at]).map_err(|e| e.to_string())?;
        text.parse::<i128>()
            .map(Json::Int)
            .map_err(|e| e.to_string())
    }

    fn read_hex4(&mut self) -> Result<u32, String> {
        let digits = self
            .bytes
            .get(self.at..self.at + 4)
            .ok_or("short \\u escape")?;
        let text = std::str::from_utf8(digits).map_err(|e| e.to_string())?;
        self.at += 4;
        u32::from_str_radix(text, 16).map_err(|e| e.to_string())
    }

    fn read_string(&mut self) -> Result<String, String> {
        self.expect(b'"')?;
        let mut out: Vec<u8> = Vec::new();
        loop {
            let byte = self.peek().ok_or("unterminated string")?;
            self.at += 1;
            match byte {
                b'"' => break,
                b'\\' => {
                    let escape = self.peek().ok_or("unterminated escape")?;
                    self.at += 1;
                    let ch = match escape {
                        b'"' => '"',
                        b'\\' => '\\',
                        b'/' => '/',
                        b'b' => '\u{8}',
                        b'f' => '\u{c}',
                        b'n' => '\n',
                        b'r' => '\r',
                        b't' => '\t',
                        b'u' => {
                            let code = self.read_hex4()?;
                            char::from_u32(code).ok_or("surrogate escapes are not used")?
                        }
                        _ => return Err(format!("bad escape at byte {}", self.at)),
                    };
                    let mut buffer = [0u8; 4];
                    out.extend_from_slice(ch.encode_utf8(&mut buffer).as_bytes());
                }
                other => out.push(other),
            }
        }
        String::from_utf8(out).map_err(|e| e.to_string())
    }

    fn read_array(&mut self) -> Result<Json, String> {
        self.expect(b'[')?;
        let mut items = Vec::new();
        self.skip_ws();
        if self.peek() == Some(b']') {
            self.at += 1;
            return Ok(Json::Arr(items));
        }
        loop {
            items.push(self.read_value()?);
            self.skip_ws();
            match self.peek() {
                Some(b',') => self.at += 1,
                Some(b']') => {
                    self.at += 1;
                    return Ok(Json::Arr(items));
                }
                _ => return Err(format!("bad array at byte {}", self.at)),
            }
        }
    }

    fn read_object(&mut self) -> Result<Json, String> {
        self.expect(b'{')?;
        let mut map = BTreeMap::new();
        self.skip_ws();
        if self.peek() == Some(b'}') {
            self.at += 1;
            return Ok(Json::Obj(map));
        }
        loop {
            self.skip_ws();
            let key = self.read_string()?;
            self.skip_ws();
            self.expect(b':')?;
            let value = self.read_value()?;
            if map.insert(key.clone(), value).is_some() {
                return Err(format!("duplicate key `{key}`"));
            }
            self.skip_ws();
            match self.peek() {
                Some(b',') => self.at += 1,
                Some(b'}') => {
                    self.at += 1;
                    return Ok(Json::Obj(map));
                }
                _ => return Err(format!("bad object at byte {}", self.at)),
            }
        }
    }
}

pub fn parse_json(text: &str) -> Result<Json, String> {
    let mut reader = Reader {
        bytes: text.as_bytes(),
        at: 0,
    };
    let value = reader.read_value()?;
    reader.skip_ws();
    if reader.at != reader.bytes.len() {
        return Err(format!("trailing data at byte {}", reader.at));
    }
    Ok(value)
}

impl Json {
    pub fn get(&self, key: &str) -> Result<&Json, String> {
        match self {
            Json::Obj(map) => map.get(key).ok_or_else(|| format!("missing `{key}`")),
            _ => Err(format!("`{key}`: not an object")),
        }
    }

    pub fn int(&self) -> Result<i128, String> {
        match self {
            Json::Int(value) => Ok(*value),
            other => Err(format!("not an integer: {other:?}")),
        }
    }

    pub fn str(&self) -> Result<&str, String> {
        match self {
            Json::Str(text) => Ok(text),
            other => Err(format!("not a string: {other:?}")),
        }
    }

    pub fn bool(&self) -> Result<bool, String> {
        match self {
            Json::Bool(value) => Ok(*value),
            other => Err(format!("not a bool: {other:?}")),
        }
    }

    pub fn arr(&self) -> Result<&[Json], String> {
        match self {
            Json::Arr(items) => Ok(items),
            other => Err(format!("not an array: {other:?}")),
        }
    }

    /// `{"f64b": "<16 hex digits>"}` → the f64 with those bits.
    pub fn f64_bits(&self) -> Result<f64, String> {
        let hex = self.get("f64b")?.str()?;
        u64::from_str_radix(hex, 16)
            .map(f64::from_bits)
            .map_err(|e| e.to_string())
    }
}
