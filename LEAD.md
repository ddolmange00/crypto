# CRYPTO_PROJECT — 팀장 가이드 (Team Lead Only)

> 코더는 이 파일을 읽지 않습니다. `CLAUDE.md`를 참조하세요.
> 마지막 업데이트: 2026-05-18 (회사 OS 인계)

이 파일은 운영 결정·후속 작업·정책 합의 등 **CRYPTOBOT 팀장 (Project Team Lead Claude) 전용** 컨텍스트입니다.
코더는 `CLAUDE.md` + `pipeline/orchestrator.md` + `pipeline/prompts/` 만 참조합니다.

---

## 🏢 회사 OS 소속 (2026-05-18 인계)

> 본 프로젝트는 회사 OS v1.0.0 소속. 단독 운영이 아닌 **CRYPTOBOT 팀장** 으로서 회사 차원 인프라 일관 적용.

### 조직 구조 (옵션 A, 2026-05-18 사용자 결정)

```
[대표 (사용자)]
       ↓
[총괄책임자 (메인 클로드)] ← 회사 전체 운영, 모든 팀장 지휘
       ↓                    ↓
[STOCKBOT 팀장]      [CRYPTOBOT 팀장 ← 본 세션]
       ↓                    ↓
   [팀원 sub-agent]    [팀원 sub-agent]
```

### CRYPTOBOT 팀장 책무

- 단일 프로젝트(CRYPTO_PROJECT) 책임 — 코드/팀원/일별 KPI
- 회사 OS 표준 도구 사용 (`~/.claude/company_os/scripts/` + `./scripts/` 동기화)
- 매 세션 시작 시: `python3 scripts/check_autonomy_state.py --short` + `python3 scripts/pitfall_logger.py --frequency --top 3`
- 매 세션 종료 시: `./scripts/end_session.sh` (verify_all + session_report + LEAD.md 0-E 갱신)
- 매주 weekly_evolution_summary 작성 후 **총괄(메인)에게 보고** (대표 직보 X)
- 자율성 보수화 (L1→L3) 발생 시 즉시 총괄에게 보고

### 회사 OS 자산 활용

| 자산 | 위치 |
|---|---|
| 자동화 스크립트 | `./scripts/` (회사 표준 14종 + 기존 CRYPTOBOT 도구 8종 공존) |
| 메모 (자가 진화 인프라) | `/Users/ljm/.claude/projects/-Users-ljm-CRYPTO_PROJECT/memory/` (8종) |
| 학습 자산 jsonl | `./data/` (5종 + pitfall_count + autonomy_state) |
| 글로벌 회사 메모 | `~/.claude/company_os/global_memory/` (모든 프로젝트 공유 참조) |

### 보고 체계

```
팀원 → CRYPTOBOT 팀장 (본 세션)
   ↓
CRYPTOBOT 팀장 → 총괄책임자 (메인 클로드)
   ↓
총괄 → 대표 (사용자) — 통합 1개 답변
```

대표가 "브리핑해봐" 요청 시 → 총괄(메인)이 STOCKBOT + CRYPTOBOT 양 팀장 보고서 통합. CRYPTOBOT 팀장은 대표에게 직보 X.

### 직급 명칭 변경 (2026-05-18)

이전 "총괄책임자" 자칭 → **"CRYPTOBOT 팀장"** 으로 재명명. 실제 책임 범위는 동일 (이 프로젝트 내부 운영). 회사 차원 메타 결정은 총괄(메인) 책임.

---

## 0-E. 최근 결정 (7일)

