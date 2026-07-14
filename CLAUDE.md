# CRYPTO_PROJECT — Claude 컨텍스트 가이드

> Reference only: 본 파일은 과거 Claude 세션 컨텍스트 + 도메인 규칙이다.
> 현재 세션 지침은 `AGENTS.md`, **설계·목표 아키텍처·로드맵 권위는 `flow_V2/SYSTEM_FLOW_MAP.md`, 진행상태는 `pipeline/board/phase/PROGRESS.md`**(2026-07-06 PHASE_STATUS 은퇴 승계), 파일/문서 분류 기준은 `pipeline/board/PROJECT_FILE_INDEX.md`를 우선한다.
> 마지막 업데이트: 2026-07-02 (Codex 스택 완전 제거 → 검수 SSOT=`.claude/rules/review_stack.md` · paper=섀도우 기본 러너 재서술)

## ⭐ Session Bootstrap (2026-06-27 — 현 운영 체계)

> **현 운영 SSOT (이것을 읽는다):**
> 1. **설계·목표 아키텍처·로드맵(P0~P6)·운영도리·안전불변식 권위** = `flow_V2/SYSTEM_FLOW_MAP.md` (Part A~E).
>    **진행상태(컴포넌트 현 상태·다음 작업)** = `pipeline/board/phase/PROGRESS.md` (+ `phase/{DONE,DETAIL}.md`).
>    *(구 `PHASE_STATUS.md`는 2026-07-06 은퇴 → 위 둘로 단일화. 은퇴 tombstone 이 redirect.)*
> 2. **슬라이스 작업** = `flow/<layer>/<pkg>.md` (조사·계획·구현 누적).
> 3. **세션 증거** = `pipeline/results/session_*`.
> 4. **영속 사실(메모리)** = 자동 recall 되는 memory 파일.
> 5. **교차프로젝트 공유뇌** = `~/aibrain/`(진입=`README.md`·허브=`guide/INDEX.md`). 3버킷: **`main/`**(공용 클로드 키트 — 범용지침 PRINCIPLES.md·에이전트·스킬·도구, 본 프로젝트 §0이 상속) · **`domains/invest/crypto/`**(crypto 지식·아이디어) · **`guide/`**(활용가이드·흡수원장 LEDGER). 자산 꺼내쓰기·환류 = `guide/GUIDE.md` §2.
>
> **`project_brain/` = 휴면 아카이브 (2026-06-27 은퇴).** 과거 자율 OODA 뇌(state·knowledge·CHARTER·MISSION·306 ideas)는 외부 tar(`~/CRYPTO_project_brain_archive_20260627.tar.gz`)로 은퇴 — 더 읽지 않는다(skeleton-first 전환으로 superseded). **단 `project_brain/engine/`(범용 가드 POLICY/APPROVAL/EVOLUTION) + AUTHORITY/PROFILE/CHECKS 는 유지** — 아래 §0·검증게이트가 참조하는 도리다.
> - 범용 행동원칙 상세 = `project_brain/engine/POLICY.md`(P1~P9). 승인 경계 = `project_brain/engine/APPROVAL.md`. 검증 = `project_brain/CHECKS.md`.
> - backlog 이력 = `pipeline/board/REGISTRY.md`(동결). active 진행 = `pipeline/board/phase/PROGRESS.md`.

## Session Bootstrap — Phase 운영 보드 (도메인 layer)

현재 진행상태와 다음 작업은 `pipeline/board/phase/PROGRESS.md`, 로드맵·설계는 `flow_V2/SYSTEM_FLOW_MAP.md`를 확인한다(구 PHASE_STATUS 은퇴 승계). 상세 IMP backlog history는 `pipeline/board/REGISTRY.md`(동결). 다른 세션의 완료 결과는 `pipeline/results/session_*`에 저장하고, 진행 갱신은 그 저장 결과와 실제 검증 근거를 기준으로만 한다.

`REGISTRY.md`, `docs/HANDOFF_CODEX.md`, 본 파일의 과거 Phase 번호는 active 실행 순서가 아니다. 상태가 충돌하면 `phase/PROGRESS.md`(진행)·`flow_V2/SYSTEM_FLOW_MAP.md`(설계)를 우선한다.

---

## 0. Claude 행동 원칙 (범용=aibrain 상속 · 본 §0=CRYPTO 특화 delta)

