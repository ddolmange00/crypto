# I38 컨텍스트 층 읽기 전용 검수 보고

범위: `0ce73e1a~1..22e1044b` (I38-a~f, 220 files, +18.6k) 직접 `git diff` + 병렬 5영역 탐색 + 핵심 인용 직접 대조. 파일 수정 0. **S0 확정 차단 0건.**

## Findings

**S1 · `python/src/crypto_etl/sources/text_feeds.py:71,73,146` + `python/src/crypto_etl/text_cli.py:31-37` · Finnhub token 포함 URL이 에러 문자열 그대로 stdout에 출력된다.**
실패 시나리오: Finnhub HTTP/전송 에러 → `_get(url)`이 `token=<key>` 포함 URL을 `TextFeedError(f"{url}: ...")`에 담음 → `collect_all:200`이 `errors["finnhub_*"]=str(error)` 저장 → `text_cli:31-36` `_print({"errors": errors})`로 stdout/로그에 키 노출.
근거:
```python
# text_feeds.py:146
url = "https://finnhub.io/api/v1/news?" + urllib.parse.urlencode({"category": category, "token": api_key})
# text_feeds.py:71,73
raise TextFeedError(f"{url}: HTTP {error.code}") from None
raise TextFeedError(f"{url}: {type(error).__name__}: {error}") from None
```
`text_feeds.py:142-143`/`text_cli.py:3-4` "never logged/printed" 문서와 불일치. 대조: `fred.py`는 `f"FRED {path}: HTTP ..."`로 키 미포함. 수정 방향은 URL 대신 `f"finnhub {category}: ..."` (추정 아님, 직접 확인).

**S1 · `python/src/crypto_semantic/classify.py:92` · Ollaya 1차 실패에 FALLBACK 없이 예외가 전파된다.**
실패 시나리오: Ollaya 상주 다운/타임아웃 → `laya_classify.classify(text, ...)`(92행, `try` 밖)에서 `OllayaClientError` 상승 → `__main__.py:41-44`에도 catch 없음 → CLI 중단 + 해당 이벤트 FALLBACK 행 미기록 → fail-open 쪽으로 열린다.
근거:
```python
# classify.py:92 (try 없음)
laya = laya_classify.classify(text, base_url=ollaya_base_url)
# vs 107-109 Ollama 경로는 try/except → FALLBACK
try: result = ollama_classify.classify(...)
except OllamaClassifyError as error:
```

**S1 · `python/src/crypto_semantic/laya_classify.py:54-60` + `classify.py:58-69` · Ollaya enum 응답이 무검증으로 VALID 봉투에 들어간다.**
실패 시나리오: Ollaya가 `event_kind="MOONSHOT"` 반환 → `_answer()`가 `raw.get("choice")` 복사, `_laya_valid_envelope()`가 `"event_kind": laya.event_kind.choice or "OTHER"` 그대로 사용 → outbox VALID 기록 → Rust `replay/context/text_ctx.rs:140-143` `try_into().map_err(... refuse(row {index}))`가 행 하나 때문에 TEXT 로드 전체를 `Err`로 거부 (단일 불량 출력의 TEXT층 전체 DoS).
근거: Ollama 쪽은 `ollama_classify.validate_payload:119-151`에서 전 enum `ENUM_INVALID` 거부 vs Ollaya 쪽 검증 0. 직접 확인.

**S2 · `rust/crypto-runtime/src/replay/context/text_ctx.rs:199-224` · `read_active`가 `affected` 축소를 무시하고 `instrument_ids`만 본다.**
실패 시나리오: 키워드 오탐 `instrument_ids=["BTC","ETH"]`, Ollama가 `affected=["ETH"]`로 정정해도 `read_active(BTC)`가 `instrument_ids` 교집합(210-214행)으로命中 → BTC 카드에 `EVENT_IMPACT` Supporting/Conflicting 생성 (정밀도 누수).
근거:
```rust
// 210-214: 검사 대상이 row.instrument_ids이며 classification.affected 미등장
.row.instrument_ids.iter().filter_map(|id| read_core_symbol(id)).any(|core| core == symbol)
```
문서 196행 "active classification of its affected symbols"와 불일치. 적재 시 `affected ⊆ instrument_ids` 검사(144-154행)는 있으나 활성 판정에 미반영. 직접 확인.

**S2 · `python/src/crypto_semantic/ollama_classify.py:132-137` · 고위험 VALID에 `evidence_quotes` 0개 허용.**
실패 시나리오: 유휴 시 고위험 분류가 `evidence_quotes=[]`로 VALID 확정 → "원문 인용 대조" 감사 추적 공란.
근거:
```python
# 133행: len==0 통과, 상한만 검사
if not isinstance(quotes, list) or len(quotes) > schema.MAX_EVIDENCE_QUOTES ...
# 135-137: 빈 리스트면 대조 자체가 vacuous
for quote in quotes: if quote not in source_text
```
직접 확인.

