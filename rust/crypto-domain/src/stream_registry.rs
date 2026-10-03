//! Kernel input registry R1~R19 (ARCHITECTURE.md §3-3, I47). No IO.
//!
//! A stream that is not in [`STREAM_REGISTRY`] has no store handle (§3-3, DP-2 "선언 먼저"), and
//! the lake rows of the storage contract (§3-2) derive from this table only. Input and consumer
//! texts are copied from §3-3; the table is a `const` slice in registry order (no hashed maps).

/// How a registered stream is persisted (§3-3 "저장" column).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum StreamStorage {
    /// Lake partitions kept permanently (R1 "레이크 H1 영구", R3 · R5 · R6 "1m 영구", R4 "영구").
    LakePermanent,
    /// 1m rollup kept permanently, raw kept only as event slices (R9).
    RollupPermanentRawEventSlice,
    /// Rollup kept permanently, raw never stored (R10 "원시 0, OFI 롤업 영구").
    RollupPermanentRawNone,
    /// Written to the Tape and cut into event slices (R7).
    TapeAndEventSlice,
    /// Written to the ledger and the Tape (R11).
    LedgerAndTape,
    /// Never persisted: re-aggregated in memory (R2) or contained in another stream (R8).
    NotPersisted,
}

impl StreamStorage {
    /// Storage contract rows (§3-2 `#`) that receive the stream's bytes: `f` lake H1 · rollups,
    /// `h` active Tape, `k` event slices, `a` ledger.
    pub const fn store_rows(self) -> &'static [&'static str] {
        match self {
            Self::LakePermanent | Self::RollupPermanentRawNone => &["f"],
            Self::RollupPermanentRawEventSlice => &["f", "k"],
            Self::TapeAndEventSlice => &["h", "k"],
            Self::LedgerAndTape => &["a", "h"],
            Self::NotPersisted => &[],
        }
    }

    pub const fn is_persisted(self) -> bool {
        !matches!(self, Self::NotPersisted)
    }
}

/// One registry row (§3-3).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StreamSpec {
    /// `R1` … `R19`.
    pub id: &'static str,
    /// §3-3 "입력".
    pub input: &'static str,
    /// §3-3 "소비 함수".
    pub consumers: &'static [&'static str],
    pub storage: StreamStorage,
}

