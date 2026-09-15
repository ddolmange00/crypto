# 환경변수 플래그 — 상세 이력 (ENV_FLAGS_HISTORY.md)

> 2026-06-19 CLAUDE.md §4 에서 무손실 분리. 각 플래그의 도입근거·IMP/AB ID·세션날짜·롤백노트·
> Codex finding 상세를 보관. **현재 기본값 요약은 CLAUDE.md §4**, 코드 SSOT는 각 모듈 `os.getenv`.
> 원문은 CLAUDE.md 2026-06-19 이전 커밋과 byte-identical(아래).
> **[V2 역사 — 소비자 purge됨(`5dbc104`, 2026-07-20)]** 아래 env 이력의 소비자 코드(V2 `trade/`·`bot.py` 등)는
> 전면 삭제됐다. V3 runtime이 실제 읽는 env = `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`뿐(`infra/notify.py`);
> 튜닝은 `infra/config.py` typed 다이얼. 본 문서는 근거·이력 보존용이며 현행 env 목록이 아니다.

---

## 4. 환경변수

```bash
# [V2 역사] 필수 (bot.py 실행 시) — bot.py는 5dbc104로 purge
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# [V2 역사] Binance 데모 (binance_virtual 모드) — 소비자 purge됨
BINANCE_TESTNET_API_KEY=...
BINANCE_TESTNET_SECRET_KEY=...

# 선택 (없으면 graceful degradation)
FRED_API_KEY=...          # FOMC/CPI 경제 지표
NEWS_API_KEY=...          # 뉴스 헤드라인
CRYPTOPANIC_API_KEY=...   # 크립토패닉
NITTER_BASE_URL=...       # 커스텀 Nitter

# 킬스위치 freq-kill 튜닝 (선택)
CRYPTO_FREQ_KILL_WINDOW_MIN=10   # 기본 10분
CRYPTO_FREQ_KILL_COUNT=5         # 기본 5회

# Phase B (2026-05-23) — SEQ 4-mode 진입 품질
CRYPTO_SEQ_ENABLED=1                  # ON/OFF
CRYPTO_SEQ_LIVE_RR_MIN=1.3             # 보수 진입 임계 (1.5→1.3 IMP-369 geometry-mismatch, 코드 SSOT=seq_thresholds.py — 문서드리프트 교정 2026-07-02)
CRYPTO_SEQ_RR_ENTER_NOW=2.0            # ENTER_NOW 임계
CRYPTO_SEQ_RR_ABS_MIN=1.0              # 절대 SKIP 임계
CRYPTO_SEQ_DRIFT_THRESHOLD=0.001       # drift 임계
CRYPTO_SEQ_AGE_FRESH_MIN=2.0           # Fresh<2분
CRYPTO_SEQ_AGE_WARM_MIN=5.0            # Warm<5분
CRYPTO_SEQ_AGE_STALE_MIN=15.0          # Stale<15분
CRYPTO_SEQ_RVOL_MOM_HIGH=2.0
CRYPTO_SEQ_RVOL_MOM_MID=1.0
CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE=0.8 # ENTER_LIMIT_CONSERVATIVE 사이즈
CRYPTO_SEQ_SIZE_STALE=0.7

# Phase B (2026-05-23) — Half Kelly 동적 사이징
CRYPTO_KELLY_ENABLED=1
CRYPTO_KELLY_FRACTION=0.5              # Half Kelly (Thorp 1962)
CRYPTO_KELLY_MAX_PCT=0.05              # Hard cap 5%
CRYPTO_KELLY_MIN_SAMPLE=20

# 2026-05-23 — Multi-TF signal engines (1m/3m/5m/15m) + confluence
CRYPTO_MULTI_TF_ENABLED=1
CRYPTO_MTF_MIN_CONFLUENCE=2                    # 2+ TF 동시 발화 시 confluence 반환
CRYPTO_SCALP_1M_ENABLED=1
CRYPTO_SCALP_1M_VOL_MULT=1.5                   # prev-5 평균 대비 volume 배수
CRYPTO_SCALP_1M_RR_TARGET=1.5
CRYPTO_SCALP_3M_ENABLED=1
CRYPTO_SCALP_3M_RSI_LOW=35.0                   # 롱 진입 RSI 상한
CRYPTO_SCALP_3M_RSI_HIGH=65.0                  # 숏 진입 RSI 하한
CRYPTO_SCALP_3M_RR_TARGET=1.5
CRYPTO_DAY_5M_ENABLED=1
CRYPTO_DAY_5M_ST_PERIOD=10                     # Supertrend ATR period
CRYPTO_DAY_5M_ST_MULT=3.0                      # Supertrend multiplier
CRYPTO_DAY_5M_VOL_MULT=1.2                     # prev-10 평균 대비 volume 배수
CRYPTO_DAY_5M_RR_TARGET=1.5
CRYPTO_DAY_15M_ENABLED=1
CRYPTO_DAY_15M_PULLBACK_TOL=0.010              # ±1.0% EMA(20)-15m 풀백 허용범위
CRYPTO_DAY_15M_RR_TARGET=2.0

# Phase B (2026-05-23) — Duplicate position guard
CRYPTO_DUPLICATE_GUARD_ENABLED=1

# Phase D (2026-05-23) — Multi-symbol universe 확장
CRYPTO_UNIVERSE_TIER=                 # default(10) / extended(15) / custom — 미설정 시 settings.symbols 그대로
CRYPTO_CUSTOM_SYMBOLS=                # tier='custom' 시 BTCUSDT,ETHUSDT,...
CRYPTO_MIN_24H_VOLUME_USDT=100000000  # universe_builder 거래량 필터 (USDT)
CRYPTO_AVOID_EXTREME_FUNDING=1        # |funding|>threshold 종목 제외
CRYPTO_EXTREME_FUNDING_THRESHOLD=0.003 # 0.3% / 8h
CRYPTO_MAX_CONCURRENT_POSITIONS=5     # 동시 진입 cap (max_open_positions 와 별개)
CRYPTO_MAX_SINGLE_SYMBOL_PCT=0.30     # 단일 symbol 최대 비중 (equity 대비, leverage 무관)
CRYPTO_CORRELATION_BLOCK_THRESHOLD=0.80 # 고상관 동시 방향 진입 차단 ρ
CRYPTO_CORRELATION_GUARD_ENABLED=1

# IMP-355 (2026-06-05) — 대시보드 PnL 곡선 testnet→paper 연속화 (시각화 전용)
CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED=1  # status.daily 누적선+성장률(TWR)을 전 venue 연속 표시.
                                             # 헤드라인 성과 숫자(win_rate/total_usdt/per-engine net-R/학습)는 paper-clean 유지.
                                             # =0 이면 paper-only 곡선(기존 동작).

# IMP-361/362 (2026-06-05) — macro regime SSOT + resolve 롤백 플래그
CRYPTO_MACRO_REGIME_RESOLVE_ENABLED=1        # engine.macro_regime_provider(SSOT)가 risk_regime을 산출해
                                             # threshold cell(scanner) + preset(signal) 양쪽에 동일 공급(IMP-075 복원).
                                             # =0 이면 regime "neutral" 고정(롤백 = IMP-361 OFF 동작과 동일).
# IMP-362: regime 은 이제 단일 provider(RLock+TTL 300s 캐시)에서만 산출 — scanner/signal 이중 산출 제거.
# CRYPTO_REGIME_CACHE_TTL_SEC(기본 300) 가 provider 재조회 주기. scan 시작마다 force_refresh 로 사이클 freeze.

# IMP-378 (2026-06-07) — combined_mult 무클램프 곱 ceiling/floor (position_sizing)
CRYPTO_COMBINED_MULT_CAP=                     # combined_mult(ev·seq·kelly·damper·grade·lves·
                                             # confluence·vol_target 곱) 상한. 미설정=무제한(기본 OFF).
                                             # 여러 배수 동시 발화 시 곱이 2.5x 초과 가능 → 예: 2.5 로 천장.
                                             # 하류 notional cap 은 실현 qty 만 묶고 곱 자체는 안 묶음.
CRYPTO_COMBINED_MULT_FLOOR=                   # combined_mult 하한(양수 under-floor 만 들어올림). 미설정=OFF.
                                             # 0(kelly no-entry skip)·음수(버그)는 절대 부활 안 시킴.
                                             # 둘 다 미설정 시 byte-identical no-op(기존 사이징 불변).
                                             # 모순 설정(floor>cap) 시 ceiling 이 항상 우선(runaway 방지).
                                             # clamp 발동 시 journal 'combined_mult_clamp' 이벤트 기록.

# QA (2026-06-07, Codex xhigh 안전감사 S1) — ghost-drop(외부/native disaster_stop·수동) 청산 회계
CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED=1            # 거래소 native STOP·외부·수동 청산으로 ghost-drop
                                             # (reconcile_runtime 의 del _positions)된 포지션의 회계
                                             # 반영 토글. ON(default=정합성/버그수정): 실현손익을
                                             # userTrades(SSOT)로 산출해 risk_engine.record_trade_result
                                             # (일손실/연속손실 킬스위치) + trade_logger(학습귀속)에
                                             # 기록 — 그동안 native/외부 청산 손실이 누락 카운팅돼
                                             # 리스크게이트가 우회되던 S1 갭 보강. =0 이면 회계 미반영
                                             # (기존 동작=ghost-drop 알림만) 으로 byte-identical 롤백.
                                             # 실현손익 SSOT=userTrades(잔량만 최근순 매칭 → TP1 등
                                             # 과거 부분익절과 비중첩=이중카운트 0). userTrades 미가용/
                                             # 모호 시에만 추정 폴백(risk 는 worst-of mark/SL/entry
                                             # 보수적 ≤0 — stale mark 가짜이익 게이트 우회 차단).
                                             # 알림(_notify_external_close)은 본 작업서 미변경.
CRYPTO_GHOST_DROP_USERTRADES_GRACE_MS=10000        # 위 회계의 userTrades lookahead end-bound grace(ms).
                                             # 탐지시각+grace 이후 체결은 매칭 제외(탐지 후 무관 체결이
                                             # 손익/streak 오염 차단) — grace 는 거래소↔로컬 clock skew
                                             # 흡수용.

# 2026-06-08 — 결정-피드백 작업기억(LLMReviewRequest.history) 배선
CRYPTO_AINC_HISTORY_LIMIT=3                   # AI Native 관리 LLM 의 history 슬롯에 주입할 직전
                                             # 대응(response_log) 건수. _build_review_request 가
                                             # load_recent_responses(symbol, side)로 최근순 N건을
                                             # 'RECENT DECISION HISTORY' 프롬프트 슬롯에 주입(직전
                                             # 결정 참조 = reward-guided working memory). None·
                                             # plumbing키(symbol/pair_id/decision_id/details) 드롭.
                                             # =0 이면 history=[] (기존 동작 byte-identical 롤백).
                                             # compact 프롬프트(IMP-370)는 history 미렌더 = 자동 제외.
                                             # history 소스=response_log(정적 관리액션 BE-R/TP/트레일
                                             # source=static + LLM 액션 source=llm; 아래 S2-3 플래그).
CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED=1        # S2-3 루프봉합 — 실행된 비-HOLD LLM 관리액션을
                                             # response_log 에도 source='llm' 으로 기록(action_executor
                                             # execute() 실행경로) → 다음 틱 history 에 'LLM 자신의 직전
                                             # 결정'(reasoning 포함) 노출. record-only·fail-soft(기록 실패가
                                             # 주문/실행 흐름 무영향). consumer-safe: p4_counterfactual 은
                                             # response_log 를 source=='static' 으로 필터 + LLM 은
                                             # ai_native_actions.jsonl 별도 read → double-count 0.
                                             # =0 이면 LLM 액션 미기록(history 는 정적 액션만 = 기존 동작 롤백).

# 2026-06-11 — LongShortRatioExtreme 절대임계 baseline-blind 교정(self-relative percentile observe)
CRYPTO_LSR_PERCENTILE_ENABLED=1               # MarketSnapshot.long_short_ratio_pct(군중 LSR 의 자기
                                             # 24h 분포 percentile) 적재 → entry_decisions context 에
                                             # decision_id 동반 기록. 근본: 절대 2.5/0.4 임계가 심볼/레짐
                                             # blind(군중 baseline BTC≈1.7~SOL≈3.4) → ETH median·SOL p10
                                             # 을 '극단'으로 오발화(LSR-endorsed 숏 55k=전체 진입 35%,
                                             # 100% short=0.4 롱쪽 사멸). percentile=symbol-adaptive '진짜
                                             # 극단' 측정. 행동 무변경 observe(signal 은 여전히 절대 임계).
                                             # enforce(절대→percentile 치환+episode dedup)는 pct cohort
                                             # n>=30 + /codex-quant 후. analyzer=scripts/analyze_lsr_threshold.py.
                                             # =0 이면 long_short_ratio_pct=None(byte-identical 기존동작).

# R4-② (2026-06-11) — macro regime 히스테리시스(dwell 평활)
CRYPTO_MACRO_REGIME_HYSTERESIS_MIN=0          # dwell-time(분). default 0=OFF=byte-identical(원시 라벨).
                                             # 근본: 원시 _classify_risk_regime(macro_bias.py)이 hard-
                                             # threshold(VIX≥25·SPX≤-1%)라 입력 경계진동 시 OFF↔NEUTRAL↔ON
                                             # whipsaw → preset/threshold cell 교란. >0 이면 기존
                                             # RegimeStateStore(dwell) 로 min_duration 내 반대 flip 보류
                                             # (직전 라벨 유지). dwell=wall-clock(_utc_now), 캐시 TTL=
                                             # monotonic(분리=시계 desync 차단). degraded/error 는 dwell·
                                             # 전이 우회(outage 가 dwell 오염 방지). store 실패=원시 fail-soft.
                                             # observe(항상): emit 라벨 전이 시 logger(macro_regime_transition)
                                             # → flip-rate cohort(scripts/analyze_macro_regime_transitions.py).
                                             # enforce(>0)는 whipsaw 빈도 cohort + /codex-safety 후.
                                             # ⚠️masking: enforce 시 genuine 전환을 최대 dwell window 만큼
                                             # 지연(kill_switch 직접경로 무관, D8 tighten 지연 가능=bounded).
# CRYPTO_MACRO_REGIME_HYSTERESIS_PATH         # (선택) dwell state 파일. 미설정=data/regime_state/_macro.json.

# 청산 게이트 정교화 (2026-06-09, session_2230) — pre-TP 이익트레일 'trend-alive 보류'
CRYPTO_PRE_TP_TRAIL_DEFER_MODE=observe        # off|observe|enforce. default observe. 데이터(210 closes):
                                             # Day15m swing TRAILING_SL 14/18 이 pre_tp_profit_trail(TP1전)
                                             # 트레일에서 발생 — MFE 1.40%→실현 +0.33%(1.07%p 반납),청산후
                                             # +0.89%(120m) 추세지속 = winner 조기절단. pre_tp_trail_defer
                                             # 가 adaptive_time_stop RUNNER 판정(trend_aligned∧fav_r≥proof∧
                                             # giveback≤cap) 이식해 트레일이 러너 조기절단하는지 판정.
                                             # observe=PRE_TP_TRAIL_DEFER_OBSERVE 기록만(트레일 정상=행동
                                             # 무변경, Codex S0/S1=0). enforce(미배선)=trend-alive 면 trail
                                             # skip — cohort(n≥30)+Codex(청산=codex_required)+peak-provenance
                                             # 가드 후에만. codex_required. reason='trend_alive_defer'=러너컷후보.
CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R=0.5         # RUNNER 입증 최소 favorable_r (ats CRYPTO_ATS_PROOF_R 와 동일 기본).
CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R=0.5      # peak 대비 되돌림 허용(초과=EXHAUSTION=보류안함). ats 와 동일 기본.
# (정합성 동시수정) load_recent_responses(LLM 작업기억 history)가 이제 executed=False(observe) 행 제외
# — *_OBSERVE counterfactual 이 'RECENT DECISION HISTORY'로 새던 누설 차단(기존 PRE_TP_GIVEBACK_OBSERVE 포함).

# 뉴스 매매 통합 (2026-06-09, WORK_news_trading_integration) — session_0830
CRYPTO_NEWS_FEED_ENABLED=0            # N1: LiveMarketDataClient.get_snapshot 이 news_feed.get_recent_news_cached
                                     # (전역 pool 1회 fetch+심볼필터, TTL, fail-soft)로 snapshot.news(as_dict
                                     # tuple) 채움 → 진입 컨텍스트(engine_profile)에 decision_id 와 기록(회고
                                     # join). =1 켜야 동작. record-only(주문 무영향). news_sentiment(float)는
                                     # 절대 미설정(events.py 진입 리스크게이트 도먼트 유지). =0 byte-identical.
CRYPTO_NEWS_FEED_LIMIT=8             # 스냅샷에 실을 심볼별 뉴스 건수.
CRYPTO_NEWS_FEED_TTL_SEC=180         # news_feed 캐시 TTL(전역 pool). per-tick·per-symbol fetch 폭주 차단.
CRYPTO_AINC_NEWS_CONTEXT_ENABLED=0   # N2(codex_required): 관리 LLM 프롬프트에 snapshot.news 재사용 주입
                                     # (추가 fetch 0). UNTRUSTED NEWS DATA 라벨+인젝션 방어로 렌더(full 본문만,
                                     # compact 제외). 뉴스는 LLM 제안 informs만 — sanitize_response/Safety
                                     # Constraints 가 모든 파라미터 클램프(SL후퇴·과대거리·addon cap 불변).
                                     # provenance=context_meta.news_seen(compact 시 미기록=거짓 차단). 효과는
                                     # 회고(M4) 채점 후 근거+Codex+승인 시에만 enforce. =0 byte-identical.
CRYPTO_AINC_NEWS_LIMIT=5             # 관리 프롬프트에 실을 뉴스 건수.

# AB-0025 (2026-06-09, codex_required) — 뉴스 high-severity → scenario force-refresh 트리거.
# IMP-375 G-FORCEREFRESH 의 뉴스 갭: AB-0021(급변/구조전환 force-refresh)에 뉴스 경로 연결.
CRYPTO_NEWS_FORCE_REFRESH_MODE=observe   # off|observe|enforce (default observe). _run_scan_once_impl 가
                                     # _ingest_news_gate 직후 _maybe_news_force_refresh(snapshots,settings) 호출.
                                     # snapshot.news(N1) headline → news_force_refresh.evaluate_news_triggers →
                                     # news_sentiment_gate.classify_headline(severity) → impact>=MIN 트리거.
                                     # observe=journal 이벤트('news_force_refresh_observe', source=news_gate)
                                     # 기록만(행동 byte-identical, orchestrator 미호출). enforce=
                                     # orchestrator.request_scenario_refresh(reason)(AB-0021, risk-neutral=
                                     # _force_refresh Event set→scenario cache 갱신; 주문/SL/사이징 무변경).
                                     # 안전: events.py news_sentiment 도먼트 유지(set 안 함)·should_block_entry
                                     # 미변경. enforce 는 데이터 채점+Codex+승인 후에만. =off byte-identical.
                                     # Codex review S0/S1=0(observe byte-identical·risk-neutral·fail-soft 확인).
CRYPTO_NEWS_REFRESH_MIN_IMPACT=70    # severity 임계(default 70=hack80/delist75/halt70 tier). 진입게이트
                                     # CRYPTO_NEWS_MIN_IMPACT(default 50)와 분리 — refresh 는 더 strict.
CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC=21600 # per-(symbol,headline) 재발화 차단 TTL=**6h**(헤드라인 관련성 수명).
                                     # 헤드라인 1건당 force-refresh ~1회 목표. ⚠️구 180s=fetch캐시 TTL 에 맞췄던
                                     # 버그 — AB-0025 enforce 채점(2026-06-09)서 동일 헤드라인 57회/3h 재발화
                                     # (TTL≈스캔간격→매스캔 만료) 적발 → 6h 로 수정(enforce 시 LLM 폭주 방지).
                                     # 진짜 새 전개=새 헤드라인=새 키로 재발화. seen-set 하드캡(_SEEN_MAX=512).
CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED=1 # default ON. defensive-news FP 필터(force-refresh 전용):
                                     # rescue/white-hat/averted/thwarted/foiled 어휘 헤드라인은 impact≥임계라도
                                     # skip(관측 FP "Yuga Rescues...Exploit"=hack/80 제거). ⚠️**공유 classify_
                                     # headline 미변경** — 엔트리 게이트 보수 차단 유지(필터는 observe 경로뿐).
                                     # ⚠️알려진 recall hole(독립감사): 부분복구형("white hat returns $X but $Y
                                     # drained")은 real loss 인데 필터됨=FN — 단 risk-neutral 경로라 FN=refresh
                                     # 지연뿐. 키워드셋 확장(recovered/returns) 금물(FN↑). enforce 전 M4 FP/FN
                                     # 채점 필수. =0 byte-identical 롤백.

# AB-0032 후속 (2026-06-09, learning_loop §6) — mistake_ledger 학습 위생 가드.
# 반복실수 ledger(자가발전 판단 패널)가 가짜win/추정청산으로 오염되던 것 수정.
CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=1  # default ON(정합성 가드). record_occurrence 가 pack trade 의
                                     # 학습 hygiene 플래그로 artifact 판정(reconstructor SSOT 재사용):
                                     # ① entry_stale_fake_win(가짜 0분 TP1=실제 트레이드 아님) → occurrence
                                     #    전량 제외. ② external_close_estimate(실제 청산·P&L 미검증) →
                                     #    occurrence 보존·net_r/outcome 만 제외(반복신호 보존+mean_R/loss_rate
                                     #    오염 차단; 전량제외 시 손실 ghost-drop 편중 survivorship 편향 방지).
                                     # per-artifact 정책은 CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED·
                                     # CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED(reconstructor) 상속.
                                     # =0 이면 기존 동작(artifact 도 실 net_r 기록=byte-identical 롤백).
                                     # 기존 오염 청소: python3 scripts/update_mistake_ledger.py --rebuild
                                     # (pack SSOT 재유도, atomic). Codex review+quant S0/S1=0(S2 과다제외 분리 반영).

# AB-0033 (2026-06-09, observe) — 진입 컨텍스트 capitulation 환경 라벨 + ledger row 확장.
CRYPTO_CAPITULATION_OBSERVE_ENABLED=1     # default ON(record-only). engine_profile._build_decision_context
                                     # 가 진입 ctx 에 capitulation_1h(1h RSI<30+vol≥2x+급락, fail-soft→False)
                                     # 기록 → ledger row + cohort stratify. ⚠️ **보조 환경맥락** — AB-0029
                                     # 진입봉 confirmation 1차 instrument 는 rvol_15m(기존). quant 감사:
                                     # 1h capitulation×15m Breakdown 진입=TF 불일치(15m capitulation ~35%
                                     # 무변별, support_bounce_study) → enforce 단독근거 금지. 진입결정·
                                     # conviction·attribution·mistake_id 무관(순수 ctx 기록). =0 byte-identical.
                                     # (ledger row symbol/exit_reason/capitulation_1h additive=confound 추적;
                                     # 독립 서브에이전트 감사 safety S0/S1=0·qa PASS, Codex 확인 Jun11 권장.)

# §16 B5 (2026-06-11) — approach character(②DIRECTION) observe. 진입 instrument 3층 완성.
CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=1   # default ON(record-only). engine_profile._build_decision_context
                                     # 가 진입 ctx 에 appr_character(orderly/panic/neutral)·appr_predicts
                                     # (hold/break)·appr_thesis_aligned(예측방향=진입 side?)·appr_approaching
                                     # ·appr_rsi_14/vol_ratio/speed_pct 기록. 근본: B3 room(=WHERE 거리)이
                                     # driftless null(엣지 0)인 걸 채울 *방향 drift* 측정 = "이 진입이 zone 을
                                     # hold/break 하는 쪽으로 갔나". support_bounce_study/resistance_reject_study
                                     # 양측 실증공식 정확 포팅(경계 포함성까지: support panic RSI<30·orderly≥45 /
                                     # resistance panic≥70·orderly≤55 / sharp |6봉speed|≥3% / vol panic≥2.0·
                                     # orderly<1.3). B2 와 독립(접근성격=순수 price-action, zone_map 불요). 행동
                                     # 무변경 observe(진입결정·주문·사이징·conviction·attribution·mistake_id
                                     # 무관). cohort=analyze_approach_character.py(net-R by thesis_aligned +
                                     # §16 곱셈 cell aligned×room+ → multiplicative_gate_ready). enforce(방향
                                     # 게이트/regime hard-block DEMOTE→soft-prior)는 곱셈 cell n≥30 + /codex-quant
                                     # 후에만(단독 aligned 게이트 금지). Codex /codex-quant xhigh 3패스 S0/S1/S2=0.
                                     # =0 byte-identical(appr_* 키 미기록). 임계는 study 실증치지 직관 아님(0-A).

# §16 B5 후반 (2026-06-12) — reversal bear-bypass shadow(G9). reversal 롱 self-block 계측.
CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW=1     # default ON(observe·record-only). Wyckoff Spring·LiqRecover 가
                                     # bear regime block_long 으로 self-block 되어 라이브 0건인 걸 계측.
                                     # *방향성* bear block(direction_block.has_safety_block False)만 면제해
                                     # 패턴검출 계속 → would-fire 시 shadow 기록(shadow_runner.
                                     # log_blocked_opportunity, source=reversal_bear_bypass:<engine>) 후
                                     # **return None(실발화 X = real path byte-identical)**. 비방향 *안전*
                                     # 하드블록(volatility/event/stand_down/tier1 event)은 절대 면제 안 함.
                                     # forward net-R 은 라이브 refresh_open_shadow_signals 자동청산. SupportDip
                                     # 은 이미 directional bypass 실발화(CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK).
                                     # enforce(실발화 bypass)는 shadow cohort net-R + /codex-quant 후에만.
                                     # =0 완전 no-op(기존 self-abort = byte-identical 롤백). Codex S0/S1=0.

# §16-3 청산 깊이 (2026-06-12) — 엔진 TP vs 구조 depth observe('MR=TP@저항' 검증).
CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=1      # default ON(observe·record-only). engine_profile
                                     # _build_decision_context 가 진입 ctx 에 tp_vs_structure(beyond/at/
                                     # short_of_structure)·tp1_r·tp_room_ratio 기록. 근본: 신호엔진 TP1/TP2
                                     # =고정 RR geometry(구조 무지) → MR 진입 TP 가 다음 구조(B3 eqr_room_fav_r
                                     # =다음 반대 zone) 너머면 도달난망→시간컷(B4 premature_cut). room=B3 동일
                                     # 소스. 행동 무변경(observe). cohort=analyze_exit_depth.py(net-R by
                                     # tp_vs_structure × MR/추세[exit_profile.is_tp_extend_denied] → 'MR×beyond
                                     # < MR×at = MR 은 TP@구조' 게이트). enforce(MR TP→구조 당김)는 cohort n≥30
                                     # + /codex-quant + backtest(post-exit drift=조기익절 승자컷 위험) 후에만.
                                     # =0 byte-identical(tp_* 키 미기록). Codex /codex-quant 2패스 S0/S1/S2=0.

# F3 (2026-06-12) — ALL_BLOCK 보호 SL carve-out(G18 생존갭). 안전 빵꾸.
CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT=1 # default ON(생존 우선). ALL_BLOCK 킬스위치가 SL/TP 자동청산
                                     # 까지 막아 **포지션을 SL 없이 가두던** 생존갭 교정(파산선 사수).
                                     # ON: ALL_BLOCK 이어도 *정적 보호 SL*(OrderRequest.protective_sl_exit
                                     # 표식 reduce_only)만 발화 — position_monitor 가 SL hit 시
                                     # _close_full(protective_sl=True), risk_engine 이 그 표식만 면제.
                                     # 신규진입·event_reducer/reverse-exit reduce_only·LLM 관리액션
                                     # (TIGHTEN_SL/TRAIL/EXTEND/DOWNGRADE)·TP익절은 ALL_BLOCK freeze 유지.
                                     # =0 byte-identical 롤백(기존 trap: ALL_BLOCK 이 보호 SL 까지 차단).
                                     # codex_required. Codex /codex-safety xhigh 2패스 S0/S1=0(carve-out
                                     # 을 protective_sl_exit 전용으로 좁힘[S1]·LLM freeze[S1]·테스트충돌 해소).

# [방향 재설계 2026-06-15, 도리#1·#6] CRYPTO_REGIME_DIRECTION_SOFT *삭제됨*. regime 방향정책
# (apply_regime_direction_policy hard/soft) 폐기 — 방향은 setup(지지존=롱·저항존=숏, meta-labeling)이
# 결정하고 regime/MTF/market_bias 는 confluence.score 소프트 가중(등급·우선순위)만, 방향 veto 아님.
# block_long/short = 안전 전용(volatility/event/stand_down/tier1). 토글 없음(코드 고정). 설계=
# flow/05_scenario/structure.md. (regime_side_gate·thesis D3 잔여 veto 는 후속 사이트.)

# 레짐 엔진 observe (2026-06-12, SYSTEM_DIAGNOSIS §Part 2) — trend×vol×funding×OI → momentum verdict 계측.
CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED=1   # **기본 ON**(record-only, testnet=검증환경 도리; =0 으로만
                                     # 명시 OFF=byte-identical, A/B 분리용). 근거(§Part 2-2/2-3 실측 net-R,
                                     # 97 paper close): 손실은 균일하지 않고 *특정 시장상태에 집중* —
                                     # up_chop −0.49R(win25%)·funding_neg −0.36R·mid_rvol −0.31R·TF_mixed
                                     # −0.25R 에서 출혈, OI상승 −0.04R(win67%)·trend정렬·고rvol·down_trend
                                     # 에서 breakeven 근접. =1 켜면 engine_profile._build_decision_context 가
                                     # regime_classifier.classify_regime(이미 기록된 ctx 스칼라 regime/
                                     # trend_1h·4h/rvol_15m/funding_rate/oi_change_pct 를 analyze_conditional_ev
                                     # 와 동일 버킷으로 *합성* — 재계산 아님)로 momentum_verdict(allow/block/
                                     # neutral)를 산출해 진입 ctx 에 regime_verdict/regime_label/
                                     # regime_block_reasons 기록. block(출혈) 우선 precedence(allow 동시성립도
                                     # block). 행동 무변경 observe(진입결정·conviction·attribution·사이징·주문
                                     # 무관 — 어떤 소비자도 이 키를 읽지 않음). cohort=analyze_regime_ev.py
                                     # (verdict 를 raw 필드에서 *재유도* → 이 플래그 OFF 여도 측정됨). enforce
                                     # (verdict→진입차단)는 cohort n≥30 + /codex-quant 후 별도작업(범위 아님).
                                     # 임계는 §Part 2 실측치(직관 아님, 0-A) — Codex xhigh S0/S1=0. =0 byte-identical.

# P1 — 엔진×조건 net-R eligibility 층 (2026-06-12, SYSTEM_DIAGNOSIS §Part 2 / §5 P1, codex_required)
CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=1  # **기본 ON**(record-only 검증완료 — testnet=검증환경 도리,
                                     # default-OFF 금지). OFF(=0)면 byte-identical(A/B 분리용). 근거(§2-1 leave-one-out·
                                     # §2-2 조건별 net-R, 98 paper close): fade 2엔진(FearGreedExtreme+
                                     # LongShortRatioExtreme, n40)=손실 64%(−11.9R). 유일 +EV 포켓=
                                     # LSR×funding_flat(+0.010R/n11/win55%). =1 켜면 engine_profile.
                                     # _build_decision_context 가 (chosen_engine, 현재 조건버킷) →
                                     # engine_eligibility.classify_eligibility(맵=data/eligibility_map.json,
                                     # net-R SSOT=build_learning_positions, build_eligibility_map.py 가 생성)로
                                     # verdict(eligible/downsize/suppress) 산출해 진입 ctx 에 elig_verdict/
                                     # elig_basis/elig_engine_net_r/elig_strength 기록. Kelly(글로벌 sizing)와
                                     # *겹치지 않는* 가치: ① 조건-aware(LSR funding_flat 포켓 보존 — Kelly
                                     # 글로벌은 LSR 통째 차단) ② eligibility 층(candidate-selection/gate_policy
                                     # 인접, sizing 아님). 행동 무변경 observe(진입결정·conviction·attribution·
                                     # 사이징·주문 무관 — 어떤 소비자도 이 키를 읽지 않음, regime_verdict 와 동일).
                                     # 맵 부재/손상 → 미기록(fail-soft). risk-monotonic(suppress strength=−EV
                                     # 깊이 비례, blanket 아님). cohort=analyze_eligibility_cohort.py(verdict 를
                                     # raw context+맵에서 *재유도* → 플래그 OFF 여도 측정; gate=**forward/OOS
                                     # cohort 전용** — in-sample 자명우위 배제, Codex S0). enforce(verdict→진입
                                     # 억제/축소)는 forward cohort n≥30 + /codex-quant 후 별도작업(범위 아님).
                                     # ⚠️ 레짐 게이트(regime_classifier)와 49 suppress 중 40 중복(redundant)·
                                     # 9 P1단독(엔진별 −EV) — enforce layering 순서는 forward 측정 후. 임계는
                                     # §Part 2 실측치(직관 아님, 0-A). Codex xhigh 2패스 S0/S1=0. =0 byte-identical.
# rollback: CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=0 (.env 명시 OFF) → 봇 재시작. 맵 재빌드:
#           python3 scripts/build_eligibility_map.py --venue paper (read-only 산출물, 봇 로직·.env 무변경).

# P3 — AI Native LLM 관리층 복구 (2026-06-12, SYSTEM_DIAGNOSIS §3·§5 P3, codex_required)
# 라이브 근본확정: 관리 7b(POSITION_MANAGER)가 단일 ollama 경합으로 45s 타임아웃 25/25 →
# 제안 미생성 → 33h+ 0액션. + 진입 3b 가 format='json' 에서 verbose reasoning 발행해
# num_predict 예산 소진→confidence 키 truncate(106 missing). 처방=GBNF schema + staleness env + 진단계측.
CRYPTO_AINC_GBNF_SCHEMA_ENABLED=1            # default ON. ollama /api/generate 의 format 에 'json'
                                     # 대신 JSON Schema 객체를 실어 GBNF schema-constrained decoding →
                                     # required 키 누락 0(진입 confidence·관리 action/confidence 구조강제).
                                     # ⚠️ schema=*구문* 보장이지 런타임안전 대체 아님 — parse_response/
                                     # sanitize_response/ActionExecutor clamp(가격·SL후퇴·tier·kill) 전부 유지.
                                     # =0 롤백 → format='json' byte-identical(키 누락 가능 복귀).
CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=15         # 비동기 LLM 제안 stale-drop 임계(초). default 15
                                     # (=레거시 byte-identical). ollama-7b 관리 latency(warm 11s,
                                     # 경합 시 ↑) 고려해 7b 운영 시 45~60 으로 넓힐 수 있음 — 단 widen=
                                     # 오래된 판단을 현재가에 적용 위험 → apply 직전 가격재검증(아래)이
                                     # widen 시에만 활성. 0/음수/파싱실패→15 복귀. ⚠️ widen=2-4(ollama
                                     # 동시성) 결정과 함께(주인님 결정). 명시 max_age_sec 인자(테스트)는 우선.
CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP=0.005  # widen 된 window 에서 propose-시점가 대비 apply-시점가
                                     # 허용 drift(0.5%). 초과 시 비-HOLD 제안 drop(stale-price SL/TP/exit
                                     # 차단, Codex S1). 0=drift 검증 비활성(가격 미상만 차단). HOLD 면제.
                                     # default 15 window 에선 이 블록 자체 skip=byte-identical.
CRYPTO_AINC_DIAG_INTERVAL_SEC=300           # 관리 파이프라인 진단 롤업 INFO 주기(초). default 300(5분).
                                     # propose/no_llm_skip/generated/fallback/stale_age/stale_opened/
                                     # stale_price/applied + mgmt_lat avg·max 를 한 줄 출력(그동안 silent
                                     # 이던 단계 가시화→재시작 후 근본확정·복구검증). record-only. 0=비활성.
```