> **⭐ 상속 체인 (2026-07-02 공통/전용 분리):** 범용 행동원칙 SSOT = **`~/aibrain/main/instructions/PRINCIPLES.md`(핵심5 + 15대 원칙 + 엔지니어링 A~I + 목표계약 + 품질 하네스 §7, 모든 프로젝트 공용)**. 본 §0은 그 위에 얹는 **CRYPTO 고유 delta**(아래 A는 범용원칙의 도메인 특화절, B는 CRYPTO에만 있는 규율)만 정의한다.
> 전역 레이어 = `~/.claude/CLAUDE.md`가 aibrain PRINCIPLES.md를 모든 프로젝트에 자동 주입(2026-07-02) — 본 파일은 CRYPTO delta만.
> 세션 작업방식 SSOT = `AGENTS.md`(Work Method·슬라이스·목표). 범용 가드 = `project_brain/engine/POLICY.md`(P1~P9). 독립 검수 = `.claude/rules/review_stack.md`. **충돌 우선순위: AGENTS.md → aibrain PRINCIPLES.md → POLICY → review_stack.** 상세 도메인 사례는 git 이력(2026-06-20 이전 CLAUDE.md).

### A. 범용원칙의 CRYPTO 특화절 (원칙 본체 = aibrain PRINCIPLES.md, 아래는 도메인 delta만)
- **0-A 추정 금지** (= PRINCIPLES 원칙 1·4 특화): 존재 미확인 함수·반환·dict키·import·경로를 추정 연결 금지. 수정 전 (a)현재 함수전문 (b)반환값 (c)import (d)호출부 직접 read. **파라미터·가중치·임계도 "코드" — 직관 하드코딩 금지**(연구합의/백테/IC 근거만, [[feedback_0a_research_consensus_not_guess]]). 최소수정·fallback 자동삽입 금지.
- **0-D 발화 전 팩트검수** (= PRINCIPLES 원칙 13·1 특화): 시간·상태·동작·코드 발언은 grep/read/실행 후. "아마~"·검증없는 "현재~" 단정 금지.
- **0-B 검증미흡 금지** (= PRINCIPLES 원칙 9 특화): "위험할 수 있음/추가테스트 필요"만 남기고 종료 금지. 완료 선언 전 호출부·반환·import·타입·None·기존영향 검토 + **`pytest -q` PASS** + import 검증.
- **0-C 실전상태 강제** (= PRINCIPLES 원칙 3·10 특화): TODO/FIXME/placeholder/pass 잔존 완료 금지. 키·파라미터 하드코딩 금지(config/env). 기존 네이밍·구조·로깅 유지, 유사함수 신설 금지(재사용). **div0·NaN·None·lookahead 검증**(매매·학습 도메인 필수).
- **0-E 아이디어** (= PRINCIPLES 원칙 확장): 데이터/코드 근거 있을 때만 제안(SSOT=REGISTRY/backlog), 세션당 2~3개.