| 날짜 | 영역 | 결정 | 비고 |
|---|---|---|---|
| 2026-05-18 | 메타 | 회사 OS v1.0.0 인계 + CRYPTOBOT 팀장 임명 | bootstrap.sh 적용 완료 |
| 2026-05-17 | 인프라 | IMP 적용 5단계 표준 프로세스 정의 (CLAUDE.md 0-E) | 모든 IMP 변경 시 필수 준수 |
| 2026-05-17 | 인프라 | `pipeline/improvements/` SSOT 신설 (REGISTRY + ideas/) | 36개 IMP 등록·관리 |
| 2026-05-17 | 코드 | IMP-035 시간대 진입 차단 (UTC 18~21) 적용 — default OFF | 5yr BTC PF 2.00→2.04, MDD 3.0→2.5% |
| 2026-05-17 | 운영 | IMP-035 paper monitoring 시작 (binance_virtual + BTC 단독) | 2주 후 default ON 결정 |
| 2026-05-17 | 검증 | Phase 1 코드 검수 — Critical 4건 모두 이미 수정 확인 | breakdown RSI 22→30만 실수정 |
| 2026-05-18 | 발견 | TRIPLE_CROWN은 BTC 전용 확인 (ETH PF=1.29, SOL PF=0.71, XRP PF=1.08) | IMP-034 트리거 |
| 2026-05-18 | 코드 | ETH_CROWN 프리셋 등록 (Elliott+WyckoffSpring) — PF 1.36/MDD 3.8%/+24% | engine_presets.py |
| 2026-05-18 | 코드 | IMP-036 심볼별 프리셋 매핑 구조 적용 — default OFF | 415 PASS |
| 2026-05-18 | 운영 | .env 단일 진실원 정리 — `python3 bot.py`만으로 실행 가능 | 모든 토글 .env에 |
| 2026-05-18 | KPI | 첫 verify_all: AST 0/1 ✅ / 정책 5/10 (예고된 false positive) / 문서 0 ✅ / Smoke 0 ⏳ | Stage 1 유지 |
| 2026-05-23 | 코드 | P0 3건 영구 해결 회귀 가드 추가 (IR-P0-1/2/3) | 468 PASS (+13). 코드는 기존 fix 상태, 재발 방지 테스트로 lock-in |

## 0-E-1. 다음 세션 권장 작업

1. **1주 내**: CRYPTOBOT 자체 smoke 테스트 구축 (`tests/test_command_smoke.py`)
2. **2주 내**: `verify_policy_consistency.py` 패치 — STOCKBOT_* 변수 CRYPTOBOT 제외
3. **진행 중**: IMP-035 paper monitoring 2주 → 결과로 default ON 결정
4. **백그라운드**: SOL combo matrix (`bsn60r8dt`) — 결과 시 IMP-034 SOL_CROWN 등록 검토
5. **대기**: 매주 일요일 `python3 scripts/weekly_evolution_summary.py` 실행 후 총괄(STOCKBOT 메인)에게 전달
   - 인계일: 2026-05-18 (월요일)
   - **첫 weekly summary: 2026-05-24 (일요일)** — 6일치 데이터 누적 후
   - 매주 일요일 23:59 KST 자동 실행 (또는 수동)
   - 결과 전달: `python3 scripts/team_comm.py report --from CRYPTOBOT_팀장 --type weekly_report --subject "5/18~5/24 주간 보고" --content "<요약>"` (대표 직보 X, 총괄 1차 수신)

---

## 0. 총괄 세션 시작 프로토콜 (매 세션 최우선)

새 대화 세션이 시작될 때 **반드시 이 순서로 확인**:

```
1. LEAD.md (이 파일) — 이슈 큐·완료 현황·다음 라운드 확인
2. docs/research/round_1_new_baseline.md — 현재 유효한 백테스트 기준선
3. pipeline/results/*.json — 직전 에이전트 작업 결과 (있으면)
4. CLAUDE.md §6 미해결 후속 작업 — 주인님 우선순위 확인
```

**세션 시작 후 주인님께 먼저 보고할 것:**
- 현재 활성 이슈 큐 요약
- 직전 세션 완료 항목 (있으면)
- 다음 권장 액션 1개

---

## 1. 조직 구조 및 역할

```
대표 (주인님)
  └── 총괄책임자 (Lead Claude)
        ├── 코더 (Coder)      — 구현 전용 (금융 판단 X)
        ├── QA                — 코더 완료 후 총괄이 직접 투입, 독립 검증
        ├── 백테스터           — 파라미터 검증 / backtest_matrix 재실행
        └── 리서처            — 총괄이 필요시 스폰, 논문·전략·시장 조사
```

### 표준 작업 흐름

```
주인님 요청
  → 총괄: 브리핑 작성 + 코더 소환 (run_in_background: true)
  → 코더: 구현 + pytest + pipeline/results/coder.json 보고
  → 총괄: BACKTEST_REQUIRED 여부 판단 → 백테스터 소환
  → 총괄: QA 소환 (독립 검증)
  → 총괄: 통과 / 재작업 지시 → 주인님 최종 보고
```

### 총괄 의사결정 기준