---


## CRYPTO_VOL_STATE_ENABLED (2026-07-02 소급 등재 — 냉정진단 P0③)
- default **ON** (threshold_resolver.vol_state_enabled, explicit OFF=rollback). AB-0026/IMP-377 D1: per-symbol 변동성 상태(calm/normal/elevated/panic)로 ATR geometry 곱연산. 수치=연구 D1 prior + _VOL_STATE_CLAMP 바운드. Stage-2 cohort 보정 대상.

## 2026-07-02 default ON 일괄 전환 (12종 — 대표님 도리 집행: "default ON, OFF=성과부진/업그레이드 정비 일시상태만")
근거 감사 = pipeline/results/session_20260702_2117 (렌즈 D) + default-OFF 플래그 전수 판정(29종). 전부 완성·배선·테스트 확인 후 전환. rollback = 각 env=0.
- **정렬형 5** (이미 .env=1 라이브 ON, code default만 OFF였던 불일치 — 행동 변화 0): CRYPTO_LIMIT_ORDER_ENABLED · CRYPTO_PAPER_RESTING_SIM_ENABLED · CRYPTO_LADDER_EXECUTE_ENABLED · CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED · CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED
- **활성화 7** (검증후켜기 잔재 해소 — 행동 변화 있음): CRYPTO_LIVE_DD_MONITOR_ENABLED(안전층 추가) · CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED(진입 직후 보호주문) · CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE(regime 한도 조임만 — ALLOW_LOOSEN=False 유지) · CRYPTO_EXIT_VOL_MAXHOLD_ENABLED(downside-only 단축=보수화) · CRYPTO_RVOL_TOD_ENFORCE · CRYPTO_SESSION_DYNAMIC_ENFORCE · CRYPTO_SESSION_EVENT_RESOLVE_ENABLED(이벤트 주변 BLOCK 활성 — 과차단 관측 시 정비 OFF)
- **보류(전환 안 함)**: CRYPTO_EXIT_VOL_CHANDELIER/PARTIAL(R9 2026-06-23 대표님 결정 — 적응 *방향* 미검증·상충 = 설계 미확정, 검증후켜기 아님) · MAXHOLD_LENGTHEN(min(엔진캡,vol) 합성 미완) · CRYPTO_ENGINE_PARAMS(생산측 save 배선 0 = 켜도 no-op) · CRYPTO_MTF_SWING(런타임 호출자 0 — 스윙게이트 S2-b에 녹여넣기 or 삭제) · CRYPTO_AINC_UNIVERSE_LLM(죽은 플래그 — 삭제 후보)
- **정당 opt-in 유지 17**: 안전가드 8(MONITOR_TRIGGER_MARK_FALLBACK·LEG2_FIXED_FALLBACK·D8_ALLOW_LOOSEN·VOL_TARGET_SIZE_UP[Q1 선결]·BOOT_AUDIT_AUTOFIX·AUTO_ENQUEUE_SUGGESTIONS·ORPHAN_AUTO_CLOSE_CONFIRM·AINC_DRY_RUN) · rollback 1(KILL_FAIL_CLOSED) · A/B 챌린저 3(MAKER_ENTRY+maker_shadow·AB_SHADOW·GEMINI_SHADOW) · 노브/모드 5(COMBINED_MULT_CAP/FLOOR·KELLY_RHISTORY_FILTER·ADDON[모드 SSOT]·POLICY_TIER류·OVER_EXTENSION[성과 반증 OFF])

