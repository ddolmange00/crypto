# 세션 결과 — 빵꾸 수정 캠페인 + 데스크탑 관제 앱 v1 (2026-08-01)

> **대표님 지시:** `/goal 빵꾸 먼저 고치고 앱 만들어`
> **계약 스코프:** 감사 확정 결함 13건(계약서의 ①~⑬) + zero-dep 데스크탑 관제 앱. 대형 설계 캠페인(M7 LLM 런타임·L6~L10·G5·PSD 등)은 결함이 아니라 PLAN.md Phase 2/Stage 4 큐 소유 — 본 세션 범위 밖(재확인 기록).

## 1부 — 빵꾸 수정 (계약 13건 전부 + 검수 파생 7건)

### C. 학습 무결성 (learning-loop 최중검수 영역)
| # | 수정 | 증거 |
|---|---|---|
| ① | acceptance 필드 타입 3분법(bool/int/수치 분리 — int/bool 무조건 스킵 제거) | `learn/acceptance.py` + `test_bool_smuggled_into_numeric_metric_is_rejected` |
| ② | `expected_shortfall_r >= 0` 생성 시점 강제(-999 ACCEPT 봉합) | + `test_negative_expected_shortfall_is_rejected_at_construction` |
| ③ | insufficient 단락이 REJECT 선행(미달 표본 위 종국 판정 금지, 실패 지표는 context reason 동반) | + `test_insufficient_sample_short_circuits_rejection_to_inconclusive` |
| ④ | `SqliteTrialLedger` — holdout 단일접근 durable(WAL·BEGIN IMMEDIATE·append-only) | `learn/trials.py` + `test_sqlite_trial_ledger_holdout_access_survives_restart`(재시작 후 spent 유지) |
| ⑤ | migration_manifest 실물 동기화 — 10전략 MIGRATED·14엔진 REWRITTEN(파일럿 3종·GEXReversal 사유 유지) | `strategy/migration_manifest.py` |
| ⑥ | point_in_time·trials 계약 `learn/__init__` export | (배선은 L3 소관으로 정직 이관) |

### A. 안전·운영
| # | 수정 | 증거 |
|---|---|---|
| ⑦ | **loops 예외 삼킴 → escalation 체인 완결**: critical 5연속 실패 → 실패 tick마다 log + `LoopEscalation` raise → supervisor 재시작 예산 → GIVEN_UP → kill trip. **+2렌즈 교차확정 산술 결함 봉합**: 구 window 60s는 escalation 주기(최장 scan 180s)를 담지 못해 GIVEN_UP 도달 불가 → **900s**로 정합 + 다이얼 관계 불변식 테스트 | `app/loops.py`·`worker_group.py`·`types.py AppHealth.loops`·`runtime.py` + `test_loops_architecture.py` 2종·`test_supervisor.py::test_restart_window_reaches_given_up_for_persistent_loop_failure` |
| ⑦′ | (safety S1 파생) watch tick `leg_errors` 폐기 → exit 레인 미러링으로 경고 표면화(침묵 leg 실패 클래스) | `app/ticks.py` |
| ⑧ | 데드맨 T — **감사 판정 반증**: 이미 구현+테스트 잠금(`ticks.py` debt 3-tick 디바운스→durable kill trip, `test_kill_recovery_flap.py:94`). 코드 무변경, 문서 정정만 | 07 plan 정정 |

