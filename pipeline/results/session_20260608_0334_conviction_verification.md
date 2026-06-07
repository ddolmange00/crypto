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
`engine/ai_native/context_builder.py:_scalar` — double-quote 래핑 시 embedded `"`/`\`/제어문자 미escape → malformed YAML(프롬프트 깨짐). 표준 YAML escape(backslash 먼저→quote→\n/\r/\t) 적용. 신규 테스트 `tests/test_context_builder_scalar.py`(8) — quote+backslash+colon+newline 복합 입력 yaml.safe_load round-trip. **회귀 4222 passed.** codex_required 영역 아님 + round-trip 결정 증명 → Codex 생략(재위임 낭비 회피). 저위험 → 재시작은 배치(cohort 축적 비방해).

### 시도→revert #1 — P1 doomed-ollama skip (Codex S1 차단)
가설: confidence-요구 ollama 폴백 0/288 → doomed skip = outcome-neutral + GPU 포화완화. flag(`CRYPTO_AINC_OLLAMA_FALLBACK_SKIP_ON_SCHEMA`, default OFF) + 가드 + 테스트4 구현.
**Codex(xhigh) 적대검증이 S1 적발**: 내 로그 grep(288 missing-keys)이 *성공*을 undercount. 실데이터(ai_native_entry_params.jsonl)에서 REALTIME_A qwen fallback 2082건 중 **112 usable**(applied=true, entry SL/TP 실변경). 즉 skip = ~5% 작동 fallback 손실 = NOT outcome-neutral. → **전부 revert**(llm_client diff 0). 
**올바른 fix(주인님 결정 필요)**: role별 데이터기반 usable-rate scoping(REALTIME_A 제외), 전체 운용 데이터 기준. P1 근본(AI-native 복구)은 **환경(gemini 쿼터)** — 코드로 안전하게 못 고침. → 주인님 deferred.
→ **codex_required Codex 게이트가 subtle 오류 차단한 사례**(0-A 맹점 = 로그 undercount).

### 불변 유지
실거래 차단·kill_switch·conviction sizing OFF. 전략값 변경 자동적용 0. 코어 엔진(safety/execution/signal/learning/data) 감사 결과 **S0/S1 버그 없음**(LLM 환경문제 외 코어 건전).