## 2026-07-02 default ON 2차 전환 (대표님 "싹 전환" 지시)
- **CRYPTO_EXIT_VOL_CHANDELIER_ENABLED · CRYPTO_EXIT_VOL_PARTIAL_ENABLED → ON**: R9(06-23) '방향 미검증' 보류를 대표님 지시로 해제 — 방향 판정은 라이브 성적표로, 역행 시 정비 OFF(env=0).
- **CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED → 완성 후 ON**: 미완성(연장 시 ATS 엔진캡 초과, Codex S2)을 녹여넣기로 해소 — apply_vol_state_to_max_hold(lengthen_cap=) min(엔진캡, vol_adjusted) 합성 구현 + position_monitor 캡 전달(native+_extend_cap_for_engine). 캡 미상=연장 금지(fail-conservative). 테스트 3종 신설.
- **CRYPTO_ENGINE_PARAMS_ENABLED → ON**: 소비층 배선 완비·파일 부재 시 no-op(무해). 생산측(save 배선)은 P3 학습 폐루프.
- **전환 제외(사유 확정)**: CRYPTO_MTF_SWING_ENABLED(엔진 자체 미배선 — 스윙게이트 S2-b에서 녹여넣기 or 삭제) · CRYPTO_AINC_UNIVERSE_LLM(호출자 0 — 삭제 후보) · 정당 opt-in 17종(켜면 역효과: DRY_RUN=실행 정지, ALLOW_LOOSEN=한도 완화, LEG2_FIXED_FALLBACK=0-A 위반, VOL_TARGET_SIZE_UP=Q1 안전결함 선결 등 — 1차 기록 참조).
- 검증: pytest 전건 PASS(EXIT=0). 낙진 수리 = default 단언 개명 + explicit-off(env=0) rollback 경로 보존(assert 약화 0).