### B/E. 신호·latent
| # | 수정 | 증거 |
|---|---|---|
| ⑨ | **EMA warm-up 결함 — 클래스 8/8 전수 봉합**: organ `primitives.ema()` = 3×period 고정창 절단(공급깊이 무관 결정론, 잔여 seed (1-α)^(2p)≈1.83%) + 미달 raise + `ema_lookback()` SSOT. 소비 무기 **8종 전수 이관**(A_pullback·A5·A6·BM2·BM3·RF1·RF4 = coder 4팀 병렬 / **BM1 = quant 검수가 발굴한 8번째 인스턴스** — EMA50이 60봉 창에서 67% SMA인 채 ACTIVE, lead 직접 이관). manifest CandleRequirement 전수 상향(전부 `ema_lookback()` 파생 — 리터럴 0), fetch limit 변화 = H4 55→155뿐. assert 삭제·약화 0 | 8무기 detectors/manifest + fixture, `test_strategy_primitives_ema_is_window_depth_independent` |
| ⑩ | 무가드 `touch_reclaim_evaluator` 삭제(via-negativa — production 소비자 0, watcher 테스트는 테스트-소유 스텁) | `entry/trigger.py` |
| ⑪ | watcher defer 협소화: KeyError(레지스트리 갭) loud 전파·ValueError(데이터 부족)만 defer + 구계약 테스트를 신계약으로 | `entry/watcher.py` + `test_unknown_invalidation_observation_rule_raises_loudly` |
| ⑫ | 08 Goal §3 상황표 22→**27행** 동기화(신규 5종 action/priority = `_POLICY` 실측값) | `08_manage/Goal.md` |
| ⑬ | 01 계약 arch test 잠금: levels/strategy/weapons × transport(observe.sources·market_data·urllib·socket 등) import 금지 + **상수를 transport-free `observe/source_fields.py`로 분리**(A6/RF3/RF4/RF6 manifest 4건 재배선 — 감사가 지목한 클래스 원천 봉합) | `test_architecture.py::test_levels_strategy_weapons_never_import_observe_transport` |

### 검수 파생 추가 봉합 (2렌즈 REFUTE 산출)
- trials ROLLBACK 마스킹(quant S2-4)·_initialize 커넥션 누수(S3-3) 봉합.
- primitives docstring에 EMA 2창 규약(observe층 전창 vs seam 고정창) latent lock(S3-2).
- desk: 클릭재킹(X-Frame-Options DENY + CSP frame-ancestors, safety S2)·포트 소유증명 서명+`--ensure` 검증(S2)·Origin localhost 허용(S3)·JS 오류 표면화(S3)·OSError 표면화(U1).

## 2부 — 데스크탑 관제 앱 v1 (의존성 설치 0)

- **구조 판정**: 대시보드는 mutating endpoint 0이 테스트로 잠긴 read-only 계약(대시보드=봇 사고의 거울) → 제어면을 별도 **관제 데스크** `scripts/ops/crypto_desk.py`(stdlib only, 127.0.0.1:9103)가 소유. 봇 = 독립 데몬 유지(앱/창 종료 ≠ 봇 종료), 제어는 전부 기존 SSOT 위임(`./ctl`·`auto_trade.app kill-manual/clear` — 5-OPS 준수, 자동 기동 0).
- **표면**: 관제 셸(상태 pill 봇/대시보드/KILL + 기동·정지·재시작·KILL 버튼 + 대시보드 iframe) · `/api/status`(v3_admin 프록시 — 미확인은 null, False 위장 금지) · macOS 알림(v3_admin 폴러 → osascript: kill 래치 변화·포지션 증감 — 봇 코드 무접촉).
- **보안**: 127.0.0.1 고정 · POST = 커스텀 헤더+Origin 이중(CSRF) · ctl/kill allowlist(shell-free list-args) · anti-framing · 포트 소유증명. **계약 테스트 6종** = `tests/test_crypto_desk.py`.
- **앱 번들**: `desktop/CryptoTrader.app`(Info.plist + zsh 런처 — 데스크 `--ensure` 후 Chrome `--app` 크롬리스 창, 폴백 기본 브라우저). 실행 = Finder에서 CryptoTrader.app 더블클릭.

## 검증 (lead 직접 실행)

- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade` → **5,172 passed** (세션 시작 5,159 → 회귀 테스트 +13)
- `pytest tests/test_crypto_desk.py` → 6 passed · `compileall` OK · `safety_invariant_check.py` **PASS**
- desk 스모크 실측: GET /(셸)·/api/status(정직 null)·헤더 없는 POST 403·allowlist 밖 400.
- 검수: **quant-reviewer + safety-auditor 2렌즈 REFUTE — S0 = 0/0.** accepted S1 2건(escalation 산술·watch 침묵)·S2 다수 = 위처럼 세션 내 봉합. `self-reviewed, no cross-model` — grok/deep-review/indie-review 채널 미실행(정직 표기, S0 0이라 차단 없음; 후속 가산 권고).

## 남은 큐 (정직 이월 — 전부 소유처 명시)

1. **`wilder_atr` 깊이-종속 skew 클래스**(2팀+quant 교차 발견 — EMA와 같은 뿌리): organ 고정창 계약 + 콜사이트 전수 = EMA 이관과 동형의 별도 슬라이스. 03 plan에 등록.
2. **watcher ValueError 이원 의미**(quant S2-3): L2류 config-불변식 ValueError가 데이터-부족 defer로 강등(latent — 현 미발화). typed 데이터-부족 예외 분리 슬라이스.
3. **acceptance dormant 의미론 2건**(S2-5 영구 INCONCLUSIVE로 종국 REJECT 회피 가능·S2-6 ES 부호 규약): 소비자 배선 슬라이스에서 `terminal_reject` 축과 함께 재판정(현재 소비자 0 — 실경로 없음).
4. magic constants(0.55/0.45/0.78) = 조사+shrinkage 슬라이스(0-A — 임의값 교체 금지) · A6 WPN-1 다이얼 % 재측정(replay) · EMA F=3→5 상향은 **기각**(이득 ≈0.006 ATR vs fixture 재작업 비용 — quant 자체 산술 근거).
5. 계약 밖 소유 재확인: M7 LLM 런타임·L6~L10·G5 target ladder·PSD 상관·backup manifest·backpressure·event-window journal provenance = PLAN.md P2/Stage 4 큐.

## 실사고 후속 — 검은 화면 (대표님 첫 실행, 같은 날 봉합)

- **증상**: CryptoTrader.app 첫 실행 화면이 전부 검게 나옴.
- **근본원인 2겹(실측)**: ①LaunchServices가 스크립트 번들을 **Rosetta(x86_64)로 번역 실행** → 앱에서 뜬 파이썬 자식 전부 x86_64 → arm64 `pydantic_core` 로드 실패로 대시보드 즉사(머신 arm64·패키지 arm64·터미널 파이썬 arm64 실측 대조로 확정) ②대시보드 다운 상태를 빈 iframe(검은 화면)으로 방치한 데스크 UX 결함(§3-O⑤ 위반 — lead 자책).
- **수정**: Info.plist `LSArchitecturePriority=[arm64]`+`LSRequiresNativeExecution` + 런처가 번역 상태 감지 시 `arch -arm64` 자기 재실행 · 런처가 대시보드 자동 기동(`./ctl dash start` — 읽기전용 뷰어) · 대시보드 다운 시 명시 안내 패널+시작 버튼(검은 화면 금지).
- **검증**: Rosetta 데스크 종료→네이티브 재기동, `./ctl dash start` 성공(HTTP 200), `/api/status` = `dashboard_up: true, bot_alive: true`, 계약 테스트 6/6 green.
- **부수 발견(앱의 첫 실전 기여)**: 상태면이 **`drawdown:limit` kill 래치가 2026-07-30 01:26 UTC부터 활성**(신규 진입 이틀째 차단)임을 즉시 노출 — durable 원장 직독으로 확인(kill_epoch 177). 해제·처분 = 대표님 판단 사안으로 보고.

## 운영 노트

- **가동 중 봇 무접촉**(계약 준수) — 본 수정 전부는 **다음 재시작부터** 반영. 재시작은 대표님 승인 사안: `./ctl bot restart`.
- 신호층 거동 변화(재시작 후): 8무기 H1/M15/H4 EMA가 warmed 값으로 판정(방향 게이트 편향 제거 — 특히 BM1), H4 fetch 55→155봉.

[원인] 감사 확정 결함 13건 + 검수 파생 7건(escalation 산술·BM1 8번째 인스턴스 등은 2렌즈가 발굴).
[수정 내용] 상기 1·2부 전체. [영향 범위] learn·app·entry·strategy·weapons 8종·observe(상수 분리)·scripts/ops·desktop/ 신규 — execute/risk 게이트 로직 무변경.
[검증 결과] 5,172+6 passed·compileall OK·safety PASS·2렌즈 S0=0(출력 인용 상기).
[남은 위험 요소] 위 "남은 큐" 5항 + 봇 재시작 전까지 구코드 가동(결함 상태 지속 — 특히 escalation 무력·BM1 SMA 게이트는 재시작해야 봉합 발효).
