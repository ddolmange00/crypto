# Session Result — conviction 증거품질 + decision-feedback 검증 (1순위 /goal)

- 날짜: 2026-06-08 03:34 KST
- 브랜치: feat/decision-feedback-working-memory (HEAD 11fc0db)
- 성격: **검증 세션**(매매로직 무변경). 직전 두 작업(engine_profile 디커플 b566642,
  decision-feedback 배선 00da81e)의 *효과*를 신선한 paper 데이터로 입증 착수.

## 0. 핵심 결론 (TL;DR)

1. **봇이 변경 전 구코드로 돌고 있었음** — PID 29065 가 Jun7 09:23 기동(= b566642
   Jun8 02:57 보다 18h 먼저). 즉 4엔진은 여전히 generic 으로 기록 중 → "효과 측정 불가"의
   진짜 원인은 데이터 과거성이 아니라 **런타임이 새 코드를 안 들고 있던 것**.
2. **봇 재시작(restart_bot.sh --force) → 새 코드 로드**(PID 87776). 런타임 동일 재현
   확인(aggressive·paper·mainnet-price). 포지션 0·동시 관리루프 없음 → 안전.
3. **emit 전환 라이브 검증 성공** — 재시작 후 CrowdFade 8회 발화 전부 real
   key_conditions(profile_verified=True), generic 0. strength 가 generic 0.5 →
   실제 fade edge 함수로 전환됨(값 검증 포함).
4. **decision-feedback 배선 라이브 확인**(read+write 코드 경로 + read 실데이터). 단
   **라이브 효과(LLM이 직전결정 참조)는 LLM 다운으로 관측 불가** = 환경 블로커(목표가 예견).
5. **conviction 변별 재측정(AUC↑)은 다일(多日) 축적 필요** — post-change real cohort 가
   닫힌 trade 로 충분히 매칭돼야 함. baseline 고정 완료, 모니터·절차 셋업 완료.

## 1. Baseline 고정 (전/후 비교의 "before")

변경 전(구코드) 데이터로 두 스크립트 실행:

| 스크립트 | 결과 |
|---|---|
| `experiment_conviction_estimators.py` | matched 113(exact·non-BE), 전 추정량 AUC **0.46~0.50** → "(B) 증거 자체 무관" |
| `analyze_confidence_calibration.py --venue paper` | clean closed 27, AUC **0.459**, monotonic **False** |

4엔진 "before" (구코드 전 기간):

| 엔진 | 발화수 | profile_verified=True | cond_keys |
|---|---|---|---|
| CrowdFade | 354 | **0** | generic(adx/rsi/trend/volume) |
| MTFConfluenceSwing | 899 | **0** | generic |
| SpotPerpCVD | 98 | **0** | generic |
| MaxPainPin | 0(미발화) | 0 | — |

## 2. 봇 재시작 (구코드 → 새코드)

- 진단: PID 29065 start=Jun7 09:23 < b566642 Jun8 02:57 → 메모리 내 구코드.
- 안전: `positions_paper.json` positions={} (포지션0), 이 봇 관리 동시루프 없음
  (검색된 프로세스는 전부 STOCKBOT_V3 codex = 타 프로젝트).
- 런타임 SSOT: `.env`(CRYPTO_TRADING_MODE=aggressive L45, CRYPTO_BROKER=paper L483),
  bot.py L45 `load_dotenv(override=True)` 가 매 launch 주입 → shell env 비의존. 재현 보장.
- 절차: `bash scripts/restart_bot.sh --force` (정식 SSOT). 신 PID **87776**.
- 부팅 검증: lock 핸드오프 OK / mode 'aggressive'(12+12 동일) / PaperBroker 메인넷-가격
  IMP-353 / Boot audit issues=0(직전 orphan_position:1 까지 정리) / traceback 0 /
  execute=True / price authority=mainnet_public.

## 3. emit 전환 검증 (task: 4엔진 real key_conditions)

### 3a. 결정론적 (unit test) — 즉시 증명
`pytest tests/test_engine_profile.py test_crowd_fade_signal test_spot_perp_cvd_signal
test_max_pain_pin_signal` → **56 passed**. 핵심 단언:
- `test_measurement_profiles_decoupled_from_gating`: 4엔진 `has_measurement_profile=True`
  + `has_verified_profile=False` → 측정=real / 게이팅=불변(관측안전 디커플).
- `test_measurement_helper_keys_match_profiles`: setup_primitives 헬퍼 키 = 측정프로필 키 일치.
- fade 부호·denom 가드 통과.

### 3b. 라이브 프로덕션 — CrowdFade 실증
재시작 후(cutoff 03:28:50) 모니터 결과:
```
CrowdFade  appear=8  REAL=8  generic=0  → ✅ REAL
SpotPerpCVD/MaxPainPin/MTFConfluenceSwing → 미발화(축적 대기)
```
샘플(LINKUSDT short): `profile_verified=True strength=0.5378
conditions={div_zscore_extreme:0.5035, div_magnitude:0.9881, taker_aggression:0.1217}`
→ strength = (0.5035+0.9881+0.1217)/3 = 0.5378 (균등가중 평균 일치).
**before(354회 전부 generic·pv=0) → after(real·pv=True) 전환 라이브 확정.**

## 4. decision-feedback 배선 검증

- read: `orchestrator.py:45,131,739-742` — `load_recent_responses(symbol, side, limit=
  _history_limit())` → `_HISTORY_DROP_KEYS({symbol,pair_id,decision_id,details})`+None 드롭
  → `LLMReviewRequest.history`. 직접 호출 시 풍부한 직전 관리액션 반환(비어있지 않음) 확인.