**S2 · `python/src/crypto_semantic/outbox.py:100-106` · 단일 JSON에 상한·보존삭제·워터마크·락 없이 영구 append.**
실패 시나리오: 장기 수집 시 `data/lake/text/classification_outbox.v1.json` GB 성장 → 매 classify·매 replay `load_outbox` 전량 파싱·정렬·다이제스트(`text_ctx.rs:124-179`)로 OOM/지연, 만료 VALID·FALLBACK도 영구 적재, 동시 classify 2개 read-modify-write 경합 시 행 유실.
근거:
```python
document["rows"].append({...})
document["rows"].sort(key=lambda row: row["envelope"]["available_at"])
return write_canonical_json(...)
# 1-4행 "never edited or removed, only appended"; lake ingest의 create_writer_lock/validate_zone_cap이 여기엔 없음
```
부가 불일치(추정 아님, 경로 직접 확인): 정책상 `data/exchange_v3/semantic/outbox/` 월 JSONL vs 실제 `<lake>/text/classification_outbox.v1.json`(`outbox.py:19-20`) — 존캡 집계 우회 가능. 직접 확인.

**S3 · `rust/crypto-map/src/liquidation/interval.rs:206-209,245-247` · 구간 시작 OI 스냅샷 admitted 미검사 (latent).**
실패 시나리오: 동일 `open_time`에 `revision>0` 정정 늦게 도착 시 종료 전 결정이 미래 정정값으로 `delta=b-a` 계산. 현재는 staging `RevisionZero` 강제 + lag 단조로 미발현 → hardening 수준.
근거:
```rust
let first = find_exact(&inputs.oi, start, |p| p.at); // admitted 미검사
let last = find_exact(&inputs.oi, end, |p| p.at).filter(|p| p.admitted_at <= admitted);
```
직접 확인.

**S3 · `rust/crypto-store/src/lake/mod.rs:21-24`, `compact.rs:1-6` · orphan 영구 잔류 + 존캡 미집계 (latent).**
실패 시나리오: compact 반복·ingest 크래시 재시도마다 구 파일 orphan 누적, `validate_zone_cap`은 listed만 보므로 Z1 통과 → 실디스크 가득.
근거: `mod.rs:21-24` "nothing deletes them", `compact.rs` "never deleted here". 직접 확인 (mod.rs만 직접, compact/ingest 집계 제외는 탐색기 인용이므로 추정 표시: 해당 부분은 탐색 결과 인용).

## 확인했는데 문제 없는 항목 (한 줄씩)

- 확인 범위: `replay/context` 8종·`scenario evidence/book-evidence/macro_ctx` 4종·`micro-evidence/options/text/cross_venue`·`store context_rows`·`lake_context_rows/macro_actual·calendar·daily·expectation·surprise(+fetch)` — 결정시각 t 이후 `available_at` 행 판독·vintage 개정치·Kalshi 스냅샷·일간 마감전 사용·뉴스 published/ingested 혼동·펀딩 정산/OI 5m/ET-DST 혼동에 해당하는 확정 룩어헤드(S0/S1) 미발견 (직접 + 탐색 대조, 잔여 가정은 코드 내 `# unverified initial` 명시 범위).
- 확인 범위: `brief.py`·`brief_market.py`·`dump/liqmap.rs`·`dump/mod.rs`·`replay/driver·lines·inputs`·백필 CLI 6종·`context_layer·macro_context·options_cross_venue·dump_cli` 테스트 + golden `btc_2026_08`·`fx0918b` — 홀드아웃 읽기·노출 미발견 (`HoldoutLedger::load→LakeMonths::open→ReadRefused 스킵`, `read_history_start=WARMUP_AFTER_LOCK`, golden 모두 BURNED 내부·FINAL과 비중첩).
- 확인 범위: `live/{endpoint,hyperliquid,transport,ingest,policy,census}` + `sources/{binance_public,binance_context,binance_vision,bybit,okx,coinbase,deribit,fred,kalshi,us_calendars}` + `*_fetch` + `*_guard` 테스트 + `no_private_capability.rs` — POST는 `hyperliquid.rs` 고정 `POST /info` 1건만(서명·헤더 없음), 나머지 GET + `hmac/signature/X-MBX/private/order/account/listenKey` 코드 없음, allowlist 정상. 주문/서명/private 경로 S0 없음 (상기 S1 키-로그 1건 제외).
- 확인 범위: `crypto_semantic/*` + `text_events/cli` + `llm_fallback.rs`·`text_ctx.rs`·`EVENT_IMPACT` — Ollama 3중 방어(JSON Schema+validate+deny_unknown_fields+로더 재검증), `C_MIN=0.5` 양경로 강제, idle-unknown fail-closed, outbox append-only·멱등, `EVENT_IMPACT` 기록전용(`evidence_score=0`, FALLBACK은 신규카드 보류만·축소/보호 무영향) — LLM 단독 위험증가 경로 미발견 (상기 S1×2/S2×2 제외).
- 확인 범위: `crypto-map/liquidation` 7종 + `replay/context/liquidation.rs` + `lake context/hl rows` + `liquidation_map.rs` — 미래가격/OI(`admitted_at<=admitted<=at`+배리어+trailing-consume), 0나누기·NaN(정수연산+분모 가드), 단위(e8 일관, `coins=ΔOI_e8×share/total→notional=coins×vwap/E8`) 미발견; 레이크 신행 4종 `LakeStream`+`ROLLUP_PERMANENT`+staging Z7+ingest Z1+writer락으로 무한 append 불가 (상기 S2/S3 latent 2건 제외).