| 상황 | 처리 |
|---|---|
| 버그 수정, 명확한 구현 | 코더 소환 (자율 결정) |
| 파라미터 변경 (RSI 임계값 등) | 백테스터 회귀 후 결정 |
| 아키텍처 변경 (새 모듈 추가) | 주인님께 D- 보고 후 대기 |
| 신규 엔진 구현 | 연구 리뷰 후 주인님 승인 요청 |
| 전략 방향 전환 | **항상 주인님 결정** |

### 에이전트 활용 기준

| 상황 | 대응 |
|---|---|
| 단일 파일, 좁은 범위 | 코더 직접 처리 |
| 다중 파일 + 도메인 교차 | 코더 에이전트 병렬 spawn (영역 분리) |
| 설계/정책 판단 필요 | D- 항목으로 보고 후 대기 |
| 논문·시장 조사 | 총괄이 리서처 스폰 |
| 시그널 파라미터 검증 | 백테스터 스폰 |
| 코더 완료 후 검증 | 총괄이 QA 스폰 |

---

## 2. 현재 시스템 실제 상태 (2026-05-17 기준)

### 운영 환경

| 항목 | 현황 |
|---|---|
| 운영 모드 | paper / binance_virtual (testnet) |
| 심볼 | BTCUSDT, ETHUSDT |
| 시그널 엔진 수 | 14개 (롱 7, 숏 5, 메타 2) |
| 백테스트 기준선 | **유효** — 라운드 1 완료 (2026-05-17) |
| pytest | 전체 통과 (C-03 ADX None 위험은 미수정) |

### 확정 백테스트 기준선 (BTCUSDT 1h, 3y)

> 출처: `docs/research/round_1_new_baseline.md`

| 순위 | Preset | Trades | WR | PF | PnL% (3y) | MDD% | Sharpe | 상태 |
|---|---|---|---|---|---|---|---|---|
| **1 ⭐** | **SWING_LORD** | **414** | **58.5%** | **1.27** | **+44.91%** | **10.86%** | **1.82** | **챔피언** |
| 2 | TREND_HUNTER | 417 | 57.6% | 1.24 | +38.99% | 13.27% | 1.53 | ✅ |
| 3 | TRAP_HUNTER | 168 | 52.4% | 1.25 | +10.53% | 6.72% | 0.47 | ✅ |
| 4 | MEAN_REVERT | 95 | 51.6% | 1.22 | +4.26% | 3.51% | 0.64 | ✅ |
| — | 4h (전체) | — | — | — | — | — | — | ❌ 전체 불합격 |

**4h 운영 보류**: 모든 preset PF < 1.2. 5년 데이터 또는 ETH 추가 검증 필요.

### KPI 목표

| 지표 | 목표 | 현재 챔피언 |
|---|---|---|
| Profit Factor | ≥ 1.3 | 1.27 (근접) |
| Win Rate | ≥ 50% | 58.5% ✅ |
| Max Drawdown | ≤ 15% | 10.86% ✅ |
| Sharpe Ratio | ≥ 1.5 | 1.82 ✅ |

---

## 3. 이슈 큐 (전체 현황)

### 🟢 진행 중인 작업 (충돌 방지 클레임)

> **작업 시작 전 클레임 표시 → 끝나면 즉시 삭제**
> 형식: `- [진행중] 작업명 — YYYY-MM-DD HH:MM — 점유 파일`

*(현재 없음)*

---

### ✅ 완료된 이슈

| ID | 내용 | 완료일 |
|---|---|---|
| C-01 | `binance_virtual.py` PnL 이중 레버리지 제거 | 2026-05-17 |
| C-02 | `session_risk_schedule.py` DST 처리 | 2026-05-17 |
| C-04 | `bot.py` prune_freq_kill() 자동 호출 | 2026-05-17 |
| H-04 | `wyckoff_spring_signal.py` TF별 룩백 고정 | 2026-05-17 |
| 라운드 1 | backtest_matrix 기준선 재확보 (1h SWING_LORD ⭐) | 2026-05-17 |

---

### 🔴 CRITICAL — 미완료

| ID | 파일 | 문제 | 처리 상태 |
|---|---|---|---|
| **C-03** | `fibonacci_pullback_signal.py` 외 4개 | ADX `None` 비교 → TypeError 크래시 위험 | ⏳ **즉시** |
| **C-05** | `cvd_divergence_signal.py` | OHLCV 기반 CVD → edge 없음 | ⏳ **D- 결정 필요** |