## 2026-07-05 — P1 청산버퍼-SL-MMR 하드 게이트 (F1, 유일 S1)
- **CRYPTO_LIQ_GATE_MMR=0.0065**: 격리 one-way 청산가 추정용 maintenance margin rate. tier-1 MMR 상충(0.004↔0.0065) 중 보수(큰) 값 = SIGNED leverageBracket 실측 확정 전 이론 prior. validate `0≤mmr<0.5`.
- **CRYPTO_LIQ_GATE_BUFFER_MULT=1.5**: SL 이 확보해야 할 청산거리 대비 안전배수(margin-of-safety: funding drift·mark-last 스프레드·청산 슬리피지). validate `≥1.0`. 차단 조건 `liq_dist < buffer_mult × sl_dist`.
- 배선 = `risk_engine.py` `_evaluate_entry`/`_evaluate_short_entry` 2지점(기존 `1/leverage` 검사 병존). 순수함수 = `engine/risk/risk/liquidation_gate.py`. 공식 = Binance USDT-M 격리 one-way 닫힌형(1차출처 재현 검증). 과차단 0 검증(C행 대표값 무발동) + 전건 pytest 5944 PASS.

## 2026-07-05 — P2 probe: 게이트 MMR 심볼별 실측 정밀화
- **CRYPTO_LIQ_GATE_MMR_BY_SYMBOL=** (신설, JSON dict — 기존 SYMBOL_RISK_MULTIPLIER 파서 재사용): 미설정 시 P2 실측 기본표(SIGNED leverageBracket@demo-fapi 2026-07-05) — BTCUSDT 0.004(tier-1 0~50k) · ETHUSDT 0.005(0~100k) · SOLUSDT 0.010(0~50k) · XRPUSDT 0.006(tier-2 — abs cap 5k 경계 보수). ⚠️ testnet 값, mainnet 동일성 미확인 — 분기별 재실측 권장. validate: 각 값 finite & [0,0.5).
- **CRYPTO_LIQ_GATE_MMR 0.0065→0.01 상향**: 역할 강등 — dict 미포함 미지 심볼의 보수 폴백(SOL 실측 0.010 이 구 이론 prior 0.0065 초과 실증). 10x 문턱 0.004→6.43%/0.01→6.06%, 실 SL 1~3% 라 무발동 불변.

