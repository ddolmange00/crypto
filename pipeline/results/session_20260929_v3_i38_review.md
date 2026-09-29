# session 2026-09-29 — I38 컨텍스트 층 독립 검수(muse) · S1/S2 수정

## 목표
90% 컨텍스트 층 I38-a~f(`0ce73e1a~1..22e1044b`, 220 files, +18.6k) 마일스톤 독립 검수 1회 → S0~S2 반영 → I33 착수 전 정리.

## 검수
- 채널: opencode `muse-spark-1.3-contributor-free` xhigh, `--agent plan`(읽기 전용). 브리프·원문 = `session_20260929_v3_i38_review/{brief.md,muse_out.md}`.
- 결과: **S0 0건** · S1 3 · S2 3 · S3 2. 모든 S1/S2는 lead가 코드 대조로 확인했다.
- 결함 미발견으로 보고된 범위: 룩어헤드(replay/context 8종·evidence·macro_ctx·lake 행, vintage·Kalshi·ET/DST 포함), 홀드아웃(brief·liqmap dump·백필), 엔드포인트(공개 GET만, Hyperliquid `POST /info` 1건 서명 없음), 청산맵(PIT·정수 연산·단위).

## 수정 (S1·S2 전부)
| # | 등급 | 결함 | 수정 |
|---|---|---|---|
| 1 | S1 | Finnhub 오류 문자열에 `token=` 포함 URL이 실려 CLI stdout에 키 노출 | `text_feeds._get(label=)` — 오류는 URL 대신 `finnhub <category>` |
| 2 | S1 | Ollaya 장애 시 예외 전파 → CLI 중단·FALLBACK 행 미기록(보류 없음 = fail-open) | `laya_classify.LayaClassifyError`(TIMEOUT_OR_TRANSPORT/SCHEMA_INVALID/ENUM_INVALID) → `classify_event`가 FALLBACK 1경로 기록 |
| 3 | S1 | Ollaya choice가 enum 검증 없이 VALID 봉투로 들어감 → Rust 로더가 TEXT층 전체 거부 | choice ∈ §19 enum, confidence·relevance ∈ [0,1], score 유한 검사. `or "OTHER"` 등 빈값 치환 제거(부분 값 금지) |
| 4 | S2 | `read_active`가 `affected` 대신 입력 manifest로 활성 판정 | VALID는 `classification.affected`로 판정(FALLBACK 보류는 manifest 유지) |
| 5 | S2 | Ollama 고위험 VALID가 인용 0개로 통과(대조가 공허) | magnitude>0 또는 HIGH/CRITICAL인데 인용 0 → `QUOTE_MISMATCH` |
| 6 | S2 | outbox = `<lake>/text/` 단일 JSON 전체 재작성, 잠금·저장 계약 없음 | ARCHITECTURE §3 n행·`storage_policy.toml` store n대로 `data/exchange_v3/semantic/outbox/<YYYY-MM>.jsonl` 행 append + OS 파일 잠금 + fsync. Rust 로더는 월 파일 전부 읽음(`text_ctx::outbox_dir(lake_root)`), 행마다 `schema`·`deny_unknown_fields` |
| + | lead | TEXT 지문 digest가 분류 본문·input_hash를 빼고 시각·상태만 해시 → 내용이 다른 outbox가 같은 지문 | digest = (manifest, 봉투 전체) |

- 실제 outbox 데이터는 아직 없음(`data/lake/text` 부재 확인) → 이전 형식 이관 0. 실측 fixture 6행은 봉투 그대로 JSONL로 옮김(`text_ctx_fixture_real_output.jsonl`).
- CLI: `python -m crypto_semantic classify --input <m> --out data/exchange_v3/semantic/outbox`(ARCHITECTURE §4-1 `--out <outbox>`와 일치).

## 실행한 검증
- pytest `test_crypto_semantic_classify`·`_cli`·`test_text_events`: **19 passed** (신규 4: Ollaya 장애 FALLBACK·enum 밖 ENUM_INVALID·인용 없는 영향 주장 QUOTE_MISMATCH·Finnhub 키 비노출).
- cargo test `crypto-runtime --lib text_ctx`: **8 passed**(신규 1: manifest에는 있지만 affected에 없는 심볼은 비활성).
- cargo test `golden_decision_tape` 3 · `context_layer` 4 · `ablation_arms` 7: **전부 ok** — golden 불변(텍스트 행 없는 창).
- clippy `-p crypto-runtime --all-targets -D warnings` ok · fmt check ok · `safety_invariant_check` PASS.
- 전체 회귀는 돌리지 않음(공유 계약 변경은 TEXT 로더 경로 한 곳, 영향 시험으로 한정).

## 남은 위험 (기록만)
- S3 `crypto-map/liquidation/interval.rs:206` 구간 시작 OI 스냅샷 `admitted_at` 미검사 — staging `RevisionZero` 강제로 현재 미발현.
- S3 `crypto-store/lake` compaction 구 파일 orphan이 Z1 집계 밖 — ARCHITECTURE f행 "24h 유예 뒤 삭제" 구현 여부는 I34-b 저장 정비에서 확인.
- outbox 월 봉인(JSONL → Parquet+ZSTD)·Z5 집계 = I34-b 저장 정비 자동화 몫. `archive seal --store n`은 현재 arrows 입력을 받으므로 JSONL 변환 단계가 필요.