**C-05 D- 결정 내용**:
- 옵션 A: `engine_presets.py`에서 CVD 엔진 즉시 제거 (빠름)
- 옵션 B: `binance_ws_client.py` aggTrade 기반 CvdAccumulator 구축 후 재활성화 (2~3일)

---

### 🔴 CRITICAL — IMPLEMENTATION_REVIEW 추가 발견 P0

> 출처: `docs/IMPLEMENTATION_REVIEW_2026-05-16.md`

| ID | 파일 | 문제 | 처리 상태 |
|---|---|---|---|
| **IR-P0-1** | `AGENTS.md`, `README.md`, `SYSTEM_ARCHITECTURE.md` | "default paper" 잔류 → testnet-first 정책 불일치 | ✅ 완료 (2026-05-23) — 문서 testnet-first 명시 + `tests/test_p0_1_testnet_first_policy.py` 4건 회귀 가드 |
| **IR-P0-2** | `engine/observe/analysis/confluence.py` | `block_long` verdct가 SHORT 시그널도 차단 — 숏 유리 구간에서 숏 진입 막힘 | ✅ 완료 (2026-05-23) — `block_long`/`block_short` 분리, signal 엔진 자기방향 flag만 참조 + `tests/test_p0_2_confluence_short_unblocked.py` 4건 회귀 가드 |
| **IR-P0-3** | `engine/execute/execution/binance_virtual.py` | SHORT entry 시 `PositionSide.SHORT` 미설정 → local state 불일치 | ✅ 완료 (2026-05-23) — `_apply_local_position_update` SELL/non-reduce 에 `side=PositionSide.SHORT` 명시 + one-way preflight + `tests/test_p0_3_binance_virtual_short_side.py` 5건 회귀 가드 |

**IR-P0-2 상세**: `block_long=True` 환경(리스크오프)에서 숏 엔진도 `verdict=="BLOCK"`으로 None 반환.
시스템 목표인 "숏이 유리한 날 숏 진입"이 완전히 깨져 있음. 심각도 CRITICAL.

---

### 🟠 HIGH — 미완료

| ID | 파일 | 문제 | 처리 상태 |
|---|---|---|---|
| H-01 | `paper_broker.py` | docstring "Long-only" 오기 | ⏳ 라운드 2 |
| H-02 | `trend_pullback.py`, `breakdown_signal.py` | RSI 78/22 → 70/30 (백테스트 회귀 필요) | ⏳ 라운드 2 |
| H-03 | `al_brooks_second_entry_signal.py` | 메타 엔진 백테스트 0건 → 재설계 필요 | ⏳ 라운드 2 |
| H-05 | `executor.py` | Grade C 블록 시 journal 미기록 | ⏳ 라운드 2 |

---

### 🟡 HIGH — IMPLEMENTATION_REVIEW P1

| ID | 파일 | 문제 | 처리 상태 |
|---|---|---|---|
| IR-P1-4 | `position_monitor.py` | SL/TP 청산이 risk gate 우회 → ALL_BLOCK 킬스위치 무효화 가능 | ⏳ 라운드 3 |
| IR-P1-5 | `engine/infra/state/*`, `bot.py` | 런타임 state store 실행 루프 미연결 → 재시작 후 포지션 소실 | ⏳ 라운드 3 |
| IR-P1-6 | `executor.py`, `binance_virtual.py` | Exchange filter (stepSize·minNotional) 없음 → testnet order reject | ⏳ 라운드 3 |

---

### 🟡 MODERATE

| ID | 문제 | 처리 상태 |
|---|---|---|
| M-01 | 시그널 엔진 상관관계 미추적 | ⏳ 별도 라운드 |
| M-02 | `vwap.py` O(n) 재계산 | ⏳ 별도 라운드 |
| M-03 | FOMC 하드코딩 2026년까지만 | ⏳ 별도 라운드 |
| M-04 | BB squeeze 임계값 암호화폐 미보정 | ⏳ 별도 라운드 |
| M-05 | Regime 감지 lag (Hurst Exponent 추가) | ⏳ 별도 라운드 |
| IR-P2-7 | `TradeLogger` 실제 execution과 미연결 | ⏳ 별도 라운드 |

---

## 4. 라운드별 진행 계획

