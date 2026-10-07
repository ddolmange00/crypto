use super::Result;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub(crate) enum TokenKind {
    Unit = 0,
    None = 1,
    Some = 2,
    Bool = 3,
    I64 = 4,
    U64 = 5,
    I128 = 6,
    U128 = 7,
    F32 = 8,
    F64 = 9,
    Text = 10,
    Bytes = 11,
    SeqStart = 12,
    SeqEnd = 13,
    MapStart = 14,
    MapEnd = 15,
}

#[derive(Debug, Clone, Copy)]
pub(crate) enum Token<'a> {
    Unit,
    None,
    Some,
    Bool(bool),
    I64(i64),
    U64(u64),
    I128(i128),
    U128(u128),
    F32(u32),
    F64(u64),
    Text(&'a str),
    Bytes(&'a [u8]),
    SeqStart(Option<u64>),
    SeqEnd,
    MapStart(Option<u64>),
    MapEnd,
}
impl Token<'_> {
    pub(crate) fn kind(self) -> TokenKind {
        match self {
            Self::Unit => TokenKind::Unit,
            Self::None => TokenKind::None,
            Self::Some => TokenKind::Some,
            Self::Bool(_) => TokenKind::Bool,
            Self::I64(_) => TokenKind::I64,
            Self::U64(_) => TokenKind::U64,
            Self::I128(_) => TokenKind::I128,
            Self::U128(_) => TokenKind::U128,
            Self::F32(_) => TokenKind::F32,
            Self::F64(_) => TokenKind::F64,
            Self::Text(_) => TokenKind::Text,
            Self::Bytes(_) => TokenKind::Bytes,
            Self::SeqStart(_) => TokenKind::SeqStart,
            Self::SeqEnd => TokenKind::SeqEnd,
            Self::MapStart(_) => TokenKind::MapStart,
            Self::MapEnd => TokenKind::MapEnd,
        }
    }
}

#[derive(Clone, Copy)]
pub(crate) enum TextClass {
    FieldKey,
    EnumTag,
    Value,
}

pub(crate) trait TokenSink {
    fn push(&mut self, token: Token<'_>) -> Result<()>;
    fn push_text(&mut self, text: &str, _: TextClass) -> Result<()> {
        self.push(Token::Text(text))
    }
    fn begin_schema(&mut self, _: &'static str) {}
    fn end_schema(&mut self) {}
    fn begin_field(&mut self, _: &'static str) {}
    fn end_field(&mut self) {}
    fn begin_element(&mut self, _: u64) {}
    fn end_element(&mut self) {}
}
pub(crate) trait TokenSource {
    fn peek(&mut self) -> Result<Option<TokenKind>>;
    fn take(&mut self) -> Result<Token<'_>>;
}