## 2026-07-05 — EV Stage-2 P2: p_win 차등 배선 + seq EV 통일
- **CRYPTO_SEQ_EV_MARGIN_LIMIT= / CRYPTO_SEQ_EV_MARGIN_NOW=** (신설, 명시 override 전용): seq `decide_entry_mode` 매트릭스의 EV-margin. **미설정=기존 RR env 유도**(`default_win_prior()×(1+RR_th)−1` — ABS_MIN=1.0 기본에서 limit=0.15R·now=0.5R, p_win 미주입 시 구 RR 비교와 byte-identical, 격자 전수 증명 tests/test_seq_ev_parity.py). R 단위 EV 라 0/음수 유효, NaN 거부.
- **CRYPTO_EV_PWIN_CACHE_TTL_SEC=300** (신설): `win_prior.resolve_entry_p_win` 의 engine_health(Kelly W 동일 SSOT) TTL 캐시 — 후보당 디스크 재읽기 금지. 배선 3지점(enqueue zone_scenario·fire D2 thesis_builder·seq executor) 동일 p_win 소스. flip 리플레이(최근 20k): 개방 73·엄격화 6,649(추세형 breakeven 1.0→1.5~1.77 · 회귀형 →0.818). 차등 조정은 기존 CRYPTO_EV_PRIOR_TREND/REVERT·CRYPTO_EV_SHRINK_K(_SCALP) 로만(토글 신설 금지 도리).

