---
type: session
status: active
updated: 2026-07-20
tags: [campaign, docs, review, codex, upgrade]
---

# 밤샘 캠페인 — 문서 최신화 + 전체 독립검수 + 보완 업그레이드 + 봇 재점화 (2026-07-20 밤)

> 대표님 지시(/loop): 문서정리 최신화 → codex 독립검수 전체 → 부족/보완 싹 보완 업그레이드 →
> codex "결함 없음" 판정 시 봇 첫 가동(=재점화). 질문은 건의사항.md에. 루프 무중단.
> 지휘=Fable, 서브=opus/codex/grok 작업 난이도별 배정.

## 진행 보드

| # | 단계 | 상태 | 증거 |
|---|---|---|---|
| A0 | stale 참조 전수조사 (researcher/opus) | ✅ 완료 — 5카테고리 findings (가드 공백 S2 2건 포함) | 본 파일 §조사 요약 |
| A | 보완 4트랙 병렬 (opus): ①safety_invariant_check·hooks V3 재배선+drift룰 ②CLAUDE/PHASE/AGENTS/README/PLAN/CHECKLIST 갱신 ③review_stack·agents·prompts·deep-review.js·ops V3 경로화 ④V2 잔존 스크립트·루트 테스트 은퇴 | 🟡 ①~③ **마감검증 완료(08:00)** — 기존 편집 22파일 정합 확인 + prompts 7파일 추가 정정(_SHARED_DOCTRINE·coder·documentation_curator·researcher·qa·blog_writer/reviewer — purge된 V2 트리 현존 서술·은퇴 testnet venue 선언 제거), prompt_drift_audit·safety_invariant_check EXIT=0, S0=0. defer: qa.md §4 smoke V3-API 정식 재작성·media_planner testnet 라벨 정리. ④ 진행 중 | 본 행 + 에이전트 보고 |
| B | codex 독립검수 스윕 (pass1: 실행·리스크·관리 크리티컬 경로, xhigh) | ✅ 완료(07:44) — **DEFECTS_FOUND: S0 4·S1 3·S2 5·S3 1 (13건), 점화 게이트 FAIL.** 실주문/서명/사설 endpoint 누수는 미발견. 487k tokens | scratchpad(bb398d83)/codex_review_pass1_critical.md → 추출본 codex_pass1_report.md |
| B-v | findings 13건 실코드 대조(REFUTE, opus 2기: S0 4건 / S1~S3 9건) | 🟡 진행 | (보고 대기) |
| B2 | 추가 검수 스윕 (observe/scenario/entry/learn + grok 가산 + deep-review) | ⬜ | |
| C | findings 보완 (accepted만, 실코드 대조 후) | ⬜ | |
| D | 재검수 → codex 무결(CLEAN) 판정 | ⬜ | |
| E | 봇 재점화 (업그레이드 코드로 재시작, paper-shadow 불변) | ⬜ | |

## 베이스라인 (착수 시점)

- 브랜치 `feat/flow-v3-baseline` @ `5dbc104`, working tree clean.
- `pytest -q tests/auto_trade` **EXIT=0 전체 통과** (2회 확인, 2026-07-20 밤).
- V3 runtime 가동 중(05:03~, `auto_trade.app run`), 대시보드 9102 가동 중.
- codex CLI 0.144.6 (model gpt-5.6-sol) 사용 가능 확인.

## 결정 사항

- 독립검수 최종 판정 채널 = **codex**(대표님 오늘 지시 명시 — 07-18 "codex 중단"을 override), grok = 가산 렌즈. 건의사항 2026-07-20-02에 확인 요청 기재.
- "봇 첫 가동" = 무결 판정 후 업그레이드 코드 재점화로 해석(봇은 이미 05:03부터 가동 중).

## 조사 요약 (A0 — stale 전수, researcher/opus 2026-07-20)

- **S0 없음.** 인접 S2 2건: ①`safety_invariant_check.py`가 삭제된 V2 경로(kill 앵커 포함)를 무조건 검사 → 항상 exit 1 = 안전 정적 가드 무력화 ②`.claude/hooks/*` 가드 스코프가 V2 경로 기준 → V3 트리(00_auto_trade)가 가드 밖.
- 문서 stale: CLAUDE.md §3(모듈 표 34행 전면)·§4(V2 플래그 "현재 기본값" 서술 무효 — V3 getenv 소비=TELEGRAM_* 2키뿐) / PHASE.md :50-51·§3표·§6 / AGENTS.md 5곳 / README·PLAN·CHECKLIST 헤더 "V2 보존" 문구.
- 지침 표면 stale: review_stack.md·.claude/agents 6파일(backtester는 역할 자체가 삭제된 backtest.py)·deep-review.js focus 매핑·orchestrator.md·pipeline/prompts 7파일·ops/ 3파일.
- 스크립트: 확정 깨짐 다수(bot_healthcheck·bot_ctl·sl_grid_search·analyze_* lazy import 계열 등) + 루트 tests 79개 잔존(일부 삭제 파일 assert). V3 게이트(tests/auto_trade)는 무영향.
- 설정: config/policy_env_vars.json "binance_virtual" 잔존 · .env CRYPTO_* ~90키 orphan 후보(→ uncertain, 실측 후 판정) · .env.example 부재.

## Findings 원장 (S0~S3 × accepted/rejected/uncertain)