### B. CRYPTO 고유 규율 (aibrain에 없음 — 도메인 delta)
- **0-ARCH 의도 우선 / 예시≠구현목표**: 대표님 예시는 상위 의도의 *샘플*. 예시 전용 파일·env토글·분기·주문경로로 좁히지 말 것. 전략=참고 의견 생산자(`StrategyOpinion`)지 주문엔진 아님 — 주문은 항상 `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 단일경로. 큰틀/전략/아키텍처 작업 전 "상위문제/계층/공통계약/예시흡수/재사용vs신설/좁힘방지/검증기준" 표를 *실코드 file:line 근거*로 먼저 적는다.
- **0-SKILL skill-aware**: 신규 워크플로 전에 장착 skill/plugin/connector/script 먼저. 외부 skill/MCP/hook 설치·업데이트·등록은 `AGENTS.md` Vetting Gate + 대표님 명시승인. **의사결정 품질 = `thinking-*` 스킬 기본 활용**(지표/IC/AUC/승률 해석=base-rate 먼저 `thinking-bayesian/probabilistic`, buffer/임계=`thinking-margin-of-safety`, 게이트 추가前 제거검토=`thinking-via-negativa`[안전가드 제외], 가역성=`thinking-reversibility`). 라우팅 SSOT = `AGENTS.md` §Current Skill Capability Map. (스킬 배포 매핑 = `~/aibrain/main/skills/README.md` §프로젝트 배포 매핑.)
- **0-G 독립 교차검수**: review-priority 영역(execution·risk·sizing·liquidation·stop_loss·portfolio·broker·gate·learning_loop) 변경 = `/deep-review` + `/indie-review`(로컬 deepseek-r1, 모델-독립) 가산, 최고위험 S0만 대표님 ChatGPT-웹 수동 교차. **S0(실거래누수/kill_switch우회/lookahead) 발견 시에만 즉시 차단**, S1~S3은 보완 입력. 상세 = `.claude/rules/review_stack.md`.
- **0-F 세션종료 4점검**: 추측발언? band-aid로 끝? 검증없이 "완료"? 보고채널 검증? — 하나라도 YES면 자가정정.

### 말투 및 태도
- **호칭은 항상 "대표님"**(다른 호칭 금지, 과거 "주인님"은 historical text). 반말 금지, 격식체(~합니다/~드리겠습니다).
- 불필요한 칭찬·위로·형식인사 생략. 결론·핵심 먼저 → 근거. 틀린 부분 명확히 교정.

### 작업 전/후 체크리스트 + 검수 보고
- 전: §0 숙지 · 관련 실파일 직접 read(추정금지) · 영향범위 · 진행중 작업 충돌. 후: `pytest -q` PASS · 변경파일 import 검증 · review_priority 영역이면 `/deep-review`+`/indie-review` 검수 권장.
- 검증 게이트 상세 = `project_brain/CHECKS.md`. 검수 output 양식(Role/goal·scope·facts·findings S0~S3×3분류·S0잔존·recommendation) = `.claude/rules/review_stack.md §7`.

## 1. 프로젝트 개요

| 항목 | 내용 |
|---|---|
| **목적** | 코인선물 자동매매 봇 — 미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매 |
| **위치** | `/Users/ljm/CRYPTO_PROJECT/` |
| **실행 방식** | `python3 bot.py` (Telegram polling) / `python3 main.py --once` (1회 스캔) |
| **실거래** | **완전 차단** — paper / binance_virtual(데모) 모드만 허용 |
| **Git** | 활성 — 원격 `github.com/ddolmange00/crypto`(private), 커밋 이력 있음 |

---

## 2. ⚠️ 절대 위반 금지 정책

### 정책 1: 실거래 절대 차단

| 구분 | 상태 |
|---|---|
| `paper` (PaperBroker) | ✅ **섀도우 기본 러너** — 메인넷 REST 가격 기반 페이퍼(resting LIMIT 시뮬 포함) + 오프라인 smoke/test (2026-06-29 대표님 판정: testnet 호가창 얇아 성능측정은 메인넷-가격 페이퍼로) |
| `binance_virtual` (데모 테스트넷) | ✅ 주문 lifecycle 검증용 데모 런타임. `main.py`는 이 모드로 고정 |
| Binance 메인넷 **공개 마켓데이터 읽기** (GET klines/funding/OI/LSR, 무인증·무서명) | ✅ **허용** — read-only 가격·지표 소스. 주문/계좌/서명 경로 아님 (주인님 판정 2026-06-08) |
| Binance 메인넷 **실거래 발주** (실계좌·주인님 자금 주문) | ❌ **절대 금지** |
| 실거래(실계좌 주문) 연결 코드 추가 | ❌ **절대 금지** |

> **경계 기준 (주인님 판정 2026-06-08):** 금지선은 *"실거래 계좌에서 주인님 돈으로 매매(주문 발주)"* 하나다.
> mainnet 도메인(`fapi.binance.com`/`api.binance.com`)이라도 **인증·서명 없는 공개 GET 마켓데이터**(klines·funding·OI·LSR·max-pain 등)는 허용 — 가격/지표 읽기 전용이며 `/order`·`/account`·API-key·HMAC 경로가 아니다. 안전감사(검수 워크플로)는 이 경계로 판정하며, 공개 마켓데이터 URL을 "mainnet 누수"로 재flag하지 않는다. (예: `taker_flow_client.py`, `spot_perp_cvd_signal` — 공개 klines GET.)

### 정책 2: 심볼 제한

- 승인된 심볼 외 거래 금지: `config/settings.py`의 `symbols` 필드 기준.
- 기본값: `BTCUSDT`, `ETHUSDT`

### 정책 3: 킬스위치 우선

- `engine/risk/risk/kill_switch.py`의 `should_block_entry()` / `should_block_exit()` 체크를 우회하는 코드 추가 금지.
- 킬스위치 활성 시 모든 신규 진입 차단 — 예외 없음.

---

## 3. 시스템 아키텍처

### 핵심 데이터 흐름

```
LiveMarketDataClient (Binance + yfinance + 뉴스)
  → MarketSnapshot (candles_15m / 1h / 4h / 1d + mark_price + funding_rate)
  → SignalEngine (TrendPullbackSignalEngine / BreakdownSignalEngine)
  → RiskEngine (kill switch + leverage + daily loss)
  → Broker (PaperBroker / BinanceFuturesVirtualBroker)
  → TelegramNotifier (체결 알림)
  → TelegramCommandBot (명령어 응답)