## 2026-07-05 — EV Stage-2 P2 검수 보완 (3채널 findings: 정합성·정직화)
- **CRYPTO_EV_TREND_EXTRA_ENGINES=** (신설, 콤마 목록 override): EV-prior 전용 추세형 집합(`win_prior._EV_TREND_EXTRA`, 기본=`TrendInitiation,AlBrooks2ndEntry`). polarity 집합 `regime_side_gate._TREND_FOLLOWING` 은 방향 게이트 소유라 **불변** — 신규 추세 엔진이 EV 게이트에서 revert prior(0.55)로 silent 완화되던 갭만 봉합(B, S2). 미설정=기본집합. 설정 시 기본집합 대체(polarity 집합은 항상 trend 유지).
- **A(S1)**: seq p_win 키 = `source_engine or engine_name`(executor `_apply_seq_gate`) — enqueue·fire D2·seq 3지점 origin-engine 통일(env 아님, 코드 정합). flip 재측정: 개방 73·**엄격화 6,758**(B 재분류 +109). entry_decisions 는 origin-engine 키라 리플레이는 byte-identical, A 효과는 라이브 executor seq 게이트에서 발현.
- **C(방어)**: `CRYPTO_EV_SHRINK_K(_SCALP)` 음수 시 `max(0,k)` 클램프(구 -n & n=n → ZeroDivisionError). `CRYPTO_SEQ_EV_MARGIN_*` NaN 검사 → `math.isfinite`(±inf 완화 구멍 봉합). `CRYPTO_LIQ_GATE_MMR_BY_SYMBOL` 오형식 값 fail-loud(ConfigurationError). env 기본값·판정 무변경(방어/정직화만).

## 2026-07-05 — ⚠️ 추세형 EV 차단 임시 un-gate (대표님 판정 — env default 만, 공식 불변)
> 사유: 추세 스캘핑 알고리즘 **미완성** → 낮은 페이퍼 승률(raw≈0.36)로 조기 차단 방지. **완성 시스템 승률 실측 후 문헌값 복귀 = 그때 차단 재도입.** shrinkage/EV 공식 절대 불변 — env 기본값만.
- **CRYPTO_EV_PRIOR_TREND=0.505** (default 변경 0.40→0.505): 추세형 이론 prior 를 Stage-1 균일 0.50 중립 근처로(미세 상방=raw 하방 드리프트 상쇄). 문헌값 0.40 = docstring 보존, env override 로 즉시 복귀.
- **CRYPTO_EV_SHRINK_K=5000 / CRYPTO_EV_SHRINK_K_SCALP=5000** (default 변경 150/70→5000): 미완성-알고 raw 비중 대폭 축소(prior 지배). 문헌값 150/70 보존. **⚠️ 표본 n≫500 이면 raw 재지배 → 차단 재발 = 본질적 시한부**(margin-of-safety, 완성 전 재점검).
- **flip 리플레이 실증(계산-only, 최근 20k)**: 조정 후 개방 73·**엄격화 0**(전 추세형 p_win≈0.504~0.505 breakeven≈0.98<1.0 → RR1.0 신호 통과=Stage-1 중립 복귀 · 회귀형 0.55 불변 open 유지). 조정 전(문헌 0.40/150/70)=엄격화 6,758. 회귀가드 = `test_win_prior::test_trend_scalp_ungate_baseline_default`.
- 차등 조정은 여전히 기존 CRYPTO_EV_PRIOR_TREND/REVERT·CRYPTO_EV_SHRINK_K(_SCALP) env 로만(토글 신설 0 — 방식 개편 도리).

## 2026-07-07 — boot STOP/TP verify/re-arm (P2 probe-e GAP-A/B 봉합)
- **CRYPTO_BOOT_PROTECTION_REARM_ENABLED=1** (신설, default ON): binance_virtual 재시작 `_reconcile_with_exchange` 거래소-성공 경로 말미에 openAlgoOrders 1회 조회 → 복구 포지션(SL 보유)별 protective STOP verify. **GAP-B**(진입 시 algo 발주 실패 → 거래소 STOP 부재) = 디스크 SL(ratchet 반영)로 재발주. **GAP-A**(ratchet 후 거래소 STOP 이 wider 고정) = 존재 protective STOP 전수 수집 → 최타이트 trigger 기준 ≥1틱 tighter 판정 시 신규 발주 성공 후 전부 취소(fail-safe 순서). disaster `dsl-` 제외, TP 는 부재 시만, 전 실패 warning+계속(부팅 crash 금지), tighten-only(`_protective_sl_write_allowed` — SL 후퇴 불가). =0 롤백(구 거동: verify 없음, 거래소 잔존에만 의존).
- 검수: 2-lens REFUTE(safety·quant opus) S0=0 + indie(deepseek-r1 — 전 findings rejected, reduce_only=False 제안은 강기각). 잔여 uncertain = demo openAlgoOrders 응답 필드명 라이브 probe(방어적 파싱으로 degrade-safe). pytest 전건 PASS(EXIT=0).

## 2026-07-07 — F9 재검증 + P5-1 슈퍼바이저 (P3-3·P5-1)
- **CRYPTO_LEG2_REARM_REVALIDATION_ENABLED=1** (신설, default ON): resting leg2 체결 전 blended 평단 청산버퍼 재검증(F9-b) — paper=fill 직전, binance_virtual=lifecycle 45s 주기, 위반 시 취소(fail-open: 데이터 부족=no-op). =0 롤백은 F9-b 만(F9-a 게이트는 P1 패턴대로 플래그 없음 — 완화는 LIQ_GATE_BUFFER_MULT/MMR env).
- **CRYPTO_THREAD_SUPERVISOR_ENABLED=1** (신설, default ON): 핵심 데몬 4종(scan/monitor/reconcile/safety) 워치독 60s — 사망 시 텔레그램 경보+재기동, 10분 3회 초과 시 포기 경보 1회. =0 워치독 미기동(1h heartbeat 만).

## 2026-07-07 — P5-2 rate governor · P3-⑤ DD taper · P4-3a fill 정직화
- **CRYPTO_RATE_GOVERNOR_ENABLED=1** (신설): binance_live_client 429/418 공유 쿨다운(Retry-After 존중·지수 backoff 2s→×2 cap 60s·per-call 대기 캡 10s·4워커 공유). =0 구 거동.
- **CRYPTO_DD_SIZE_TAPER_ENABLED=1 · CRYPTO_DD_TAPER_START=0.05 · CRYPTO_DD_TAPER_FULL=0.15 · CRYPTO_DD_TAPER_FLOOR=0.25** (신설): equity peak DD 기반 사이징 taper — 최종 damper=min(연속손실, dd)(이중감쇠 방지). 이론 prior(kill 문턱 0.15 정합) — Stage-2 실측 튜닝 대상. 단위=소수 fraction.
- **CRYPTO_DD_PEAK_SANITY_MAX=0.25** (신설): 디스크 peak 로드 시 함의 DD>0.25 면 폐기·재초기화(demo 잔고 리셋 stale peak 허위 kill 방지 — 실 대형 DD 는 kill_switch 영속이 커버).
- **CRYPTO_BACKTEST_NEXT_OPEN_ENTRY=1 · CRYPTO_BACKTEST_CONSERVATIVE_FILL=1 · CRYPTO_BACKTEST_FILL_PENETRATION_BPS=1** (신설, 백테 전용): 진입=다음 봉 open·TP penetration(SL touch 유지). =0 구 touch/exact-close.
- **CRYPTO_PAPER_RESTING_CONSERVATIVE_FILL=1 · CRYPTO_PAPER_RESTING_PENETRATION_BPS=1** (신설): paper resting leg2 touch→penetration(체결가=limit 유지). probe-a 낙관편향 봉합. =0 구 touch.