/// Registry R1~R19 in §3-3 order.
pub const STREAM_REGISTRY: &[StreamSpec] = &[
    StreamSpec {
        id: "R1",
        input: "확정봉 1m native(라이브 Binance USDⓈ-M klines REST, 과거 Binance/Kraken 아카이브)",
        consumers: &["map", "LSM", "trigger"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R2",
        input: "파생 TF 5m~MO1(ARCH §5-5 8종 중 1m 제외)",
        consumers: &["map", "LSM", "trigger"],
        storage: StreamStorage::NotPersisted,
    },
    StreamSpec {
        id: "R3",
        input: "mark 1m OHLC + mark_source 태그(S1~S4, STRATEGY EXEC-01)",
        consumers: &["shadow::protection", "feasibility", "equity"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R4",
        input: "funding(premiumIndex.lastFundingRate·정산 fundingRate)",
        consumers: &["비용 게이트", "펀딩 규칙", "회계"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R5",
        input: "OI(/fapi/v1/openInterest 1m 샘플)",
        consumers: &["thesis health THESIS_DEGRADE"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R6",
        input: "premiumIndex(mark·index·basis) 1m 샘플",
        consumers: &["R3 원천", "R4 원천"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R7",
        input: "top-20 호가 스냅샷 — 주문 게시·재페그·체결 판정 step에서만",
        consumers: &["shadow 페그", "TOB arm"],
        storage: StreamStorage::TapeAndEventSlice,
    },
    StreamSpec {
        id: "R8",
        input: "bookTicker(라이브)",
        consumers: &["메모리 페그 기준"],
        storage: StreamStorage::NotPersisted,
    },
    StreamSpec {
        id: "R9",
        input: "aggTrades 라이브 REST: 1m 롤업(taker buy/sell·count·CVD) 상시 + 원시는 주문 활성 구간 ±30분만",
        consumers: &["evidence_score(기록)", "큐 arm"],
        storage: StreamStorage::RollupPermanentRawEventSlice,
    },
    StreamSpec {
        id: "R10",
        input: "L2 depth WS(이 호스트 배달됨)",
        consumers: &["메모리 호가 → R7", "OFI 1m 롤업"],
        storage: StreamStorage::RollupPermanentRawNone,
    },
    StreamSpec {
        id: "R11",
        input: "capability · AuthorityChanged · TEXT 분류 봉투 · 거시 달력",
        consumers: &["전 커널"],
        storage: StreamStorage::LedgerAndTape,
    },
    StreamSpec {
        id: "R12",
        input: "포지셔닝 5m 스냅샷(전체 계정 롱숏비·상위 트레이더 포지션 롱숏비·OI 합계, Binance Vision metrics 아카이브·/futures/data 공개 REST)",
        consumers: &[
            "증거 RF3 · RF6(기록)",
            "청산맵 생산자 7(OI 합계, PLAN I38-b)",
        ],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R13",
        input: "Hyperliquid 공개 자산 컨텍스트 1m 샘플(metaAndAssetCtxs: OI·펀딩·mark·oracle·최대 레버리지, POST /info 읽기 전용, 전진 수집 전용)",
        consumers: &["청산맵 생산자 7(교차 venue OI, PLAN I38-b)"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R14",
        input: "미 거시 일간 초판(FRED/ALFRED: SP500·VIXCLS·DGS10·DTWEXBGS, vintage = 초판, available_at = 공개일 끝)",
        consumers: &["거시 레짐 증거 MACRO_REGIME(기록, PLAN I38-c)"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R15",
        input: "Kalshi MARKET_IMPLIED 예상값 · FRED/Kalshi 초판 실제값 · z 서프라이즈(CPI·PCE·NFP·FOMC, vintage = 발표일, available_at = release_at)",
        consumers: &["거시 서프라이즈 증거 MACRO_SURPRISE(기록, PLAN I38-f)"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R16",
        input: "Alternative.me 일별 공포탐욕(available_at PIT, I47 A8)",
        consumers: &["crypto_scenario::sentiment_ctx::evaluate_sentiment → FEAR_GREED(기록)"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R17",
        input: "DefiLlama 총 스테이블코인 공급(i128 USD e8, I47 A5)",
        consumers: &[
            "crypto_scenario::liquidity_ctx::evaluate_liquidity → STABLECOIN_LIQUIDITY(기록)",
        ],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R18",
        input: "CFTC TFF BTC/ETH 시장별 주간 포지션(공개 시각 PIT, I47 A7)",
        consumers: &["crypto_scenario::cot_ctx::evaluate_cot → COT_POSITIONING(기록)"],
        storage: StreamStorage::LakePermanent,
    },
    StreamSpec {
        id: "R19",
        input: "Binance/Bybit 닫힌 시간 합산 OI·가중 확정 펀딩(I47 B1/B2)",
        consumers: &[
            "crypto_scenario::oi_aggregate_ctx::evaluate_oi_aggregate → OI_AGGREGATE_FUNDING(기록, RF4 동일 계열)",
        ],
        storage: StreamStorage::LakePermanent,
    },
];

/// Registry row with this id (`"R7"`), `None` for an unregistered stream.
pub fn find_stream(id: &str) -> Option<&'static StreamSpec> {
    STREAM_REGISTRY.iter().find(|spec| spec.id == id)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registry_lists_r1_to_r19_in_order_with_consumers() {
        let ids: Vec<&str> = STREAM_REGISTRY.iter().map(|spec| spec.id).collect();
        let expected: Vec<String> = (1..=19).map(|n| format!("R{n}")).collect();
        assert_eq!(ids, expected);
        assert!(
            STREAM_REGISTRY
                .iter()
                .all(|spec| !spec.consumers.is_empty())
        );
    }

    #[test]
    fn find_stream_returns_registered_rows_only() {
        assert_eq!(
            find_stream("R9").map(|spec| spec.storage),
            Some(StreamStorage::RollupPermanentRawEventSlice)
        );
        assert!(find_stream("R20").is_none());
        assert!(find_stream("r1").is_none());
        assert!(!StreamStorage::NotPersisted.is_persisted());
        assert!(StreamStorage::NotPersisted.store_rows().is_empty());
        assert_eq!(StreamStorage::LedgerAndTape.store_rows(), &["a", "h"]);
    }
}