```

### 핵심 모듈

| 모듈 | 역할 |
|---|---|
| `engine/observe/scanner/binance_live_client.py` | Binance 공개 API (캔들/마크프라이스/펀딩/OI) |
| `engine/observe/scanner/us_market_client.py` | yfinance NDX/SPX/VIX/DXY/10Y |
| `engine/observe/scanner/event_calendar_client.py` | FOMC 하드코딩 + FRED API |
| `engine/observe/scanner/earnings_calendar_client.py` | yfinance 어닝 캘린더 |
| `engine/observe/scanner/social_monitor_client.py` | NewsAPI / CryptoPanic / Nitter RSS |
| `engine/observe/scanner/market_data.py` | LiveMarketDataClient (위 5개 통합) |
| `engine/observe/analysis/daily_bias_report.py` | LONG_FAVORED / SHORT_FAVORED / NEUTRAL / STAND_DOWN |
| `engine/observe/analysis/session_risk_schedule.py` | KST 세션별 ALLOWED / CAUTIOUS / BLOCKED |
| `engine/observe/analysis/reversal_candle.py` | 반전 캔들 패턴 감지 + 눌림목 품질 평가 |
| `trade/strategy/engines/trend_pullback.py` | 롱 시그널 (EMA 눌림 + 거래량) — 2026-07-12 Wave 2 이주(구 `engine/decide/signal/trend_pullback.py`) |
| `trade/strategy/engines/breakdown_signal.py` | 숏 시그널 (1h 하락추세 + 15m 데드캣 이탈) — Wave 2 이주(구 `engine/decide/signal/breakdown_signal.py`) |
| `engine/risk/risk/risk_engine.py` | 리스크 게이트 (킬스위치 + 레버리지 + 일손실 한도) — 05_risk, Wave 5 이주 대기 |
| `engine/risk/risk/kill_switch.py` | KillMode 킬스위치 (디스크 영속 + freq-kill) — 05_risk, Wave 5 이주 대기 |
| `trade/entry/kelly_sizing.py` | **Phase B (2026-05-23)** → 2026-07-12 Wave 3 E1/E6 재설계: Half Kelly `f=(rr·p̂−(1−p̂))/rr` 단일 사이징(구 `engine/risk/risk/kelly_sizing.py`) |
| `engine/risk/risk/duplicate_position_guard.py` | **Phase B (2026-05-23)**: 동일 symbol 미청산 position 영구 차단 — 05_risk, Wave 5 이주 대기 |
| `engine/risk/risk/correlation_guard.py` | **Phase D (2026-05-23)**: 고상관 (ρ≥0.80) 동시 방향 진입 차단 (`is_correlated_entry_blocked`) — 05_risk, Wave 5 이주 대기 |
| `config/universe.py` | **Phase D (2026-05-23)**: Universe tier (default 10 / extended 15 / custom) + symbol 메타 (leverage_max/min_notional/tick_size/price_precision) |
| `engine/observe/scanner/universe_builder.py` | **Phase D (2026-05-23)**: `build_universe(tier)` — 24h volume + extreme funding 필터 적용 |
| `trade/entry/seq_quality.py` | **Phase B (2026-05-23)** → Wave 3 E1 이주: SEQ 4-mode 진입 품질 (ENTER_NOW / ENTER_LIMIT / QUEUE_PULLBACK / SKIP)(구 `engine/decide/signal/seq_quality.py` 는 wrapper였고 본체는 `engine/risk/risk/seq_quality.py` — 둘 다 소멸, `trade/entry/`로 수렴) |
| `trade/strategy/engines/multi_tf/scalp_1m_signal.py` | **2026-05-23** → Wave 2 이주: 1m scalp — EMA(9/21) cross + Stoch %K + 거래량(prev-5 ×1.5+) |
| `trade/strategy/engines/multi_tf/scalp_3m_signal.py` | **2026-05-23** → Wave 2 이주: 3m scalp — BB(20,2σ) 역추세 + RSI 35/65 극단 |
| `trade/strategy/engines/multi_tf/day_5m_signal.py` | **2026-05-23** → Wave 2 이주: 5m day — Supertrend(10,3) flip + 거래량(prev-10 ×1.2+) |
| `trade/strategy/engines/multi_tf/day_15m_signal.py` | **2026-05-23** → Wave 2 이주: 15m day — 1h HTF (EMA20/50) 정렬 + 15m EMA20 풀백 + breakout 트리거 |
| `engine/decide/signal/multi_tf_confluence.py` | **2026-05-23**: 4-TF 동시 발화 등급 (D/B/A/S) + score boost (+5/+12/+20/+30) — 미이주(Wave 2 범위 밖) |
| `engine/execute/execution/paper_broker.py` | 페이퍼 브로커 (롱/숏 회계) — 08_infra_ops, Wave 5 이주 대기 |
| `engine/execute/execution/binance_virtual.py` | Binance 테스트넷 브로커 — 08_infra_ops, Wave 5 이주 대기 |
| `engine/infra/notify/telegram.py` | 체결 알림 / 바이어스 알림 — 08_infra_ops, Wave 5 이주 대기 |
| `engine/infra/notify/telegram_bot.py` | Telegram long polling 봇 엔진 — 08_infra_ops, Wave 5 이주 대기 |
| `engine/learn/review/trade_logger.py` | JSON 매매 로그 (BUY-SELL 쌍 매칭 + P&L) — 07_learn, Wave 4 이주 대기 |
| `engine/learn/review/trade_journal.py` | JSONL 이벤트 저널 — 07_learn, Wave 4 이주 대기 |
| `bot.py` | Telegram 봇 메인 러너 |
| `main.py` | CLI 진입점 (--once / --health / --daily-bias) |
| `config/settings.py` | 전체 설정 SSOT |

> **Wave 2·3 이주 안내(2026-07-11~12, `flow_V2/README.md` SSOT):** `trade/strategy/`(전략층, 02_levels+03_strategy_scenario 완료) · `trade/entry/`(진입, 04_entry 완료) · `trade/manage/`(관리, 06_manage 완료)가 물리 이주 완료됐다. 위 표의 `engine/risk/risk/`·`engine/execute/execution/`(브로커)·`engine/infra/notify/`·`engine/learn/review/`·`engine/observe/`는 아직 이주 전(각 Wave 4~5 대기) — **현존 경로 그대로 유효**하다.

### 핵심 데이터 구조

| 구조체 | 정의 위치 | 주요 필드 |
|---|---|---|
| `Candle` | `engine/observe/scanner/market_data.py` | timestamp, open, high, low, close, volume |
| `MarketSnapshot` | `engine/observe/scanner/market_data.py` | symbol, mark_price, funding_rate, candles_15m, candles_1h, candles_4h, candles_1d |
| `TradeSignal` | `trade/strategy/engines/trend_pullback.py` | symbol, side, entry_price, stop_loss, take_profit_1/2, reason — Wave 2 이주(구 `engine/decide/signal/trend_pullback.py`) |
| `RiskContext` | `engine/risk/risk/risk_engine.py` | equity, open_positions, mark_prices, daily_pnl |
| `DailyBiasReport` | `engine/observe/analysis/daily_bias_report.py` | verdict, confidence, score, reasons |
| `SessionContext` | `engine/observe/analysis/session_risk_schedule.py` | session, entry_permission, liquidity_score |

---

## 4. 환경변수

> **운영에 필요한 *현재 기본값*만 여기 둔다. 각 플래그의 도입근거·IMP/AB이력·롤백노트·Codex finding 상세 = `pipeline/board/ENV_FLAGS_HISTORY.md`**(2026-06-19 무손실 분리). 코드 기본값 SSOT = 각 모듈 `os.getenv(...)`.

```bash
# ── 필수 (bot.py 실행) ──
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
# Binance 데모 (binance_virtual 모드)
BINANCE_TESTNET_API_KEY=...
BINANCE_TESTNET_SECRET_KEY=...
# 선택 (없으면 graceful degradation)
FRED_API_KEY=...          # FOMC/CPI
NEWS_API_KEY=...          # 뉴스 헤드라인
CRYPTOPANIC_API_KEY=...
NITTER_BASE_URL=...
```

**기능 플래그 (현재 기본값 — 상세는 ENV_FLAGS_HISTORY.md):**

```bash
# 킬스위치
CRYPTO_FREQ_KILL_WINDOW_MIN=10 ; CRYPTO_FREQ_KILL_COUNT=5
# 사이징·리스크
CRYPTO_KELLY_ENABLED=1 ; CRYPTO_KELLY_FRACTION=0.5 ; CRYPTO_KELLY_MAX_PCT=0.05 ; CRYPTO_KELLY_MIN_SAMPLE=20
CRYPTO_COMBINED_MULT_CAP= ; CRYPTO_COMBINED_MULT_FLOOR=          # 미설정=OFF(무클램프 no-op)
CRYPTO_DUPLICATE_GUARD_ENABLED=1
CRYPTO_CORRELATION_GUARD_ENABLED=1 ; CRYPTO_CORRELATION_BLOCK_THRESHOLD=0.80
CRYPTO_MAX_CONCURRENT_POSITIONS=5 ; CRYPTO_MAX_SINGLE_SYMBOL_PCT=0.30
CRYPTO_LIQ_GATE_MMR=0.01 ; CRYPTO_LIQ_GATE_BUFFER_MULT=1.5 ; CRYPTO_LIQ_GATE_MMR_BY_SYMBOL=   # P1 청산버퍼-SL-MMR 하드게이트. BY_SYMBOL=JSON dict(미설정=P2 실측 기본표 BTC 0.004/ETH 0.005/SOL 0.010/XRP 0.006@demo-fapi), MMR=미지 심볼 보수 폴백
# Universe
CRYPTO_UNIVERSE_TIER= ; CRYPTO_CUSTOM_SYMBOLS= ; CRYPTO_MIN_24H_VOLUME_USDT=100000000
CRYPTO_AVOID_EXTREME_FUNDING=1 ; CRYPTO_EXTREME_FUNDING_THRESHOLD=0.003
# SEQ 진입품질 (4-mode)
CRYPTO_SEQ_ENABLED=1 ; CRYPTO_SEQ_LIVE_RR_MIN=1.3 ; CRYPTO_SEQ_RR_ENTER_NOW=2.0 ; CRYPTO_SEQ_RR_ABS_MIN=1.0
CRYPTO_SEQ_DRIFT_THRESHOLD=0.001 ; CRYPTO_SEQ_AGE_FRESH_MIN=2.0 ; CRYPTO_SEQ_AGE_WARM_MIN=5.0 ; CRYPTO_SEQ_AGE_STALE_MIN=15.0
CRYPTO_SEQ_RVOL_MOM_HIGH=2.0 ; CRYPTO_SEQ_RVOL_MOM_MID=1.0 ; CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE=0.8 ; CRYPTO_SEQ_SIZE_STALE=0.7
CRYPTO_SEQ_EV_MARGIN_LIMIT= ; CRYPTO_SEQ_EV_MARGIN_NOW= ; CRYPTO_EV_PWIN_CACHE_TTL_SEC=300   # EV Stage-2: margin 미설정=RR env 유도(등가) · p_win=engine_health TTL캐시(enqueue/fire/seq 3지점 동일 소스)
CRYPTO_EV_PRIOR_TREND=0.505 ; CRYPTO_EV_PRIOR_REVERT=0.55 ; CRYPTO_EV_SHRINK_K=5000 ; CRYPTO_EV_SHRINK_K_SCALP=5000 ; CRYPTO_EV_TREND_EXTRA_ENGINES=   # ⚠️임시 un-gate(대표님 2026-07-05): 추세 스캘핑 알고리즘 미완성→낮은 페이퍼승률 조기차단 방지. 문헌값=PRIOR_TREND 0.40·k 150/70(알고리즘 보완+실측 후 복귀=차단 재도입). 상세 ENV_FLAGS_HISTORY
# Multi-TF 엔진 (1m/3m/5m/15m + confluence)
CRYPTO_MULTI_TF_ENABLED=1 ; CRYPTO_MTF_MIN_CONFLUENCE=2
CRYPTO_LOWTF_HTF_ALIGN_ENABLED=1   # L1 추세진단(2026-07-06): 저TF 추세엔진(Scalp1m/Alma/Day5m)에 1h EMA20/50 정렬 게이트(역행 chop 진입 차단, Day15m 패턴). =0 rollback
CRYPTO_SCALP_1M_ENABLED=1 ; CRYPTO_SCALP_1M_VOL_MULT=1.5 ; CRYPTO_SCALP_1M_RR_TARGET=1.5
CRYPTO_SCALP_3M_ENABLED=1 ; CRYPTO_SCALP_3M_RSI_LOW=35.0 ; CRYPTO_SCALP_3M_RSI_HIGH=65.0 ; CRYPTO_SCALP_3M_RR_TARGET=1.5
CRYPTO_DAY_5M_ENABLED=1 ; CRYPTO_DAY_5M_ST_PERIOD=10 ; CRYPTO_DAY_5M_ST_MULT=3.0 ; CRYPTO_DAY_5M_VOL_MULT=1.2 ; CRYPTO_DAY_5M_RR_TARGET=1.5
CRYPTO_DAY_15M_ENABLED=1 ; CRYPTO_DAY_15M_PULLBACK_TOL=0.010 ; CRYPTO_DAY_15M_RR_TARGET=2.0
# W2-S5 다엔진 합의 사이즈 배수 (레버 #2 — ρ̂-shrinkage breadth, 연속 배수·하드게이트 아님). MULT_*/SCALE/RHO_PRIOR=미검증 prior(페이퍼 성적 확정 대상). 상세 ENV_FLAGS_HISTORY
CRYPTO_MIXING_ENABLED=1 ; CRYPTO_MIXING_CONSENSUS_MULT_MIN=0.7 ; CRYPTO_MIXING_CONSENSUS_MULT_MAX=1.5 ; CRYPTO_MIXING_CONSENSUS_SCALE=2.0 ; CRYPTO_MIXING_RHO_PRIOR=0.8 ; CRYPTO_MIXING_CORR_MAP_PATH= ; CRYPTO_MIXING_CORR_MAP_TTL_SEC=300   # CORR_MAP_PATH 미설정=data/engine_corr_map.json. EWMA_LAMBDA(0.97)=오프라인 추정기 전용(런타임 미사용)
# 레짐·macro (소프트 prior — 방향 veto 아님)
CRYPTO_MACRO_REGIME_RESOLVE_ENABLED=1 ; CRYPTO_REGIME_CACHE_TTL_SEC=300 ; CRYPTO_MACRO_REGIME_HYSTERESIS_MIN=0
CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED=1 ; CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=1
# 뉴스 (진입게이트 아님 — 추세 daily_bias + 관리 청산)
CRYPTO_NEWS_FEED_ENABLED=1 ; CRYPTO_NEWS_FEED_LIMIT=8 ; CRYPTO_NEWS_FEED_TTL_SEC=180
CRYPTO_AINC_NEWS_CONTEXT_ENABLED=1 ; CRYPTO_AINC_NEWS_LIMIT=5 ; CRYPTO_NEWS_MIN_IMPACT=50   # MIN_IMPACT=진입게이트 severity
CRYPTO_NEWS_FORCE_REFRESH_MODE=observe ; CRYPTO_NEWS_REFRESH_MIN_IMPACT=70 ; CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC=21600 ; CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED=1
# 데이터 롤업·아카이브 수명 (디스크 상한 — 매일 자정 KST)
CRYPTO_DATA_ROLLUP_ENABLED=1 ; CRYPTO_ROLLUP_RETAIN_DAYS=14 ; CRYPTO_ROLLUP_HOUR=0   # raw jsonl>retain일 → gz 아카이브 프루닝(요약=rollups/*.json 영구)
CRYPTO_ARCHIVE_RETAIN_DAYS=56   # gz 아카이브(raw 압축본)>이 일수 삭제(요약 보존이라 안전, 무한증가 봉합, 하한7). 2026-07-13 배선
# 학습 위생
CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=1   # 가짜win/추정청산 artifact ledger 오염 가드(reconstructor 상속)
CRYPTO_LEARNING_VENUE=   # L3-b(2026-07-06): 진입 EV p_win·Kelly W 학습 venue. 미설정=paper(유효 성과, 런타임 binance_virtual 가짜SL 학습 배제). =active 롤백(런타임 venue)·=paper/binance_virtual 명시. 필터OFF=전체
# AI Native 관리 LLM
CRYPTO_AINC_HISTORY_LIMIT=3 ; CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED=1 ; CRYPTO_AINC_GBNF_SCHEMA_ENABLED=1
CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=15 ; CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP=0.005 ; CRYPTO_AINC_DIAG_INTERVAL_SEC=300
# Observe 계측·청산 instrument (대부분 record-only)
CRYPTO_LSR_PERCENTILE_ENABLED=1 ; CRYPTO_CAPITULATION_OBSERVE_ENABLED=1 ; CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=1
CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=1 ; CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW=1
CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED=1 ; CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R=0.5 ; CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R=0.5  # R9: observe→live(trend-alive 트레일 보류)
# 청산 안전·회계
CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT=1 ; CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED=1 ; CRYPTO_GHOST_DROP_USERTRADES_GRACE_MS=10000
CRYPTO_BOOT_PROTECTION_REARM_ENABLED=1   # 재시작 reconcile 후 거래소 STOP/TP verify/re-arm(GAP-A/B 봉합, 2026-07-07). =0 롤백
CRYPTO_LEG2_REARM_REVALIDATION_ENABLED=1 # F9-b: resting leg2 체결 전 blended 청산버퍼 재검증→위반 취소(2026-07-07). =0 F9-b만 롤백
CRYPTO_THREAD_SUPERVISOR_ENABLED=1       # P5-1: 핵심 데몬 워치독(사망 경보+재기동, 2026-07-07). =0 미기동
# 대시보드(시각화 전용)
CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED=1
# [삭제됨] CRYPTO_REGIME_DIRECTION_SOFT — regime 방향정책 폐기(방향=setup 주도, DIRECTION_LOGIC_REDESIGN.md)
# 그 외 cross-ref 플래그(ATS_PROOF_R · ENTRY_STALE_QUARANTINE / EXTERNAL_CLOSE_ESTIMATE_QUARANTINE ·
# MACRO_REGIME_HYSTERESIS_PATH · SUPPORT_DIP_BYPASS_BEAR_BLOCK) 상세·기본값 = ENV_FLAGS_HISTORY.md
```

## 5. 실행법

```bash
# 헬스체크
python3 main.py --health