## 2026-07-07 — P5-⑤ kill 과민 완화 (F7)
- **CRYPTO_INCIDENT_PING_FAIL_COUNT=5** (구 CRYPTO_INCIDENT_FAIL_WARN=3 승계·완화) · **CRYPTO_INCIDENT_PING_FAIL_MIN_SEC=120** (신설 AND 지속조건, 0=카운트만): 네트워크 블립의 entry_only 과민 트립 흡수. ⚠️의미론: 기본값에서 COUNT(5)==CRIT(5) → 연속-실패 트립의 entry_only 구간 공집합(즉시 all_block — 5연속≈4분+ 실장애 판정, SL carve-out 유지). 구 매핑([3,5)=entry_only) 복원 = 3/0.

## 2026-07-11 — W2-S5 다엔진 합의 사이즈 배수 (수익 레버 #2 — ρ̂-shrinkage breadth)
> 설계 SSOT = `docs/research/2026-08-08-flow-v2-archive/flow_V2/03_strategy_scenario` Track B-1. 다엔진 동시발화의 결합은 '개수'가 아니라 **effective breadth**(상관 할인 후 독립 베팅 수 `N_eff=N/(1+(N−1)ρ̄)`, Buckle 2004)다. 합의를 하드 발화게이트가 아니라 **연속 사이즈 배수**로 써야 breadth(√N_eff, Grinold)를 보존하며 공격적 사이즈업이 가능. scan-time(`build_entry_decision`)에서 동시발화 후보군 side_corr ρ̄ 로 배수 산출→scenario rec carry(frozen-coordinate)→fire signal→`executor._compute_combined_mult`(9→10 factor). ρ̂ 소스 = 기존 `data/engine_corr_map.json` `pairs[*].side_corr`(신규 수집 신설 0).
- **CRYPTO_MIXING_ENABLED=1** (신설, default ON): consensus_factor 소비 게이트. =0 → 배수 미적용(combined_mult byte-identical to 구 거동). off/false/no/"" 도 OFF 취급.
- **CRYPTO_MIXING_CONSENSUS_MULT_MIN=0.7 · CRYPTO_MIXING_CONSENSUS_MULT_MAX=1.5** (신설, 미검증 prior): 배수 클램프 하/상한. MIN>0(0 금지 — 비동의 시에도 진입 0 사이즈 방지), MAX≥1. **페이퍼 성적 확정 대상**(하드코딩 최종값 아님).
- **CRYPTO_MIXING_CONSENSUS_SCALE=2.0** (신설, 미검증 prior): tanh 포화 스케일. 배수 = 1+(MAX−1)·tanh((net−1)/SCALE)(net≥1) / 1−(1−MIN)·tanh((1−net)/SCALE)(net<1). net=N_eff_agree−N_eff_disagree, baseline(단독) net=1 → 배수 1.0(중립). 예: K=3 완전독립 → net=3 → 1.3808.
- **CRYPTO_MIXING_RHO_PRIOR=0.8** (신설, 미검증 prior): ρ̂ 미측정 페어 상관 prior(보수 = 높은 상관 가정 → N_eff↓ → 배수 억제). 상관 불명 시 과대 부스트 금지. prior 0.8 asymptote N_eff→1.25 → 미측정 상한 배수 ≤1.06(정확히 1.0 아님).
- **CRYPTO_MIXING_CORR_MAP_PATH=** (신설, 미설정=`data/engine_corr_map.json`): 런타임 ρ̂ 제공자 경로. 상대경로는 repo 루트 기준. 부재/손상 → 빈 lookup(fail-safe prior).
- **CRYPTO_MIXING_CORR_MAP_TTL_SEC=300** (신설): corr map 캐시 TTL(초, mtime 미검사 — 재빌드 반영 최대 TTL 지연). low_confidence 페어(cofire<min)는 조회 제외.
- **CRYPTO_MIXING_EWMA_LAMBDA=0.97** (신설, **오프라인 전용**): `OnlineCorrEstimator` EWMA λ(RiskMetrics). 런타임 consensus_size_mult 경로 미사용 — LW(EWMA→shrinkage) 정식 추정기는 오프라인 검증 스크립트(`scripts/analysis/mixing_consensus_distribution.py`)에서만. 런타임 승격은 별도 슬라이스.
- **안전·정합**: 배수는 하류 `combined_mult` clamp(IMP-378)·RiskEngine per-trade risk cap **아래에서** 동작(우회 아님). ⭐ **risk-cap 클램프(surgery #1)**: 배수>1.0 이 risk-binding 진입에서 per-trade cap 초과 시 RiskEngine 통째 리젝(churn) → executor `_position_size` 가 risk_budget 을 cap 상당(equity×effective_max_risk_per_trade_pct×sym_mult, risk_engine.py:771/860 동일 산식)으로 clamp → 리젝 대신 cap-사이즈 진입(RiskEngine 게이트 본체 무변경=백스톱). 소비 seam(fire `_safe_mult`·executor)에서 carry 값 [MIN,MAX] 재클램프(디스크 rec 손상 방어). 검수 = 2-lens REFUTE(safety·quant) + `test_mixing.py`·`test_mixing_consumer.py`.

## 2026-07-12 — Wave 3 M-B: 관리 RUNNER/EXHAUSTION 임계 env 통합 (classify_state 단일 SSOT)
> 설계 SSOT = `docs/research/2026-08-08-frozen-surfaces/whitepaper/06_manage.md §2-3` + `docs/research/2026-08-08-flow-v2-archive/flow_V2/06_manage/plan.md` M-B. check_and_act 25단계 → 4-상태 상태기계(SEED/PROOF/TREND_ALIVE/EXHAUSTION) 전면 교체. RUNNER/EXHAUSTION 판정이 5곳(adaptive_time_stop·tp_downward·pre_tp_trail_defer·pre_tp_giveback·classify_runner_state)에서 각자 재계산하던 것을 `trade/manage/lifecycle_state.classify_state` **단일 SSOT** 로 통합 → same-tick 모순·임계 drift 원천 봉합. 소비자(ats/tp_downward/trail_defer)는 매 틱 1회 산출한 `_state_runner` 를 **주입**받아 독립 재계산하지 않는다. **골든마스터 패리티 260/260**(scratchpad/mb_golden) — 기본값 불변이라 거동 byte-identical(구조 교체).
- **CRYPTO_MANAGE_PROOF_R=0.5** (신설, default 0.5 = ats 검증값 재사용): RUNNER 입증 최소 favorable_r. 구 **CRYPTO_ATS_PROOF_R** · **CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R** 을 승계·통합(deprecated). `manage_proof_r()` = CRYPTO_MANAGE_PROOF_R → (미설정) 구 CRYPTO_ATS_PROOF_R fallback → 0.5. 레거시 오버라이드 무손실.
- **CRYPTO_MANAGE_GIVEBACK_CAP=0.5** (신설, default 0.5): peak 대비 되돌림 허용(초과=EXHAUSTION). 구 **CRYPTO_ATS_GIVEBACK_R** · **CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R** · **CRYPTO_TP_DOWN_GIVEBACK_R** 을 승계·통합(deprecated). `manage_giveback_cap()` = CRYPTO_MANAGE_GIVEBACK_CAP → (미설정) 구 CRYPTO_ATS_GIVEBACK_R fallback → 0.5.
- **deprecated(fallback 존중, 신규 설정 금지)**: CRYPTO_ATS_PROOF_R · CRYPTO_ATS_GIVEBACK_R · CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R · CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R · CRYPTO_TP_DOWN_GIVEBACK_R. 프로덕션(check_and_act)은 이들을 소비하지 않고 CRYPTO_MANAGE_* 만 소비(satellite 의 직접/레거시 호출 경로에서만 fallback). 기본값 0.5 불변 = 패리티 보존. ⚠️ pre_tp_giveback 의 트리거 env(CRYPTO_GIVEBACK_TRIGGER_R/CRYPTO_GIVEBACK_R/CRYPTO_GIVEBACK_FRAC/…)는 **profit-lock 축이지 RUNNER 분류 아님** → 통합 대상 아님(그대로 유지).
- **peak-feed 커플링 해소(판정4·§3-J)**: favorable_r/peak 산출을 `triple_barrier.is_enabled()` 게이트 밖으로 이동(classify_state 전제). 기본 ON이라 패리티 무영향 — _tb OFF 시 손실측 관리(early_loss_cut·giveback·W2)가 죽던 latent 결합 원천 제거.
- **이주(구조)**: `engine/manage/manage/position_monitor.py` → `trade/manage/position_monitor.py`, `engine/manage/monitor/preset_safety.py` → `trade/manage/preset_safety.py`, `engine/execute/execution/position_monitor.py`(shim) 삭제, 빈 `engine/manage/` 트리 제거. 검수 = 골든마스터 패리티 260/260 + safety_invariant_check PASS + 2-lens REFUTE(order-path/liquidation).

## 2026-07-12 — Wave 3 E6: 11-factor 곱 사이징 폐기 → 단일 Kelly (백서 04 §2-3③)
> 설계 SSOT = `docs/research/2026-08-08-frozen-surfaces/whitepaper/04_entry.md §2-3③` + `docs/research/2026-08-08-flow-v2-archive/flow_V2/04_entry/plan.md` E6 + `research.md §D`(선행 실측). `executor._compute_combined_mult`(11-factor 곱 + IMP-378 clamp)를 **단일 Kelly** `f=(rr·p̂−(1−p̂))/rr`(b=계획 RR, p̂=shrunk win_prior)로 전면 교체(`_compute_size_mult`). 축소축(damper·vol_target·style_regime·trend_phase·lves·seq)은 `frac_eff`의 **min-결합**(곱→기하붕괴 폐기), consensus(레버#2)는 frac 채널 보존, grade/ev/confluence는 p̂로 흡수(이중카운트 제거). 반환 = `size_pct/EFF` 배수 → `_position_size`·ladder 공유 → `risk_budget=equity·min(size_pct,EFF)·sym`(백서 교차계약 2). floor=0(死의 나선 방어는 상류 EV 게이트로 이관). **오프라인 분포 패리티**(scratchpad/e6_size_parity_rerun.py, paper 250 cohort): 전건 effective ≤ per-trade cap 1.5% · effective median 신/구 1.25× · >2× 발산 0 · per-trade cap 바인딩 86% · 저RR 꼬리 14%(§D 예측 일치).
- **deprecated(무단 제거 금지 — 소비 코드 삭제됨)**: **CRYPTO_COMBINED_MULT_CAP** · **CRYPTO_COMBINED_MULT_FLOOR**(IMP-378 combined_mult clamp — 곱이 사라져 무의미, `_resolve_combined_mult_clamp` 삭제). **CRYPTO_CONFLUENCE_BOOST_ENABLED** + `CRYPTO_CONFLUENCE_BOOST_*`(confluence_boost 모듈 삭제 — 소비 0). governance `DEFAULT_SYSTEM_ENV_VALUES`에서 CRYPTO_CONFLUENCE_BOOST_ENABLED 제거.
- **유지(retire되지 않음)**: **CRYPTO_KELLY_FRACTION**(0.5 base_fraction) · **CRYPTO_KELLY_MAX_PCT**(0.05 cap) · **CRYPTO_KELLY_ENABLED**(=0 → flat per-trade 백오프 폴백, 여전히 operator knob) · **CRYPTO_KELLY_MIN_SAMPLE**(R-history status 리포트, trade_logger 공유) · **CRYPTO_MIXING_***(consensus 보존) · **CRYPTO_EV_PRIOR_*/CRYPTO_EV_SHRINK_K***(p̂ SSOT).
- **⚠️ grade sizing env → E8-a(2026-07-12) 은퇴로 승계 종료**(구 "미deprecate" 무효화): **CRYPTO_GRADE_SIZING_ENABLED** · `CRYPTO_GRADE_SIZE_*`는 E6 시점엔 `engine/infra/backtest/simulator.py`가 grade_sizing.get_multiplier 를 소비해 in_place 유지됐으나, **E6 후속으로 백테 simulator 도 단일 Kelly 로 미러**(현 simulator 는 `classify_grade` 감사 라벨만 소비, sizing 배수 미소비) → 프로덕션·백테 소비 0 확정 → **E8-a 에서 모듈·knob 전면 은퇴**(아래 블록). **CRYPTO_EVENT_GATE_ENABLED/CRYPTO_EVENT_SIZE_MULT**는 무관(여전히 confluence.py/event_calendar 소비 → 유지).

## 2026-07-12 — Wave 3 E8-a: grade_sizing 모듈·knob 일괄 은퇴
> 배경 = E6(커밋 14c3215)이 grade tier 사이징을 폐기(E5 실측: 비단조·A+≈C WR)하고 단일 Kelly 로 전면 교체, scout 캡을 executor `_SCOUT_SIZE_MULT=0.25` 상수 계약으로 명시화했으며, E6 후속으로 백테 simulator 도 단일 Kelly 미러(grade 는 `classify_grade` 감사 라벨만) → `trade/entry/grade_sizing.py`(`get_multiplier`)의 프로덕션·백테 소비 = 0(테스트·conftest 만). dead module/knob 정리.
- **은퇴(소비 코드 삭제됨 — 신규 설정 금지)**: **CRYPTO_GRADE_SIZING_ENABLED** · **CRYPTO_GRADE_SIZE_A_PLUS** · **CRYPTO_GRADE_SIZE_A** · **CRYPTO_GRADE_SIZE_B** · **CRYPTO_GRADE_SIZE_SCOUT**. `trade/entry/grade_sizing.py` + `tests/test_imp012_grade_sizing.py` 삭제, `tests/conftest.py` 의 `_disable_grade_sizing_in_tests` autouse fixture 삭제(소비 0이라 무의미), `config/trading_modes.py` 5개 프리셋에서 4키 제거 + docstring 정정, `tests/test_trading_modes.py` `_EXPECTED_KEYS` pin 제거, governance `DEFAULT_SYSTEM_ENV_VALUES`에서 CRYPTO_GRADE_SIZING_ENABLED 제거(E6 CONFLUENCE_BOOST 은퇴 패턴 동일).
- **유지(은퇴 아님)**: **grade 라벨 자체**(`trade/entry/grade.py` `classify_grade`) — 감사 표시·백테 allow_entry 관문에 여전히 사용(사이징 축만 폐기). **scout 캡** = `_SCOUT_SIZE_MULT=0.25`(executor 상수, env 아님 — 구 CRYPTO_GRADE_SIZE_SCOUT 계약 승계).

## 2026-07-12 — Wave 4 L-C: Kelly R-history orphan 스택 via-negativa 은퇴
> 배경 = E6(커밋 14c3215) 단일-Kelly 재설계로 `f=(rr·p̂−(1−p̂))/rr`(p̂=shrunk win_prior) 채택 후, Kelly W 승률 SSOT = `engine_health(build_learning_positions net-R)`(win_prior 와 동일 소스, 이원화 방지)로 수렴 → `trade_logger.get_pnl_r_history_by_signal`(모듈+인스턴스)·`_r_history_from_positions`·`get_pnl_r_history_status_by_signal` 및 그 위생 env 헬퍼(`_kelly_rhistory_*`)의 **프로덕션 소비 = 0** 확정(grep: 코드 호출부 0, 잔여는 설계-근거 주석뿐). dead R-history threading 정리.
- **은퇴(소비 코드 삭제됨 — 신규 설정 금지)**: **CRYPTO_KELLY_RHISTORY_HYGIENE_ENABLED** · **CRYPTO_KELLY_RHISTORY_LOOKBACK_DAYS** · **CRYPTO_KELLY_RHISTORY_MIN_TS** · **CRYPTO_KELLY_RHISTORY_REQUIRE_TRADE_STYLE**. `trade_logger` 의 R-history 스택 3함수 + 위생 env 헬퍼 4종 삭제, orphan 검증 테스트(kelly style-cell 6종·hygiene 클래스) 정리. `.env`/governance `DEFAULT_SYSTEM_ENV_VALUES` 미참조(=제거 불필요).
- **유지(은퇴 아님)**: **CRYPTO_EVOLVE_LOOKBACK_DAYS/CRYPTO_EVOLVE_MIN_TS**(self_evolution 이 `filter_positions_by_close_ts` 순수 SSOT 로 계속 소비 — window 로직은 단일 소스, env 결합만 소비자별). **CRYPTO_KELLY_MIN_SAMPLE**(win_prior/engine_health 표본 게이트 공유) · **CRYPTO_LEARNING_VENUE**(resolve_learning_venue, paper 학습 venue). **build_learning_positions/apply_fill_artifact_guard/reconstruct_positions**(engine_health·attribution·weekly_review·다수 스크립트 net-R SSOT — 유지).
- **소비 배선(추가)**: `CleanPosition` 에 **entry_trade_style**(opener.entry_trade_style 우선, 결측 시 trade_style 폴백=byte-identical 하위호환) + **entry_score**(opener.entry_score, `_int_or_none`: 0=미채점 보존 vs 키부재 None 구분) carry. by_style 셀 귀속의 승격-robust SSOT = entry_trade_style(close-레코드 승격 스타일 오귀속 제거). 실측 대조(data/ledger/trade_log.json 417 포지션): CleanPosition intra-divergence(entry_trade_style≠trade_style)=**0**(무태그 불변) · close-record trade_style 대비 발산 5 = 승격 재귀속 3(opener 태그 존재) + 데이터품질 2(opener 무태그·closer 태그, entry_trade_style 폴백으로 불변). env 신설 없음(순수 데이터클래스 carry).