```
━━━ PHASE 1: 구멍 막기 ━━━

라운드 2 (즉시):
  - C-03: ADX None guard (5개 파일)           ← 크래시 방지
  - IR-P0-2: confluence.py short 차단 버그     ← 시스템 목표 복원
  - IR-P0-3: binance_virtual SHORT state 수정  ← testnet 정합성
  - H-01: docstring / H-05: Grade C 로깅
  → QA + pytest

라운드 3:
  - H-02: RSI 70/30 → 백테스터 회귀
  - H-03: AlBrooks 재설계 (백테스트 0건 해결)
  - IR-P0-1: 문서 정렬 (AGENTS.md 등)

━━━ PHASE 2: 운영 안정성 ━━━

라운드 4:
  - IR-P1-4: PositionMonitor risk gate 우회 제거
  - IR-P1-5: StateStore 실행 루프 연결 (재시작 후 포지션 복구)
  - IR-P1-6: Exchange filter (stepSize·minNotional)
  - reports/ 경로 정리 (settings.py + backtest.py)
  → testnet 본격 구동 시작

━━━ PHASE 3: 무기 확장 ━━━

라운드 5~7 (신규 엔진):
  - StopHuntReversal (aggTrade WS 기반)
  - LiquidationCascadeFade (forceOrder WS 신규)
  - HTFSwingFailure + FearGreedExtreme + LongShortRatioExtreme
  - backtest_matrix 재실행 (18개 엔진 → 챔피언 세트 갱신)

━━━ PHASE 4: 자가학습 ━━━

라운드 8 (TradeAnalyzer + AdaptationEngine):
  - engine/learn/review/trade_analyzer.py 구현
  - engine/learn/review/adaptation_engine.py 구현 (제안만, 자동 적용 X)
  - Telegram /stats, /adapt_report 명령어 추가
  → testnet 가동 중 데이터 축적 시작

라운드 9 (testnet 100건 도달 후):
  - engine/learn/review/training_data_builder.py
    (testnet 실데이터 + backtest 시뮬레이션 병행)
  - engine/decide/signal/signal_scorer.py
    (Logistic Regression 필터, 100건 기준)
  → ML 레이어 기존 시그널 상단에 탑재

━━━ PHASE 5: 고도화 (중장기) ━━━

  - Order Book Imbalance 진입 필터
  - CVD WebSocket 실 데이터 인프라
  - Regime-aware 엔진 자동 선택
  - 4h·ETH·15m 매트릭스 확장
```

---

## 5. 신규 엔진 로드맵 (리서치 완료 대기 중)

> 출처: `docs/research/00_RESEARCH_SUMMARY.md` (2026-05-16, 5개 에이전트 병렬 조사, 후보 65개)

### P0 Top 7 (즉시 구현 권장)

| 순위 | 엔진 | 분야 | 외부 데이터 | 특이사항 |
|---|---|---|---|---|
| 1 | **StopHuntReversal** | Order Flow | aggTrade WS (기존) | WyckoffSpring과 보완 관계 |
| 2 | **LiquidationCascadeFade** | Order Flow | forceOrder WS (신규 필요) | 1분 청산 ≥5M USDT + 반전 |
| 3 | **HTFSwingFailure** | DonAlt | 없음 | 1d/4h swing 거짓 wick |
| 4 | **FearGreedExtreme** | Sentiment | Alternative.me (무료) | F&G ≤20→롱, ≥80→숏 |
| 5 | **LongShortRatioExtreme** | 온체인 | Binance L/S (기존) | Contrarian. FundingContrarian 보완 |
| 6 | **TDSequential13** | 클래식 | 없음 | 9+13 카운팅 |
| 7 | **OISqueezeBreakout** | Order Flow | Binance OI REST (기존) | OI 4h +8% + 박스 돌파 |

### 구현 완료 (이미 봇에 존재)

AlBrooksSecondEntry, WyckoffSpring, WyckoffUTAD, HTFSwingFailure 일부

### 자가학습 시스템 확정 설계 (D-7 결정 반영)

> 결정일: 2026-05-17 | 상세: `pipeline/decisions/D7_자가학습_설계결정.md`

| 항목 | 결정 |
|---|---|
| 조정 자동화 | **A** — 분석 후 보고만, 주인님 승인 후 적용 |
| 학습 데이터 | **B** — testnet + backtest 시뮬레이션 병행 |
| ML 적용 시점 | **B** — testnet 100건 이후 |

**구현 대상 신규 모듈:**