**codex pass1 (07:44, DEFECTS_FOUND 13건) — S0 4건 실코드 REFUTE 재판정 완료(opus, 08:05). 환각 0 — 4건 전부 메커니즘 사실. 등급 재판정:**

| # | codex 주장 | 판정 | 재판정 | 처리 |
|---|---|---|---|---|
| 1 | manual kill clear 시 metric kill 소실 one-tick 창 (`infra/kill.py:638-647`) | accepted | S0→**S2** (docstring 명문화·self-healing·운영자 오용 의존·paper 실주문 0) | 하드닝(manual 독립 축 OR 계산) 구현 예정 |
| 2 | EXCHANGE_DEGRADED가 manual KILL_EXIT flatten 보류 (`manage/priority.py:44-51,239-242`) | accepted | S0→**S2** (의도된 degraded-first 정책·stop 보호 유지·해소 시 정상 승격) | **정책 판단 → 건의사항 2026-07-20-04**, 기본값=현행 유지+계약 문서화 |
| 3 | 재시작 시 DD>25%면 durable peak 폐기 → drawdown kill(15%) 무경보 무력화 (`risk/portfolio_reducer.py:247-254`, `peak_guard_reason` 소비자 0) | accepted | S0→**S1** (kill 코드 우회 아닌 휴리스틱 false-negative·paper. **실거래 전환 시 S0 승격 필수**) | 수정: peak 보존+integrity kill+명시 복구. 오늘 구현 |
| 4 | manage REDUCE/ADD fill `observed_at=now` backdate — depth(book.as_of>now) 소비 후 과거 stamp → attribution/PIT lookahead (`app/manage_execution.py:1631,2357`; entry 경로 `entry_execution.py:518,550`은 올바른 `observed_at=book.as_of`) | accepted | **S0 유지** (학습 lookahead — review_stack §3·§5) | 수정: `observed_at=book.as_of` + store 불변식 가드 + 테스트. 오늘 구현(최우선) |

**S1~S3 9건(#5~13) 재판정 완료(opus, 08:15):**

| # | codex | 재판정 | 판정 | 처리 |
|---|---|---|---|---|
| 5 | S1 | S3 | accepted(기전 사실, "무제한"은 과장 — trigger in-zone·실현R 정직 회계·bounded) | defer(실 venue 전환 시 marketable-limit cap) |
| 6 | S1 | S2 | accepted(산술 정확 — TP1 partial 재시도 fraction 재적용, 수렴하나 초과 청산) | Slice-3 (target qty durable 고정) |
| 7 | S1 | S2 | accepted(activation-bar OHLC 모호성의 문서화된 보수 선택 — 낙관 편향 실재) | defer(trade-tick 데이터 필요) |
| **8** | S2 | **S2·최우선** | **accepted — 런타임 실성립**: exact-watermark 계약(snapshot_registry `current()` == 비교) vs wall-clock now → 포지션 보유 즉시 `mark snapshot unavailable` → manage 레인+portfolio-heat 게이트 무력화+`reducer_unavailable` kill. fake MarkReader 테스트 사각이 가려옴 | **Slice-2 (coherent≤watermark+freshness 계약 + 실 registry 통합테스트)** |
| 9 | S2 | S2 | 앞부분 accepted(BE+ stop ADD가 context ValueError로 차단 — fail-closed지만 불타기 저해) / abs 오산 주장 rejected(도달불가) | Slice-3 (profit-side stop 허용+risk=max(loss,0)) |
| 10 | S2 | S3 | 실용 rejected(fencing token이 실 가드 — TTL backdate exploit 불가) | defer(txn-clock nit) |
| 11 | S2 | S2 | accepted(보호 leg 0 orphan은 boot reconcile 누락 확정 — entry-lane 치유 경로는 #8에 걸려 교착 가능) | Slice-2 (#8과 묶음) |
| 12 | S2 | S2 | accepted(manage frame-age gate 부재 — watch는 있는데 manage만 없음, 계층 비일관) | Slice-2 (#8과 묶음, 동일 SSOT 재사용) |
| 13 | S3 | S3 | accepted(binance_virtual/PAPER_REPLAY enum·EffectEndpoint scaffold dead 잔존 — build_runtime 미참조) | Slice-3 (via-negativa 제거) |

**수정 슬라이스 계획(파일 충돌 방지 순차):** Slice-1=#4+#3 → Slice-2=#8+#11+#12(coherent 계약·boot orphan·freshness) → Slice-3=#1 하드닝+#6+#9+#13 → 전체 pytest → 2-lens(safety-auditor+quant-reviewer REFUTE) → codex pass2 재검수. defer 확정=#5·#7·#10(사유 상기).

**Slice-1 ✅ 완료(08:27, opus):** #4 — `_fill_reduce`/`_fill_add` observed_at을 `book.as_of`(=accepted_at)로 통일(entry 경로와 정합, 동류 전수 스캔: `simulate_aggressive_fill` 호출 3곳뿐·나머지 now는 market-data 미소비라 정상). #3 — peak 폐기 제거→`max(peak,equity)` 보존, true drawdown이 `drawdown:limit`(0.15) 자연 trip, 사유 `peak_sanity_exceeded_preserved` 영속. 변경 5파일(소스2+테스트3), **2339 passed**, 수정 전 FAIL 5건 git-stash 실측. Slice-2 가동 중.
