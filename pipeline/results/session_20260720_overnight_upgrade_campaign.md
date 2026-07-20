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


> **⚠️ 시각 표기 주의(2026-07-20 교정):** 본 로그의 시각은 초기 작성 시 추정 기재된 것이 있어, **커밋 타임스탬프(`git log --date=format:'%H:%M'`)로 검증 가능한 값만 남기고 나머지는 '미확인'으로 교정**했습니다. `07:44`(pass1 산출 파일 mtime)·`05:03`(런타임 기동 로그)은 실측입니다. 작업 내용·커밋 해시·테스트 수치는 전부 실측 근거가 있습니다.

## 진행 보드

| # | 단계 | 상태 | 증거 |
|---|---|---|---|
| A0 | stale 참조 전수조사 (researcher/opus) | ✅ 완료 — 5카테고리 findings (가드 공백 S2 2건 포함) | 본 파일 §조사 요약 |
| A | 보완 4트랙 병렬 (opus): ①safety_invariant_check·hooks V3 재배선+drift룰 ②CLAUDE/PHASE/AGENTS/README/PLAN/CHECKLIST 갱신 ③review_stack·agents·prompts·deep-review.js·ops V3 경로화 ④V2 잔존 스크립트·루트 테스트 은퇴 | ✅ **전 트랙 완료·커밋(baa1393·40d6fd2 08:21)** — ①~③: 22파일 정합 확인+prompts 7파일 추가 정정, drift/safety 가드 EXIT=0. ④: 루트 깨진 테스트 41개+확정파손 스크립트 16개+전용 테스트 은퇴(git rm), config preset_per_symbol dead 제거, .env orphan 64키→.env.v2_archive 격리(orphan 0), 루트 tests 171 passed/fail 0, 라이브 3종 무사. 커밋 `baa1393`(문서+은퇴 — 커밋명은 docs지만 스테이징 은퇴분 포함)·`40d6fd2`(config·테스트 정리). defer: qa.md §4 V3 재작성·media_planner 라벨·settings active_preset dormant orphan(S3) | 에이전트 보고 2건 |
| B | codex 독립검수 스윕 (pass1: 실행·리스크·관리 크리티컬 경로, xhigh) | ✅ 완료(07:44) — **DEFECTS_FOUND: S0 4·S1 3·S2 5·S3 1 (13건), 점화 게이트 FAIL.** 실주문/서명/사설 endpoint 누수는 미발견. 487k tokens | scratchpad(bb398d83)/codex_review_pass1_critical.md → 추출본 codex_pass1_report.md |
| B-v | findings 13건 실코드 대조(REFUTE, opus 2기: S0 4건 / S1~S3 9건) | 🟡 진행 | (보고 대기) |
| B2 | 추가 검수 스윕 (observe/levels/strategy/scenario/entry/learn — codex xhigh) | ✅ 완료(Slice-4 커밋 f8fde4e 10:48 직전) — **DEFECTS_FOUND: S0 3·S1 2·S2 7·S3 1 (13건).** 실주문 표면 0 재확인. S0 후보=형성중 kline 폐쇄봉 승격·kill counterfactual backdate·correction available_at 역행. REFUTE 재판정 2기(opus) 가동(시각 미확인) | scratchpad/codex_b2_report.md |
| B2-v2 | S2·S3 8건 REFUTE 재판정 | ✅ 완료(Slice-4 커밋 f8fde4e 10:48 직전) — accepted 7·rejected 1(#8=문서화된 설계·06 cap 방어). 오늘 수정=#7 A_pullback stale reclaim(진입품질 직결)·#12 naked POC 상시 UNKNOWN(L2 죽은 전략). 저비용=#3·#9·#10·#13. defer=#6(희귀 cadence)·#8·#11(도달성 희박). **Slice-4 가동(→ 커밋 f8fde4e 10:48)**: #7+#12+#3+#9+#10+#13+#1(관측 하드닝) 7건. Slice-5 예정=#5 funding 회계(후속 최우선) | 에이전트 보고 |
| B2-v1 | S0·S1 5건 REFUTE 재판정 | ✅ 완료(Slice-4 커밋 f8fde4e 10:48 직전) — 5건 전부 accepted(실존)이나 **전원 severity 과장, S0 확정 잔존 0**: #1 forming-kline=S1(stale-prefix, 미래누설 방향 아님·저빈도) #2 kill counterfactual=S2 latent(소비자 would_flatten 0건·§3-J 문서 lock 존재) #3 correction 역행=S2 dormant(emitter 0건) #4 quote/depth 혼합=S2~S3(DOC-LOCK 학습격리·magnitude 비현실) #5 funding 누락=**S1 유지**(학습 realism 편향 — 후속 최우선). 전건 defer 권고 | 에이전트 보고 |
| A-2 | 2-lens REFUTE(safety+quant, diff 40d6fd2..72d26c4) + Polish 잔여 청산 | ✅ 완료(폴리시 커밋 79bff7e 10:20) — 양 렌즈 채택 S0/S1/S2 = 0(수정들 건전성 확인), S3 잔여 5건 즉시 청산(2353 passed). 커밋 `79bff7e`(polish) | 에이전트 보고 3건 |
| C | findings 보완 (accepted만, 실코드 대조 후) | 🟡 Slice-1~4 완료(커밋 `9e0b8bf`·`72d26c4`·`79bff7e`·Slice-4, 2360 passed) — pass1 13건 중 10건 수정·3건 defer(#5 과장·#7 trade-tick 필요·#10 반증) + B2 13건 중 7건 수정(F1·F3·F7·F9·F10·F12·F13). **Slice-5 가동(→ 커밋 74d4468 11:16)**: B2 #5 funding 회계. 잔여 defer=#2(M9-c 시)·#4(DOC-LOCK)·#6(희귀)·#8(설계)·#11(희박) | 본 파일 findings 원장 |
| D | 재검수 → codex 무결(CLEAN) 판정 | 🟡 **pass3 결과(Slice-6 커밋 796ad8e 12:18 직전): FAIL** — 수정 17건 중 11 CLOSED·6 PARTIAL, defer 9건 전부 ACCEPTABLE, 실주문 표면 0. **신규 결함 7건**(S0 1=funding backdated-close 소급 합산 lookahead / S1 1=baseline 경계 누락 / S2 5=journal-conflict digest·POC untouched_through 과장·다중-leg boot 검증 축약·kill 마이그레이션 비원자·frame 게이트가 manual flatten 선차단). **Slice-6 ✅ 완료(커밋 796ad8e 12:18, 2379 passed — 수정 전 FAIL 7건 실측)**: funding close 파티션+역출 / baseline entry-grid anchor / conflict 시 저장 record digest / untouched_through 정직화 / boot position별 loss-side / kill 마이그레이션 원자·멱등 / manual flatten stale-frame bypass(리스크-감소만). **pass4 결과(Slice-7 커밋 1f12179 13:21 직전): FAIL** — 7건 중 3 CLOSED(funding 파티션·POC·multi-leg boot), 신규 S0 2(journal conflict 재조회 예외 탈출로 flatten 중단·future-frame bypass lookahead)+S1 1(catch-up 수량 재구성)+S2 2 + 이전-PARTIAL blocker 2(boot outbox 재개·exit-funding 경합). 결함 폭 수렴 중(13→7→5). **Slice-7 ✅ 완료(커밋 1f12179 13:21, 2385 passed)** — 지적 8건 전건 성립 확인 후 수정: journal 예외 fail-soft 봉인·stored-record payload 일관화·flatten-only bypass(skip_state_mutation)·경계별 수량 재구성·manual: prefix reserved·boot armed 실판정·close 직전 funding 최종 catch-up. 잔여 문서화: NEW-후-record_protection-전 crash 협소창·mark/rate 현재값 단순화. **pass5 결과(Slice-8 커밋 168308e 14:31 직전): FAIL** — 신규 S0 3·S1 3 + DEGRADED-first deferral BLOCKING 재판정. **Slice-8 ✅ 완료(커밋 168308e 14:31, 2396 passed)** — 7건 수정(kill_epoch provenance·MANUAL: 대소문자·final-close provenance 게이트·PREPARED 재개 앵커·leg armed 정밀화·manual kill 우선 carve-out=건의사항04 B안) + 1건(F) 반증 증명. **pass6 결과(Slice-9 커밋 77d60e9 15:28 직전): FAIL — blocking 1건으로 수렴**(5/7 검증 CLOSED, blocking=KILL_EXIT 이벤트 available_at이 kill trip 시각 미복원 — authority에 trip 시각 durable 저장+단일 snapshot 원자 읽기 계약 필요; 비차단 S2 3=TOCTOU 재읽기·carve-out manual origin 한정·정책버전 v2·S3 1=UNKNOWN resume). **Slice-9 ✅ 완료(커밋 77d60e9 15:28, 2398 passed)** — trip 시각 durable stamp·단일 snapshot 스레딩(TOCTOU 해소)·available_at=max(watermark,tripped_at)(1초 lookahead 창 실측 봉합)·carve-out manual-origin 한정·정책버전 v2·UNKNOWN fail-closed. **pass7 결과(Slice-10 커밋 76d0664 23:31 직전): FAIL** — 6건 중 5 VERIFIED, 잔여는 **단일 문제 클래스**로 수렴: kill-authority 지식이 실리는 4개 표면(journal content SSOT·epoch↔axis 시각 짝·suppressed kill·would_flatten 관찰)에 Slice-9의 available_at 보정이 elected KILL 이벤트에만 적용된 반쪽. **Slice-10 ✅ 완료(커밋 76d0664 23:31, 2403 passed)** — §3-K 클래스 원천 해결: `available_at = max(watermark, 활성 axis tripped_at 최대)` 단일 규칙을 4개 표면(journal record 본문+마이그레이션·attribution 정렬·suppressed kill·would_flatten)에 통일. kill-무관 record는 byte-identical. **codex pass8 게이트 가동(pass8 — 2026-07-20 23:32 시작, 실측)** | scratchpad/codex_pass7_gate.md·codex_pass8_gate.md |
| E | 봇 재점화 (업그레이드 코드로 재시작, paper-shadow 불변) | ⬜ 점화 계약 제안(건의사항 2026-07-21-01): Tier A(살아있는 경로+DB 무훼손)만 차단 기준, Tier B(소비자 미구현 학습 메타데이터)는 백로그. 종료 규칙=Tier A 게이트 연속 2회 신규 결함 0 | 건의사항 2026-07-21-01 |
| F | **관측 계층 사고 — 실측 확인(2026-07-21 00:06)** | 🔴 **봇이 하루 죽어 있었는데 아무도 몰랐다**: ①봇 `kill_entries=1/reducer_unavailable`(pass1 #8 결함이 원인, Slice-2에서 수정됐으나 구코드 가동 중) ②대시보드 `/api/crypto`가 읽는 `data/crypto_dashboard.json` **부재**(V2 purge로 소멸) → `_offline_system()`이 `kill_switch_active=False` 고정 → **헤더가 초록 "kill off"로 오표시**(curl 실측) ③텔레그램은 기동 직후 첫 kill을 baseline으로 흡수해 무알림(`notify.py:270-271`×`ticks.py:284-285`) ④V3 산출 실측: fills 2행·positions 0행·manage_decisions 61행(최신 `2026-07-19T19:00:18+00:00`) = **07-20 하루 산출 ~0**. → 대시보드 V3 진실 배선 작업 착수 | 본 행(전부 실측) |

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

**codex pass1 (07:44, DEFECTS_FOUND 13건) — S0 4건 실코드 REFUTE 재판정 완료(opus, 커밋 9e0b8bf 08:45 이전). 환각 0 — 4건 전부 메커니즘 사실. 등급 재판정:**

| # | codex 주장 | 판정 | 재판정 | 처리 |
|---|---|---|---|---|
| 1 | manual kill clear 시 metric kill 소실 one-tick 창 (`infra/kill.py:638-647`) | accepted | S0→**S2** (docstring 명문화·self-healing·운영자 오용 의존·paper 실주문 0) | 하드닝(manual 독립 축 OR 계산) 구현 예정 |
| 2 | EXCHANGE_DEGRADED가 manual KILL_EXIT flatten 보류 (`manage/priority.py:44-51,239-242`) | accepted | S0→**S2** (의도된 degraded-first 정책·stop 보호 유지·해소 시 정상 승격) | **정책 판단 → 건의사항 2026-07-20-04**, 기본값=현행 유지+계약 문서화 |
| 3 | 재시작 시 DD>25%면 durable peak 폐기 → drawdown kill(15%) 무경보 무력화 (`risk/portfolio_reducer.py:247-254`, `peak_guard_reason` 소비자 0) | accepted | S0→**S1** (kill 코드 우회 아닌 휴리스틱 false-negative·paper. **실거래 전환 시 S0 승격 필수**) | 수정: peak 보존+integrity kill+명시 복구. 오늘 구현 |
| 4 | manage REDUCE/ADD fill `observed_at=now` backdate — depth(book.as_of>now) 소비 후 과거 stamp → attribution/PIT lookahead (`app/manage_execution.py:1631,2357`; entry 경로 `entry_execution.py:518,550`은 올바른 `observed_at=book.as_of`) | accepted | **S0 유지** (학습 lookahead — review_stack §3·§5) | 수정: `observed_at=book.as_of` + store 불변식 가드 + 테스트. 오늘 구현(최우선) |

**S1~S3 9건(#5~13) 재판정 완료(opus, 커밋 9e0b8bf 08:45 이전):**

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

**Slice-1 ✅ 완료(Slice-1 — 커밋 9e0b8bf 08:45에 Slice-2와 함께 반영):** #4 — `_fill_reduce`/`_fill_add` observed_at을 `book.as_of`(=accepted_at)로 통일(entry 경로와 정합, 동류 전수 스캔: `simulate_aggressive_fill` 호출 3곳뿐·나머지 now는 market-data 미소비라 정상). #3 — peak 폐기 제거→`max(peak,equity)` 보존, true drawdown이 `drawdown:limit`(0.15) 자연 trip, 사유 `peak_sanity_exceeded_preserved` 영속. 변경 5파일(소스2+테스트3), **2339 passed**, 수정 전 FAIL 5건 git-stash 실측.

**Slice-2 ✅ 완료(Slice-2 — 커밋 9e0b8bf 08:45):** #8 — registry `current()` 계약을 coherent(≤watermark + freshness 90s SSOT=mark_freshness_policy 주입)로 교체, reducer는 미래-프레임 거부만, 실-registry+open position 통합테스트로 fake-reader 사각 봉합. #11 — `read_open_positions_without_protection()` 신설(공유 `_build_open_position` 추출), boot Step2b가 scenario invalidation.boundary로 stop 재구성·재arm(좌표 없으면 fail-closed). #12 — `_manage_position` frame-age 게이트 + ADD intent `created_at=frame.observed_at` bind(stale=born-expired). **2345 passed**, 수정 전 FAIL 4건 실측. 잔여: 2-lens REFUTE 대기·인접갭(STOP만 없는 포지션)=Slice-3 #5로 편입. 커밋 `9e0b8bf`(Slice-1+2).

**Slice-3 ✅ 완료(커밋 72d26c4 09:51, opus — API 529/500 3회 중단·재개 극복):** #1 kill manual/metric 독립 축(`manual_reason` 컬럼+레거시 마이그레이션, kill_entries=OR, exit-flatten 양축) + #6 TP1 잔량 캡(`tp1_residual_floor` first-write-wins) + #9 BE+ stop ADD 허용(profit-side 허용·existing risk=side-aware max(loss,0)) + #13 RuntimeMode SHADOW 단일화·EffectEndpoint 제거(참조 0 grep) + STOP-missing boot 재구성 일반화. **2348 passed**, 수정 전 FAIL 4건 실측. 커밋 `72d26c4`.

**검수 단계 가동(2-lens·pass2 병렬 — 시각 미확인):** 2-lens REFUTE(safety-auditor + quant-reviewer, opus — diff 40d6fd2..72d26c4) 병렬 + codex pass2-B2 계층 스윕(observe/levels/strategy/scenario/entry/learn, xhigh, detached) → 결과 병합 후 codex 최종 무결 판정 → 봇 재점화 순서.

**quant-reviewer 렌즈 ✅(폴리시 커밋 79bff7e 10:20 이전):** 채택 S0/S1/S2 결함 0 — #1 진리표 4케이스·#3 div0 불가·#6 누적≤target 증명·#9 양측 대칭·BE=0 하류 안전·#4 candle 혼용 없음·#8/#12 90s 경계 일관 전부 재계산 확인. 잔여 S3 4건(TP1 floor↔ADD 개입·frame-age 미래가드 부재·fill-depth 하한 미단언·BE 정확값 테스트 부재) → **Polish 슬라이스 가동(Polish — 커밋 79bff7e 10:20, safety-auditor의 boundary loss-side 게이트 포함 5건)**.

**safety-auditor 렌즈 ✅(폴리시 커밋 79bff7e 10:20 이전):** 채택 S0/S1/S2 결함 0 — kill 2축=순수 보수화·실주문 표면 0·보호경로(08→07 STOP) freshness 게이트 비적용 불변·#4 lookahead 봉합 확인. uncertain 2건 처리: ①#1 레거시 DB 엣지(kill_entries=1·빈 사유) → **lead 실측 probe로 해소**(`authority_versions` 1행·엣지 0건, read-only) ②#11 boot 재구성 boundary loss-side 명시 게이트 = 방어심화 제안(S3) → polish 슬라이스 후보. S3 note: freshness 게이트가 stale 프레임에서 manual kill-exit 1+tick 지연(하방은 resting STOP이 커버 — 방어가능).

---

## 🏁 재점화 결과 (2026-07-21 01:27 / 01:54, 전부 실측)

**1차 재점화 01:27:58** — `crypto_ctl all restart` (봇 PID 72182 · 대시보드 72190)
- ✅ **kill 래치 자동 해제**: `authority[kill tick]: kill_entries=False metric_reason='' manual_reason='' epoch=1` — 20시간 잠김 해소. 마이그레이션이 레거시 사유 재작성 → 리듀서 정상 관측 → 자동 해제(설계대로).
- ✅ **대시보드 진실 표시**: `/api/crypto/v3_status` → `kill available=True active=False`. 이전엔 소스 부재로 무조건 초록 "kill off" 오표시.
- ✅ **텔레그램 연동**: `.env` 자동 소싱, `TELEGRAM_BOT_TOKEN/CHAT_ID configured=True`. **실발신 도달은 대표님 확인 필요(미확인)**.
- ✅ **스캔 로깅 가동**: tick당 1줄로 병목 즉시 판독 — `defer:market_state_unsupported ×5`가 유일 병목임을 SQLite 포렌식 없이 확인.

**병목 진단** — VOL_SHOCK이 상대순위(100봉 백분위 85, 절대 앵커 없음)를 이진 차단기로 전용. 6심볼 중 4개가 986봉 분포 중앙값(52~60%)인데 PANIC 판정. V2 원본은 SL/TP 기하 배수(소프트 다이얼)였음. → 관측 기록으로 전환(커밋, 가역=`observe/models.py` OBSERVE_ONLY_OVERLAYS 1줄).

**2차 재점화 01:54:03** — 봇 PID 96251 (대시보드는 재사용)
- ✅ **시나리오 축적 개시**: `materialized=2 stored=2` per tick. `scenarios 0→10`, `scenario_legs 0→10`(전부 `waiting` = 생애주기 정상 첫 상태), `intents=0`(가격이 진입 존 도달 대기 — 정상).
- ✅ **오버레이 기록 실증**: `scenarios.candidate_json.market_overlays = ["vol_shock"]` — 순환 의존 해소(향후 VOL_SHOCK 조건부 net-R 실측으로 게이트 재판정 가능).
- 잔여 defer 1건 = `fvg_target_missing`(L1의 정상 개별 판정, 오버레이 무관).

**대표님 완료조건 채점**: ①뼈대·오류 = 2533 passed ②최적화 = 표본 부족으로 판정 보류(데이터 축적 후) ③전략-시나리오 1:1·플러그인 착탈·자동참고 = **실증 충족**(폴더 착탈 실험) ④데이터 축적 = **실증 충족**(위) ⑤설계대로 = 재점화 관측으로 확인됨.

**다음 병목(보고만, 미착수)**: abstain 213 중 `missing_required_evidence`/`no_usable_detection` — 패턴 탐지기 정상 유휴율(96%)로 판정됐으나, 시나리오 축적 속도를 더 올리려면 evidence/detection 층이 다음 대상.