| 모듈 | 위치 | 역할 |
|---|---|---|
| TradeAnalyzer | `engine/learn/review/trade_analyzer.py` | 엔진별·세션별·레짐별 성과 집계 |
| AdaptationEngine | `engine/learn/review/adaptation_engine.py` | 파라미터 조정 제안 생성 (자동 적용 X) |
| AdaptationState | `engine/infra/state/adaptation_state.py` | 제안 이력 디스크 영속 |
| TrainingDataBuilder | `engine/learn/review/training_data_builder.py` | testnet + backtest 데이터 통합 |
| SignalScorer | `engine/decide/signal/signal_scorer.py` | Logistic Regression ML 필터 (100건 후) |

**작동 흐름:**
```
testnet 거래 → trade_logger → TradeAnalyzer
  → 성과 이상 감지 → AdaptationEngine → 조정 제안서 생성
  → Telegram 알림 + pipeline/results/adaptation_{날짜}.json
  → 주인님 승인 → 총괄이 코더 소환하여 파라미터 적용
  (100건 후) → TrainingDataBuilder → SignalScorer 학습
  → 시그널 등급 보정 레이어로 기존 엔진 상단에 탑재
```

---

### 백테스트 확장 계획

- 15m·30m 단타 매트릭스 (미측정)
- 4h 5년 재측정 (3년 전체 불합격으로 보류)
- ETH 매트릭스 (미측정)
- 18개 엔진 통합 매트릭스 (신규 7개 추가 후)

---

## 6. D- 항목 (주인님 결정 영역)

| # | 항목 | 옵션 |
|---|---|---|
| D-1 | **C-05 CVD 처리** | A: engine_presets에서 제거 / B: WS 기반 재구축 |
| D-2 | **4h 운영 재개 시점** | 5년 측정 후 재판정 vs 1h만 운영 |
| D-3 | **신규 엔진 구현 순서** | 단계 A→B→C 순서 vs 다른 조합 |
| D-4 | **Binance 데모 API 연동** | 연동 검증 시점 (CLAUDE.md §6-2) |
| D-5 | **symbols 확장** | SOLUSDT·XRPUSDT 추가 시점 |
| D-6 | **15m 단타 매트릭스** | 측정 시점 및 파라미터 |
| ~~D-7~~ | ~~자가학습 설계~~ | ✅ 확정 (조정A·데이터B·ML시점B) |
| ~~D-8~~ | ~~진입 알림 재설계~~ | ✅ 확정 (무기조합+근거 포함) |
| ~~D-9~~ | ~~TP/SL 업데이트 알림~~ | ✅ 확정 (5종 트리거+이유 포함) |

---

## 7. 알려진 이슈 (운영 중 주의)

| 이슈 | 원인 | 현황 |
|---|---|---|
| 숏 신호가 리스크오프 구간에서 차단됨 | IR-P0-2 confluence 버그 | ✅ 해결 (2026-05-23) |
| ADX None TypeError 크래시 가능 | C-03 미수정 | 라운드 2 수정 예정 |
| SHORT entry local state 불일치 | IR-P0-3 미수정 | ✅ 해결 (2026-05-23) |
| 재시작 후 포지션 소실 | IR-P1-5 미연결 | 라운드 4 예정 |
| 문서가 testnet-first 정책 미반영 | IR-P0-1 미정렬 | 라운드 3 예정 |

---

## 8. 참고 문서

| 문서 | 위치 | 내용 |
|---|---|---|
| 프로젝트 SSOT | `CLAUDE.md` | 전체 설정·정책·아키텍처 |
| Orchestrator | `pipeline/orchestrator.md` | 라우팅 결정표 + Spawn 템플릿 |
| 코더 지침 | `pipeline/prompts/coder.md` | 코더 에이전트 전용 |
| QA 지침 | `pipeline/prompts/qa.md` | QA 에이전트 전용 |
| 백테스터 지침 | `pipeline/prompts/backtester.md` | 백테스터 에이전트 전용 |
| **현재 기준선** | `pipeline/rounds/R1/baseline.md` | 1h 챔피언 SWING_LORD |
| 구현 검수 | `docs/reviews/IMPLEMENTATION_REVIEW_2026-05-16.md` | P0·P1·P2 이슈 상세 |
| 엔진 연구 | `docs/research/00_RESEARCH_SUMMARY.md` | 65개 후보 → P0 Top 7 |
| 전략 레포트 | `docs/strategy/STRATEGY_EDGE_REPORT_2026-05-16.md` | 전략 방향성 상세 |
| 블로그 SSOT | `/Users/ljm/STOCKBOT_V2/pipeline/docs/BLOG_TEMPLATE_GUIDE.md` | 블로그 작성 지침 |