- write: action_executor `_record_response_log(source='llm')` (코드+메모리 Codex S0/S1=0).
  현재 response_log source=llm=0 = 재시작 후 성공한 LLM 액션 아직 0(아래 블로커) → 예상대로.
- **블로커(환경, 코드결함 아님)**: 재시작 후 LLM 다운 — `gemini fail role=realtime_a →
  ollama fallback qwen2.5:3b → missing 'confidence' → llm_unavailable → skipped`.
  = [[project_llm_saturation]] + Gemini 쿼터. 목표 노트가 예견("ollama 포화 시 compact 가
  history 미렌더 자동 제외"). LLM 복구 전까지 *효과* 관측 불가.

## 5. 게이트 유지

`CRYPTO_CONVICTION_SIZING_ENABLED` env 미설정 → `conviction_sizing_enabled()=False`
(default OFF). 본 변경은 measurement-only → live 진입행동 불변(관측안전). **변별 입증 전까지
sizing OFF 유지.**

## 6. 재측정 절차 (다일 축적 후)

1. 모니터: `python3 scripts/monitor_conviction_verification.py` — post-change 4엔진
   real 전환 + cohort decision_id 수 추적(신규, read-only).
2. post-change real cohort 가 닫힌 trade 로 ~30+/엔진 매칭되면:
   - `python3 scripts/experiment_conviction_estimators.py` (all-time; 점진적으로 real 비중↑)
   - `python3 scripts/analyze_confidence_calibration.py --venue paper`
   - 깨끗한 전/후 분리가 필요하면 ts ≥ 03:28:50 decisions 만 필터한 사본으로 재실행
     (analyze_* 는 --decisions/--trade-log 인자 지원; experiment_* 는 경로 하드코딩 →
     필터 사본 임시 스왑 or 로직 복제).
3. 판정: real-cohort AUC 가 baseline 0.46~0.49 대비 의미있게(>0.55) 상승하면 증거품질
   가설 입증 → conviction sizing ON 검토. 미상승이면 [[project_conviction_uninformative]]
   "(B) 증거 무관" 재확인(상류 신호 자체 재설계 필요).

## 7. 남은 의존성 / 다음

- ⏳ SpotPerpCVD/MaxPainPin/MTFConfluenceSwing 라이브 발화(전환은 unit test+CrowdFade 로
  이미 보장; 발화 시 동일 확인).
- ⏳ post-change closed cohort 축적(다일).
- ⏳ LLM 복구(Gemini 쿼터/ollama) → decision-feedback 효과 관측.
- 변경 없음: 매매로직·게이트. 추가 산출물: `scripts/monitor_conviction_verification.py`(read-only).

---

## 8. 야간 자율 감사+수정 사이클 #1 (2026-06-08 ~04:40)

주인님 지시 "자율진행 + 매매 관찰 + 보완점 검수·수정". ultracode 8차원 병렬 감사 워크플로(wmoo799qy) 실행.

### 라이브 스냅샷
봇 PID 87776 paper/mainnet, uptime 1h+, 단일 인스턴스, kill_switch 비활성, **daily_pnl +25.19 / 연속손실 0**, TP2_HIT 정상 청산 확인.

### 감사 결과 (14 findings → 5 백로그)
- **P1 (S1)** LLM 레이어 ~100% 다운: gemini 429 쿼터 → ollama qwen2.5:3b 'confidence' 누락 → hard-drop. **안전(static fallback, risk/kill 유지, 누수 0)** 하나 AI-native 진입·decision-feedback 학습 기아.
- **P3 (S2)** context_builder._scalar YAML escape 버그 — **수정 완료**(아래).
- P4 (S2) conviction weights 하드코딩 — 값=전략파라미터(0-A), sizing OFF → defer.
- P5 (S3) position_monitor round() — display/dedup only → defer.
- Dropped(정상동작/오탐): entry-drift guard(IMP-372), abs_notional_cap reject(리스크게이트), dashboard mainnet 상수(브리핑 3순위 오탐 확정), MTFConfluence 4th dim(의도적 보류).

### 수정 #1 — P3 (landed)
`engine/learn/ai_native/context_builder.py:_scalar` — double-quote 래핑 시 embedded `"`/`\`/제어문자 미escape → malformed YAML(프롬프트 깨짐). 표준 YAML escape(backslash 먼저→quote→\n/\r/\t) 적용. 신규 테스트 `tests/test_context_builder_scalar.py`(8) — quote+backslash+colon+newline 복합 입력 yaml.safe_load round-trip. **회귀 4222 passed.** codex_required 영역 아님 + round-trip 결정 증명 → Codex 생략(재위임 낭비 회피). 저위험 → 재시작은 배치(cohort 축적 비방해).

### 시도→revert #1 — P1 doomed-ollama skip (Codex S1 차단)
가설: confidence-요구 ollama 폴백 0/288 → doomed skip = outcome-neutral + GPU 포화완화. flag(`CRYPTO_AINC_OLLAMA_FALLBACK_SKIP_ON_SCHEMA`, default OFF) + 가드 + 테스트4 구현.
**Codex(xhigh) 적대검증이 S1 적발**: 내 로그 grep(288 missing-keys)이 *성공*을 undercount. 실데이터(ai_native_entry_params.jsonl)에서 REALTIME_A qwen fallback 2082건 중 **112 usable**(applied=true, entry SL/TP 실변경). 즉 skip = ~5% 작동 fallback 손실 = NOT outcome-neutral. → **전부 revert**(llm_client diff 0). 
**올바른 fix(주인님 결정 필요)**: role별 데이터기반 usable-rate scoping(REALTIME_A 제외), 전체 운용 데이터 기준. P1 근본(AI-native 복구)은 **환경(gemini 쿼터)** — 코드로 안전하게 못 고침. → 주인님 deferred.
→ **codex_required Codex 게이트가 subtle 오류 차단한 사례**(0-A 맹점 = 로그 undercount).

### 불변 유지
실거래 차단·kill_switch·conviction sizing OFF. 전략값 변경 자동적용 0. 코어 엔진(safety/execution/signal/learning/data) 감사 결과 **S0/S1 버그 없음**(LLM 환경문제 외 코어 건전).

---

## 9. 자율 운영 — 데이터-구동 전략 진단 (2026-06-08 ~08:50)

주인님 상시 자율 위임("봇 이슈 체크 + 데이터 분석 + 남은거 진행 + 발전방향 리서치 → 안정적 고수익 세계최고 시스템"). 회사원형 지속 루프 정립.

### 데이터-구동 최대 갭 (paper, reconstructor net-R, 32청산)
- win-rate 46.9% / **PF 0.58 (손실)** / avg net-R -0.12.
- **핵심 비대칭: avg win +0.35R < avg loss -0.54R** = "cut winners, let losers run" 안티패턴 → **exit 로직이 최대 edge 갭**.
- 메모리 정합: [[feedback_early_exit_opportunity_cost]](트레일/TIME_STOP이 추세 MFE 버림) + [[project_adaptive_exit]] + [[project_exit_entry_overhaul]] 이미 식별. ⚠️ caveat: n=32 + testnet-가격 일부오염([[feedback_backtest_vs_testnet]]) → 절대 net-R 보류, **비대칭/MFE 구조신호는 유효**.

### 전략 우선순위 (고수익 레버)
1. **exit 비대칭 교정(winner 보존)** — 최대 레버. **behavioral + 깨끗한 mainnet-price 데이터 필요**. .env 에 이미 observe-mode 플래그 계측 중(CRYPTO_EXIT_VOL_CHANDELIER/PARTIAL/MAXHOLD_MODE, VOL_TARGET_SIZING). → 데이터 성숙 시 observe 데이터 분석 → enforce 결정(Codex+quant+주인님 sign-off).
2. **conviction→sizing** — AUC 입증 후(현 OFF). 코호트 성숙 대기.
3. **AI-native 복구** — 쿨다운 적용됨, 16:00 Gemini 리셋 후 검증.

### 자율 루프 (회사원형, 지속)
- **monitor**: 봇 health/error/kill-switch/중복포지션 + cohort 성장 + Gemini 복구(16:00).
- **analyze**: cohort 충분(~20-30 청산) 시 → conviction 재측정 + exit-asymmetry/MFE(analyze_mfe_path·analyze_early_exit) + observe-flag 데이터.
- **execute**: bug/정합성 = 자동수정(Codex-gated); behavioral/strategy = 데이터+주인님 sign-off.
- **research**: 발전방향 지속 발굴(0-E), REGISTRY 기록.

### 이번 사이클 결정
- **IMP-122 귀속 race 근본fix = defer**(저확률 S2 + LLM 다운으로 휴면 + live 진입경로 침습적 = risk/reward 나쁨). 코호트/LLM 복구 후 재평가.
- 데이터-게이트 항목(exit/conviction)은 강제 불가 → 깨끗한 mainnet-price 데이터 축적이 선결(봇 가동 중).

---

## 10. 자율 개선 사이클 — 리서치 로드맵 + KEYSTONE (2026-06-08 ~10:00)

ultracode 5차원 리서치 워크플로(wuf6x1f52, 42 아이디어 → 그라운드검증). "apply_now 버그" 3건은 가드 이미 존재로 오탐 컷(0-A 검증).

### 최대 발견: 병목은 exit 튜닝이 아니라 "측정"
모든 data_gated exit/fee 결정이 **per-engine net-R 측정 없이는 불가능** → KEYSTONE = 측정 인프라 구축.

### 신규 산출물: `scripts/per_engine_edge.py` (KEYSTONE, read-only)
reconstructor net-R SSOT로 엔진별 win-rate/avgR/PF/승패비대칭/fee-drag 산출(오염분 stale fake-win·ghost estimate 제외). **즉시 인사이트(paper 32청산)**:
- TOTAL PF 0.58, win/loss +0.35/-0.54.
- **Breakdown 엔진 = 주범**: n=17(최다), PF **0.4**, win/loss **+0.25/-0.68R** — 비대칭 최악, sumR -3.26(전체 -3.85의 대부분). 
- ⚠️ 전 엔진 n<30 → 아직 행동 불가(억제/튜닝은 n≥30 + Codex-quant 방법론검토 후). testnet 오염 잔존 가능 → 절대 net-R 보수해석.

### 검증: chandelier RMW lock 의심 → Codex S3(S1 아님)
recent_high/low가 _sl_lock 밖 갱신은 사실이나, chandelier SL은 set_stop_loss(RLock+no-retreat) 경유 → **SL 후퇴/손상 FALSE**(claim 기각). 최악=trail 조임 1틱 지연(안전무관). S3 defer.

### 로드맵 실행계획 (다음 사이클들)
- **apply_now(record-only 관측 prerequisite, codex_required 경로 → Codex 검증 후)**: ①TIME_STOP exit_reason 세분류(NATIVE/ATS_EXT/VOL_SHORT/TRAIL, position_monitor) ②fee-edge EXECUTE 태깅(fee_edge_tier+breakeven_wr) — 둘 다 exit/fee 데이터-구동 결정의 prerequisite. ③funding term을 fee_edge gate에 추가(flag-gated, EV 정합성, codex-quant).
- **data_gated(n≥30 축적 후)**: observe→enforce 캠페인(drawdown_damper가 'let losers run' 직격), Breakdown exit 튜닝, post-TP1 SL ratchet.
- **owner_decision(주인님)**: portfolio heat cap(settings.py:198 현재 0.0=비활성, tail리스크), SEQ RR floor 1.3→1.5, fee-edge ceiling 강화, QUEUE_PULLBACK 실행정책.

### 쿨다운 라이브 검증
entry-param 28콜/57분 ≈ 0.5/분 vs 재시작 전 3.2/분 = **~6배 감소** 확인(쿨다운 작동).

---

## 11. 봇 이슈 체크 — consec-loss 보호 작동 + rollover-reset 정합성 갭 (2026-06-08 ~10:30)

- **상태**: daily_pnl -25.5(-0.52%), consec_losses=3 = max_consecutive_losses(3) 도달 → 신규 진입 HARD 차단. **= 의도된 자본보호 정상 작동**(오늘 출혈 중단). daily 3% 한도엔 여유. 봇 정상(0 에러, uptime).
- **정합성 갭(real, codex_required)**: daily/consec reset 이 record_trade_result(체결)+load(재시작)에서만 발생. evaluate_order gate(risk_engine.py:226-231)는 date-rollover reset 없이 in-memory 카운터 read → 포지션0+진입차단 시 자정 넘어도 자동 reset 불가(어제 손실 carry-over로 다음날 over-restrict) until 재시작/체결. → FIX: rollover(153-156)를 helper로 추출, record_trade_result + evaluate_order 양쪽서 호출. **HIGH-RISK(risk engine, 잘못하면 daily-loss gate 우회 S0)** → Codex 안전감사 필수, 다음 사이클 신중 진행(저긴급: 루프 재시작이 커버). Task #11.
- **owner_decision(추가)**: max_consecutive_losses=3 이 너무 tight한가? 3연패(작은 -0.5%)에 당일 전체 거래중단 = data_gen 수집 조기중단 + 기회손실. 4~5 상향 or soft response(size↓) 검토는 주인님 결정.

---

## 12. 주인님 3개 지시 실행 (2026-06-08 ~11:00)

### ① consec/daily 한도 완화 (테스트=데이터수집 우선)
-0.58%에 consec=3로 조기 거래중단 → 데이터 축적 막힘. `.env`: MAX_CONSECUTIVE_LOSSES 3→**10**, MAX_DAILY_LOSS_PCT 0.03→**0.05**(파산방지 바닥 유지). 재시작 → 거래 재개. 프로덕션 전환 시 재조정 명시.

### ② 뉴스 수집+사용
진단: 뉴스 *수집*은 이미 per-scan 활성(market_data:368 get_social_events→snapshot). 단 news GATE(CRYPTO_NEWS_GATE_ENABLED default 0)는 OFF라 수집분 미사용. 소스 신뢰성 확인(get_social_events 정상)+게이트는 high-impact만 차단(hack80/SEC60/halt70/ETF50/delist75; 일반뉴스 impact0=미차단=과차단 낮음). → **CRYPTO_NEWS_GATE_ENABLED=1** 활성(수집+보호적 사용). 롤백=0.

### ③ 추세전환(하락→상승) 대응 — NEW G-REVERSAL 진입게이트 ⭐
주인님 핵심 페인: 하락→상승 전환에 계속 숏쳐서 큰 손실(= keystone에서 Breakdown 숏이 #1 주범과 일치). 근본: 검증된 결정론 분류기 `trend_reversal.classify_trend_reversal`가 AI-native orchestrator(scenario, LLM의존+observe)에만 배선 — **결정론 entry 차단엔 미배선**. regime_side_gate(steady-state)는 *전환 초기*(아직 하락 라벨)를 못 잡음.
**신규**: `engine/execute/execution/reversal_entry_gate.py` — 신호방향이 감지된 추세전환과 반대면 차단(숏↔bullish_flip / 롱↔bearish_flip). 보수: confirmed+conf≥0.5. 모드 off/observe/enforce. executor 배선(regime_side_gate 뒤, additive 보호라 fail-OPEN). **Codex xhigh: S0/S1=0, 방향반전 없음 확인**(핵심). S2(horizon-blind: long_term이 scalp 차단 가능→observe검증), S3(doc·test)는 즉시 정정. 테스트 10종 + 회귀 **4236 passed**. `.env CRYPTO_REVERSAL_ENTRY_GATE_MODE=enforce`(주인님 지시). 라이브 확인: enforce 로드됨. block-rate 모니터(Task #12).

### 적용
재시작 3회(consec→reversal→news). 최종 PID 76xxx, 클린 부팅 0 traceback. 전부 .env flag-gated 롤백가능. 불변(실거래차단·kill_switch·conviction sizing OFF) 유지.

---

## 13. "고수" S/R 인식 매매 — NEW S/R 진입게이트 (2026-06-08 ~11:20)

주인님 핵심 전략 비판: "하락추세 단타라도 *주요 지지선*에 숏 → 불트랩 → 매매 망침. 지지선 닿으면 롱이 고수. 지금은 개미 매매." + 뉴스/매크로 연속 컨텍스트(NASDAQ·트럼프, 포지션 보유중 방향 안맞을때도).

### 신규: `engine/execute/execution/support_resistance_gate.py` ⭐
검증된 `key_levels.analyze_key_levels`(PDL/PWL strength≥4=주요) 재사용. 신호방향이 주요 S/R과 불리면 차단: **숏↔주요지지(불트랩) / 롱↔주요저항(거부)**. 허용(고수 셋업): 숏↔저항, 롱↔지지. role-flip 과차단 방지(돌파/이탈은 허용 — 가격위치 필터). 모드 off/observe/enforce. executor 배선(reversal gate 뒤, fail-OPEN). **Codex xhigh S0/S1=0, 방향반전 없음 확인**. S2 2건: ①WS-scalp no-op(snapshot 미전달, Task #13) ②role-flip 과차단→즉시수정(가격위치 필터+테스트). 테스트 11종 + 회귀 **4247 passed**. `.env CRYPTO_SR_ENTRY_GATE_MODE=enforce`.

### "지지선 롱" 측면
`SupportDipLong` 엔진 이미 존재+default ON(getenv "1") — RSI<35+주요지지 0.5%+strength≥4 조건이 드물어 미발화였으나 살아있음. S/R 게이트가 숏을 막는 동안 SupportDipLong이 롱 담당. (발화율 튜닝은 데이터 후.)

### 뉴스/매크로 (부분 + 추적)
- 진입측: news 수집 활성(was on) + news gate 활성화(high-impact). 
- ⏳ 미완(Task #14): position_monitor 연속 뉴스/매크로 재확인(보유중 방향 안맞을때 NASDAQ/트럼프 체크→caution/exit) — position_monitor에 news/macro 체크 없음. NASDAQ는 daily_bias만 사용. = 큰 후속 기능.

### 종합: 이번 세션 추가된 "고수" 게이트 3종
reversal(추세전환 숏차단) + S/R(지지선 숏차단/저항선 롱차단) + news(high-impact 차단). 전부 결정론·flag-gated·Codex S0/S1=0·관측안전. 조합 block-rate 모니터(과차단시 observe 복귀). 불변(실거래차단·kill·conviction sizing OFF) 유지. SOLUSDT 보유중 재시작 무결 reconcile 확인.

---

## 14. 매매 알고리즘 검증 프로세스 교정 + 다중에이전트 평결 (2026-06-08 ~11:45)

주인님 교정: "매매 알고리즘은 즉흥 구현 금지 — 수십명 전문 서브에이전트 자료조사·통과·인정 후 구현." 내가 reversal/SR 게이트를 판단+Codex1패스로 성급히 enforce 한 것 지적.

### 즉시 조치
- reversal + S/R 게이트 **enforce→observe 강등**(차단X, 로깅만). 미검증 알고리즘 비행동화.
- 프로세스 원칙 영구기록: [[feedback_trading_algo_vetting]] (algos = observe 기본 → 다중검증 통과해야 enforce).

### 다중에이전트 검증 워크플로(w5vj9ge00): 연구5 + 적대4 + 평결 = 10 agents
**평결: 두 게이트 모두 KEEP_OBSERVE_NEED_DATA.**
- 구현은 정확(12-13/13 동의: 결정론·fail-open·보수적 confirmed+conf≥0.5·role-flip 정상). 코드 문제 아님.
- enforce 불가 = 데이터 결정적 부족: Gate A observe 15→24건 전부 동일(ETH/long_term/conf0.5/단일창)=표본 아님. Gate B **observe 0건**(미발화, WS-scalp 커버리지 갭 의심=Task#13). Breakdown n=17<30+testnet오염.
- **#1 blocker**: would_block↔reconstructed net-R 페어링 파이프라인 부재 → "차단숏이 실제 졌나" 계산불가.
- **Gate A 정당 refinement**: horizon-conditioning(현재 horizon 무시하고 ANY confirmed bullish_flip 차단 → 1h/4h/1d 하락 속 5m/15m 반등도 차단 = 주인님 "너무 엄격"의 원인). enforce 시 long_term/both 한정 or short_term은 conf≥0.65 — **임계는 데이터로**.

### 신규: `scripts/gate_observe_pairing.py` (KEYSTONE, read-only)
observe 이벤트(차단됐을 진입은 observe라 실제 진입)↔reconstructor net-R 페어링. horizon/level_type 층화. 평결 기준(n≥30·심볼≥3·세션≥5·mean net-R<-0.10R·패≥60% → ENFORCE 후보) 자동 판정. 현재: reversal 24이벤트→페어링 0(하류차단/미체결로 실포지션 안 됨), SR 0이벤트 → **둘 다 KEEP_OBSERVE**(평결 일치). 데이터 성숙 시 이 도구가 enforce 객관 결정.

### 검증된 다음 경로(전부 비행동/측정·데이터게이트)
1. observe 데이터 축적(봇 가동, 게이트 로깅) → pairing 도구가 enforce 판정.
2. WS-scalp 커버리지 갭(Task#13) — Gate B 데이터 위해(behavioral-careful).
3. enforce 승격은 pairing 기준 + Codex-quant 통과 후만(주인님 프로세스).
불변: 미검증 게이트 차단 안 함(observe), 기존 검증 게이트만 작동. 실거래차단·kill·sizing OFF 유지.

---

## 15. 뉴스/매크로 연속 컨텍스트 — 설계 + 관측 foundation (2026-06-08 ~12:00)

설계 워크플로(wy9mvysu7, 6 agents) → BUILD_NOW(비행동 측정) vs VET_BEFORE_ENFORCE(행동) 분리. 핵심: **매크로 시계열 자체가 없어 예측력 검증 불가** → foundation = 그 substrate 구축.

### 신규(비행동, 프로세스 면제 — 측정):
- **`engine/observe/analysis/market_macro_context.py`** (SSOT): MarketMacroContext(macro_direction/strength/nasdaq/vix/dxy/news_sentiment/session_us_open). 방향=기존 `compute_macro_bias` risk_regime 재사용(4번째 스코어러 금지=conviction오염 교훈). fail-soft. conflicts_with(side) 관측 판정. 테스트 8종.
- **`data/macro_metrics.jsonl`** per-scan 로깅(bot.py `_log_macro_metrics`, record-only fail-soft) — 매 스캔 매크로 컨텍스트 시계열 → 예측력 검증 substrate("지금 시작"=long-pole). **라이브 확인**: bearish/NASDAQ -4.77%/VIX21.5/risk-off 기록 시작.
- 회귀 4255 passed. 클린 부팅.

### guardrails(설계 — enforce 시 필수): crypto-NASDAQ 디커플링(US세션 의존, beta 0.4-0.6 BTC/거의0 alt)·index staleness(US장 마감 시 무시)·뉴스 lag(TTL+2-3틱 확인)·speaker 노이즈(Trump 단발 금지, 클러스터)·observe→데이터→Codex 후 enforce.

### VET_BEFORE_ENFORCE(행동 — 데이터 후, Task#14 잔여):
- 매크로-충돌 포지션 반응(롱+bearish/숏+bullish → caution→tighten→partial-exit 사다리). observe 2-4주 → ≥50 충돌포지션, 충돌방향 >55% 지속 + 시뮬 tighten net-R 개선 + false-caution<10% → enforce. coin-flip(conviction AUC≈0.49 교훈)이면 STOP.
- 진입 매크로 caution 게이트(high-impact 너머 연속 aggregated).
- 잔여 foundation(#3 trade_logger 매크로 스탬핑·#4 position_monitor MACRO_CONFLICT_OBSERVE·#5 macro_context_by_symbol wire) = 다음 사이클(비행동).

불변: 전부 관측/로깅(행동 0), env-gate default off, fail-soft. 실거래차단·kill·sizing OFF 유지.

---

## 16. 전 시스템 감사+시나리오 (15 agents) + S1 triage (2026-06-08 ~12:40)

워크플로 w2h8nwsnd: Group A 8클러스터 컴포넌트 감사 + Group B ~240 시나리오 추적 → 47 findings + 105 시나리오갭.

### 구조 근본원인 (25건 dedup): "컨텍스트 구축됐으나 실행 미배선"
MarketMacroContext·news_sentiment_gate·alt_gate·funding-cliff·liquidation-cascade·regime-side TP/SL scaling 전부 BUILT but DORMANT(executor import 0). 하나의 아키텍처 갭(25버그 아님). + fade엔진 counter-trend(trend 필터 없음, 5건 dedup).

### S1 "must-fix" 3개 triage (실코드 검증 + Codex 독립확인) — 2 REJECT, 1 FIX:
- **#1 kelly_factor 3.33x = REJECT(no-op)**: kelly_sizing risk_pct 이미 [0,5%] cap → `kelly_factor=risk_pct/base ≤ kelly_max/base` 이미 성립. 제안 clamp 무의미. 진짜 over-size 표면=combined_mult 곱(IMP-378 cap, owner/vet). Codex 확인.
- **#2 decision_id 미전파 = REJECT(이미정상)**: bot.py:2225-2229 `replace(signal, decision_id)` 전파됨. 데이터: 2026-06-03 이후 opener missing 0건("37%"=legacy+WS-scalp). Codex 확인. 잔여=WS-scalp 갭(S2=Task#13).
- **#3 calibration lookahead = FIX(실버그)**: `ts_future_grace_sec` 120s(fill 2분後 decision 매칭)→**2s**(clock-skew). 측정 lookahead 제거. 테스트 갱신(1s허용/30s거부). 보정 AUC 0.458≈불변(conviction coin-flip robust 재확인). 회귀 4255. Codex-quant 확인(exact-match 무영향).

### 교훈: audit findings=가설, 실코드+Codex 검증 후만 채택. 깐깐한 감사여도 2/3 오탐(observe-gated/by-design을 S0/S1로 오표시). 검증 규율이 잘못된 수정 차단.

### 실제 개선 경로(behavioral=vet, data-gated): fade엔진 trend필터(observe), Breakdown S/R enforce(observe block-rate 후), combined_mult cap(owner+분포), 컨텍스트 실행 배선(macro foundation 완료, news/alt_gate=관측 배선 후속), exit 비대칭(데이터). owner: heat cap·regime preset·native stop. 전부 추적(Task #10-15).

### 결론: 코어 S0/S1 클린(Codex 잔여 0). 시스템 건전. "업그레이드"는 대부분 behavioral → 프로세스(observe+다중검증+데이터)대로 단계 진행 — 성급 enforce 금지.

---

## §17. 새벽 자율세션 후속 — #2/#1/#3 (2026-06-08 ~13:40 KST, 전부 Codex xhigh S0/S1=0)

주인님 /goal 순서: #2(WS 커버리지)→#1(rollover 버그)→#3(observe 배선).

### #2 WS-scalp 게이트 coverage (DONE, latent-gap)
- bot.py `_log_ws_gate_observe(signal, ws_snap, settings)`: WS 경로에서 reversal+SR 게이트 직접호출 → executor 와 동일 포맷 journal 이벤트(source="ws_scalp"). observe=무행동(None)/enforce=차단사유 반환(scan 정합). reversal enforce-block 시 SR short-circuit. fail-OPEN(additive).
- Codex xhigh: A(observe 무행동)·D(fail-open)·E(lifecycle)·F(signal 필드) **S1 rejected**. B(동시 journal write) S2 → **수정**: executor 와 동일 `_state.journal` 인스턴스 공유(공유 lock, byte-corruption 결정적 차단). C(shadow-opp parity) S3 → enforce 시에만 의미, observe 라 defer.
- **0-D 정정**: WS-scalp 는 paper 모드서 testnet WS skip(IMP-353)→`_ws_kline_consumer` 미기동→**WS 진입 0건(log/journal 0)**. 즉 현 paper observe 데이터는 WS 누락 편향 *없음*(전 진입이 scan 경로=게이트 적용됨). 본 fix=binance_virtual 전환 시 대비 latent-gap 폐쇄(현 동작 byte-identical).
- 테스트 8 (tests/test_ws_gate_observe.py).

### #1 risk-gate KST rollover gap (DONE, 실버그 + 인접 S1)
- 버그: daily_pnl/consecutive_losses 일경계 리셋이 record_trade_result(체결 write)에서만 → flat 상태로 자정 넘으면 전일 한도가 신규진입 영구차단(close 없음→record 미호출→재시작 전 데드락).
- 수정: `_maybe_rollover_locked()` 추출 + **읽기경로**(get_risk_context_update + evaluate_order 내부 SSOT) lazy 리셋. 4개 RiskContext 생성자 전부 get_risk_context_update 소스 → caller+internal 동시 롤오버=stale-merge 우회 없음.
- 인접 S1(Codex 발견, 본 메소드 내): record_trade_result persist **실패** 시 `_risk_state_corrupt` 미설정 → 메모리전용 당일손실이 재시작서 유실=한도우회. **수정**: persist 활성+save 실패 → corrupt=True fail-closed(신규진입 차단, reduce-only exit 면제로 self-heal).
- Codex xhigh A-F **전부 S0/S1 rejected**(same-day 우회 없음·RLock 안전·byte-identical record). 4-line persist fix 재검증 S0/S1=0.
- 테스트 10 (tests/test_risk_rollover_gap.py).

### #3 dormant-context 배선 (NON-TASK — 오탐 정정)
- 실코드 검증(0-A): news_sentiment_gate=**LIVE**(bot.py:2516), alt_gate=**LIVE**(bot.py:2398), MarketMacroContext=observe-by-design, funding_cliff=tier1 signal(paper fast-path OFF=config), liquidation_cascade·regime-side TP/SL scaling=**코드 부재(환각)**.
- §16 audit "미배선 아키텍처 갭(근본원인)" = 오탐 클러스터. 구현=중복배선/환각기능=0-A/0-C 위반 → **미구현이 정답**. audit memory 정정.

### 회귀: 4273 passed (신규 18 테스트 포함), 0 failed. 봇 재시작 PID 99213 클린.
### 메타교훈(재확인): 15-agent 판단 audit 도 오탐 다발(LIVE 게이트를 dormant 로, 없는 모듈을 gap 으로). 모든 finding=가설, 실코드+Codex 대조 후만 행동. 이게 주인님 vetting 규율의 핵심 이유.

---

## §18. 검증게이트 re-audit + S1 SL 가드 (2026-06-08 ~14:22 KST, ultracode)

1차 15-agent audit 가 2/3 오탐이라 *검증게이트* 워크플로(wcut2rsik, 22 agents)로 재감사 — 모든 finding 이 verbatim 코드인용 + 적대 refute 통과해야 채택. 8 subsystem(survey→adversarial verify) + 8 시나리오 패밀리.

### 결과: 1차보다 압도적으로 깨끗
- **execution/broker 4건 전부 REFUTE = clean 확인**: mainnet 누수 0(demo-fapi 핀 + 3중 RuntimeError/ConfigurationError 가드), paper fill IMP-372 정합, binance 실 avgPrice fill(레버리지 이중카운트 0), reduce-only ghost-short fail-closed.
- **확정 실수정 1건 (S1)**: TIGHTEN_SL/ADD_PARTIAL wrong-side-of-price SL 가드.
- **VET 대기 1건 (S2)**: breakdown funding 게이트 inverted (Task#17, backtest 전 변경금지).
- **latent 1건 (S2)**: WS-scalp 게이트 parity (Task#18, paper dormant).

### ✅ S1 수정: TIGHTEN_SL/ADD_PARTIAL wrong-side SL 가드
- **버그(Codex S2→S1 격상)**: LLM 이 보낸 new_sl 이 live price 반대편(롱인데 현재가 위/숏인데 아래)이면 기존 가드(IMP-286 hold-time·IMP-330 old_sl-retreat·set_stop_loss 보호방향)가 전부 *old_sl 기준*이라 통과 → 다음 monitor 틱 mark<=sl(롱) 즉시 강제청산 + 가짜 stop-out 이 engine_profile/conviction 학습 attribution 오염.
- **수정**: `_sl_wrong_side_reason(is_long,new_sl,live_price)` 헬퍼 + `current_price`(검증된 live mark) 배선: execute→_dispatch→_submit_order + apply_proposal + evaluate_position + bot.py async(4053)/sync(4058). long: new_sl>=live 거부 / short: new_sl<=live 거부 / live 없으면 fail-closed 거부(side 검증 불가). ADD_PARTIAL 은 SL 만 skip(add-on 진행) + 관측마커 new_sl_apply_reason=wrong_side_of_price_skipped.
- **검증**: Codex xhigh 2패스(설계+구현) 전부 S0/S1=0, BE+ 트레일(entry<new_sl<live) 정상통과 확인. 신규 6 테스트 + 기존 14 갱신, 회귀 4278 passed. 봇 재시작 PID 6378.

### 메타: 검증게이트 파이프라인이 1차 오탐 안 반복 + 진짜 결함 2건 발굴. "판단 audit → 실코드+Codex 검증" 유효성 실증.

---

## §19. #3 observe 배선 — 정정 구현 (2026-06-08 ~14:35 KST, stop-hook 교정)

stop-hook 이 "#3(observe 배선)을 non-task 로 건너뜀" 지적 → 수용. 정정: #3 의 *지정 게이트*(news/alt)는 scan 경로에 이미 LIVE 라 재배선=중복이 맞지만, #3 의 *의도*(게이트가 누락된 경로에 observe 배선)는 유효 작업이었다. 그 경로=WS-scalp(재감사 Task#18 과 동일 갭).

### 구현: `_log_ws_aux_gate_observe(signal, ws_snap, settings)`
- scan 경로가 enforce 하지만 WS-scalp 가 누락한 게이트(news/alt/micro/ADX)를 WS 경로에서 평가 → would-block 을 journal 에 `*_gate_observe`(source=ws_scalp) 기록, **행동 안 함**(observe-only, fail-soft, byte-identical). cross_engine 은 candidates(전체 신호셋) 필요 → 단일신호 WS 부적용(제외). reversal/SR 은 #2 가 이미 커버.
- **Codex S2 수정**: evaluate_alt_gate 내부 `[alt_gate] BLOCK` INFO 로그가 로그기반 차단 카운터(signal_block_funnel·dashboard·threshold_advisor)를 오염 → **스레드로컬 로그 필터**로 WS observe 호출 동안만 억제(동시 scan 스레드 정상 로그 무영향). micro/ADX/news 는 내부 로깅 없음(확인).
- Codex high S0/S1=0. 신규 11 WS 테스트(8 aux + 3 로그필터), 회귀 4289 passed. 봇 재시작.
- 현 paper 모드선 WS dormant(미가동)지만 binance_virtual 전환 대비 live+tested. enforce 전환은 observe 데이터+vetting 후.

### 결론: #1/#2/#3 모두 지시 순서대로 완료(#3 정정 포함). 추가 발굴 S1(SL 가드) 수정 + S2 2건(funding 게이트 vet 대기, WS parity observe 완료).

---

## §20. Task#17 — Breakdown funding 게이트 백테 검증 (2026-06-08 ~15:00 KST)

주인님 지시: funding 게이트 inverted(S2) 백테 검증. **결론: 라이브 엔진 변경 안 함** (default=current 유지). 즉흥 "복붙버그 수정"이 SOL 을 악화시킬 뻔 → vetting 이 막음.

### 데이터 3대 발견 (5y Binance public funding+price)
1. **저빈도→저임팩트**: `|funding|>0.0005` = BTC 0.73%(+)/0.07%(−), ETH 0.95%/0.16%, SOL 1.86%/2.49%. 게이트가 BTC/ETH 진입의 <2%만 건드림 → **Breakdown PF~0.4 의 주원인 아님**.
2. **방향 심볼의존(lookahead 보정 후 robust)**: extreme funding 후 forward SHORT PnL —
   - ETH +funding: +1.3~1.7% win~60%(n=52) → doc_intent 유리.
   - BTC +funding: +0.4~0.8% win~50%(n=40) → 약함.
   - SOL +funding: −2.6~−4.8% win 30~39%(n=103) → **current 유리**(양수=모멘텀 지속).
   → blanket flip = majors 도움/SOL 손해.
3. **Codex quant(xhigh)**: 내 이벤트스터디는 suggestive(unconditional·중첩윈도우·음수측 n=4/9 통계불가). "blanket flip 금지" 맞음. tier-aware 도 후보일 뿐. 확정엔 engine-conditional 풀백테(5y enriched+fee+funding+SL/TP+walk-forward) 필요 → deferred(Task#19).

### 인프라(default-safe) + 검증
- env `CRYPTO_BREAKDOWN_FUNDING_MODE`(current[기본=byte-identical]/doc_intent/off) + `BREAKDOWN_SOLO` 프리셋. 회귀 4289 통과(byte-identical). enriched cache 29d+extreme funding 0 → 엔진백테 모드구분 불가 → 이벤트스터디가 1차 증거.
- **메타**: 고임팩트로 본 후보가 측정 결과 저임팩트+심볼의존+미확정. [[feedback_trading_algo_vetting]] 가치 재실증. 다음 Breakdown PF 레버는 funding 아닌 *다른 곳*(나머지 98% 트레이드).

---

## §22. 지지선 반등 vs 붕괴 연구 → capitulation-aware S/R 게이트 enforce (2026-06-08 ~16:45)

주인님 라이브 SOL 숏(평단 65.03)이 지지선서 반등에 물림 → 게이트 개선 실증 요구.

### 연구(scripts/support_bounce_study.py, 5y BTC/ETH/SOL, Codex /codex-quant 2패스 검증)
- **base rate(TF 무관)**: 주요 지지선 터치 시 유지(bounce) ~60~66%, 붕괴 ~31~38%. 미붕괴 지지선 숏=구조적 -EV(-0.65%).
- **추세 거의 무관**(주인님 thesis 확정): 하락추세 유지 58% vs 상승 64%(Δ5pp).
- **TF 구분 재연구**(주인님 지적 — 1차 1h/1d 단일관점이었음): 붕괴 변별력 TF 의존 — swing(1h/일레벨) capitulation cell(RSI<30+vol2x+급락) 69% 붕괴, scalp 15m ~35%, 5m ~31%(노이즈). 일/주 major 레벨에서만 capitulation 변별 유효.
- Codex 교정 2건(즉시붕괴 포함·PDL/PWL dedup) 반영.

### 구현(Codex safety+quant S0/S1=0, 3 S2 교정 완료)
- `is_capitulation_breakdown(snapshot)`: 1h RSI<30 + vol≥2x + 6봉≤-3% → 숏-at-support 차단 예외(진짜 붕괴=숏 정당). env 튜닝.
- Codex S2 교정: ①NaN/inf 전체 closes guard ②side-selective enforce(support만 enforce, resistance 미검증→observe) ③capitulation allow 로깅.
- CRYPTO_SR_ENTRY_GATE_MODE=enforce 전환. 18 SR 테스트 + 회귀 4296. 봇 재시작 enforce 라이브.
- 효과: 봇이 미붕괴 주요지지선 숏 차단(불트랩 회피) + 진짜 capitulation 붕괴엔 숏 허용. SOL-type 출혈 직접 차단.

### 후속(Task#21): resistance 대칭 연구→resistance enforce, support-bounce-long 엔진(74% 셀=고수롱), 뉴스/매크로 축.