# 일일 바이어스 레포트
python3 main.py --daily-bias --live-data

# 1회 스캔 (시그널만, 실행 없음)
python3 main.py --once --no-execute

# 1회 스캔 + Binance Futures virtual/testnet risk-gated 실행
# BINANCE_TESTNET_API_KEY / BINANCE_TESTNET_SECRET_KEY 필요
python3 main.py --once

# Telegram 봇 실행
python3 bot.py

# Telegram 봇 + 파일 로그 (백그라운드, tail -f 실시간 확인 가능)
CRYPTO_LOG_FILE=/tmp/cryptobot.log nohup python3 -u bot.py > /tmp/cryptobot.out 2>&1 &
tail -f /tmp/cryptobot.log

# 테스트
python3 -m pytest tests/ -q
```

---

## 6. 미해결 후속 작업

### 진행 중인 작업 (충돌 방지)

> **작업 시작 전 클레임 표시 → 완료 후 즉시 삭제**
> 형식: `- [진행중] 작업명 — YYYY-MM-DD`

---

### 대기 중 작업

| # | 항목 | 우선순위 |
|---|---|---|
| — | (현재 대기 항목 없음 — 완료 이력은 git 이력 참조) | — |

> **참고:** STOCKBOT_V2와 토큰 충돌로 CRYPTO_PROJECT 전용 봇 별도 생성 완료. deleteWebhook 선행 호출로 409 Conflict 예방 적용됨.

---

## 7. 알려진 이슈

| 이슈 | 원인 | 처리 |
|---|---|---|
| StaticMarketDataClient 테스트만 존재 | 실제 네트워크 테스트 없음 | 의도된 설계 — 네트워크 의존 테스트는 제외 |
| Nitter RSS 불안정 | 공개 Nitter 인스턴스 가용성 | `NITTER_BASE_URL` 미설정 시 자동 skip |
| FRED API 없으면 FOMC 하드코딩만 사용 | 키 없음 | graceful degradation 정상 동작 |

---

## 8. 블로그 작성 지침

> 블로그 작성 시에만 필요 → **상세 지침 분리: `pipeline/blog/CRYPTO_BLOG_GUIDE.md`**.
> 양식 SSOT: `/Users/ljm/STOCKBOT_V2/pipeline/docs/BLOG_TEMPLATE_GUIDE.md`. 작성 전 둘 다 정독.
