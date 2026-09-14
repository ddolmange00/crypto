# 로컬 AI 트레이딩 데스크 — 종합 기획서

| 항목 | 내용 |
|---|---|
| 문서 ID | `LOCAL_AI_TRADING_DESK_PLAN` |
| 작성 | 2026-08-08 |
| 상태 | **기획·설계 (미구현 본체)** |
| 권위 관계 | 제품 전체 순서 = `PHASE.md` · V3 주문 경로 = `01_flow_V3/` · **본 문서 = 로컬 AI 데스크·의자 트레이더·데이터/개선 루프 기획** |
| 상세 설계 분리 | 의자 트레이더 기술 스펙 = [`chair_trader_design.md`](./chair_trader_design.md) |
| 하드웨어 | 현재 전환: **HP OMEN Max 16** (RTX 5070 Ti Laptop · **VRAM ~12GB** · RAM 32GB · SSD 1TB · Win11) · 이후 중고 데스크 **3090 24GB+** |
| 개발 환경 | 맥(현 레포) → 오멘 윈도우 **clone + venv 재구성** (`.venv` 통째 복사 금지) |

---

## 0. 한 줄 비전

> 코드가 **시장 세계(World)** 와 **전략 메뉴**를 제공하고,  
> 로컬 LLM을 **의자에 앉힌 트레이더**로 두어 판단·설명·추가조사·개선 티켓을 하게 하며,  
> 대표님+Claude(fable)가 티켓을 코드로 메워 **자동매매( paper-shadow ) 품질을 올리는 피드백 공장**.

**하드웨어는 천장, 품질은 루프 횟수 × 티켓 반영 속도.**

---

## 1. 배경과 문제 정의

### 1.1 왜 이 기획이 나왔는가

| 동인 | 내용 |
|---|---|
| 맥 한계 | 통합 메모리 포화 · GPU 업글 불가 · 로컬 CUDA 약함 |
| 클라우드 LLM 한계 | 크롤·민감 역할·거침없는 비판·상시 에이전트에 정책 거절·비용 |
| V3 현실 | paper-shadow @ 공개 데이터 단일 경로 · 실주문 키 없음 · 관찰·전략·리스크 코드는 이미 두꺼움 |
| 대표님 의도 | “트레이더 한 명을 의자에 앉혀 두고, 데이터·전략은 우리가 주고, 그 친구가 판단·요청” |

### 1.2 해결하려는 상위 문제

1. **판단의 상시성** — 사람이 차트 안 볼 때도 동일 형식 관점·저널  
2. **설명 가능성** — “지금 왜 long/flat?”을 텔레그램/앱으로 즉시  
3. **개선 루프** — 데이터 공백·전략 결함을 **티켓**으로 올려 코드에 반영  
4. **클라우드 비의존 작업대** — 공개 크롤 초안·페르소나·위원회 프롬프트·(합법) 민감 개인 파이프  
5. **V3와 경계 유지** — LLM이 리스크·킬·실주문을 우회하지 않음  

### 1.3 비목표 (명시)

- LLM 단독 실계좌 발주  
- “사람 시선 24시간” 완전 복제  
- 차단 우회·불법 수집·유료 대시보드 로그인 뚫기  
- 14B/20B가 보정된 승률 머신이 되는 것  
- 데스크 없이 70B급 필수  

---

## 2. 현황 (As-Is) — 검증 기준 2026-08-08

> 비밀 값 미출력. `configured` / 원샷 수집 / DB 존재·신선도 / 프로세스 스냅샷만.

### 2.1 하드웨어·런타임 환경

| 항목 | 상태 |
|---|---|
| 개발·레포 | 맥 `CRYPTO_PROJECT` |
| 예정 로컬 AI 머신 | OMEN Max 16 · 5070 Ti Laptop **12GB VRAM** · 32GB RAM |
| 이후 | 중고 데스크 3090+ (VRAM 천장 확장, 동일 아키텍처) |
| 검증 시점 봇 프로세스 | `auto_trade` **미가동** (대시보드 프로세스만 관측) |
| 런타임 데이터 디렉터리 | `data/auto_trade_runtime/` 다수 sqlite 존재·최근 기록 있음 |

### 2.2 자격증명 배선 (`.env` → 코드)

| 키 | 존재 | 코드 배선 | 검증 |
|---|---|---|---|
| `FINNHUB_API_KEY` | ✅ | `env_macro_credentials("finnhub")` → macro collector ON | present=True |
| `FRED_API_KEY` | ✅ | 동일 `"fred"` | present=True |
| `TELEGRAM_BOT_TOKEN` / `CHAT_ID` | ✅ | `build_telegram_notifier_from_env` | configured=True |
| `GEMINI_API_KEY` | ✅ | 보조(observe 필수 아님) | configured |
| `NEWS_API_KEY` | ✅ | V3 주 observe 경로 아님(Finnhub news) | 참고 |
| `CRYPTOPANIC` | ❌ | 사실상 미사용 | — |
| Binance **주문** API KEY/SECRET | ❌ | **의도적** (V3 paper·공개 데이터) | OK |

**부트스트랩 규칙:** Finnhub **또는** FRED 가 있으면 `build_macro_collector` + `LatestMarketContextHolder.publish`.  
EventWindow publisher는 **키 없이 무조건** 조립.

### 2.3 원샷 live 수집 결과 (2026-08-08 세션)

`MacroContextCollector.collect_and_record()` 1회:

| 축 | 결과 |
|---|---|
| SPY/QQQ/UUP/TLT/VIXY | value ✅ · FRESH · change_pct ✅ |
| FRED DGS10 / VIXCLS | value ✅ · FRESH |
| Yahoo ^VIX / ^TNX | value ✅ · **DEGRADED** |
| 뉴스 | 수신 · **severity=ELEVATED** (hazard) |
| GEX BTC/ETH | GammaProfile 수신 |
| level_regimes | 해당 사이클 **빈 맵** |
| EventContext | 존재 |

### 2.4 디스크 수집 증거 (요약)

| 저장소 | 대략 | 해석 |
|---|---|---|
| `macro_observations.sqlite3` | ~5.6만 행대 | 매크로 장기 축적 |
| `news_observations.sqlite3` | 수백 행 | 뉴스 레인 동작 |
| `gex_observations.sqlite3` | 수천 행 | GEX 저널 동작 |
| `observation_snapshots.sqlite3` | 스냅 이력 · healthy 샘플 · event_window overlay | 심볼 레인 이력 |
| `social_observations.sqlite3` | Fear&Greed·trending 소량 | **핵심 경로 아님** |

### 2.5 V3 Observe — 이미 있는 실시간/준실시간 축

**심볼 레인 (Binance 공개 USDM)**

- 캔들 (무기 요구 TF + O5 H1 여유)
- mark / funding / index_price(basis 재료)
- OI, LSR, taker buy/sell, top trader LSR, crowd–top divergence(+z)
- depth → OrderBookSnapshot
- aggTrades (maker 테이프)
- forceOrder WS → liquidation cascade 분류
- 파생: trend_facts / bar_flow_facts / range_vol_facts
- O5 MarketConditionSet (regime, VOL_SHOCK, funding dislocation 등)
- Passive tape collector (paper maker 레인)

**매크로·컨텍스트 레인**

- US ETF 프록시 + FRED + (키리스) Yahoo 지수
- risk_score (soft prior, 방향 veto 아님)
- 뉴스 hazard severity (사이징 fail-soft)
- Event window (FOMC 등)
- Deribit GEX **저널** (판단 본선 소비 약함/record 성격)

### 2.6 제품·조직 현황 한 줄

| 영역 | As-Is |
|---|---|
| 데이터 자격 | **키 있음 · live 수집 가능** |
| 봇 상시성 | 검증 시점 **프로세스 없음** → “자격”≠“돌고 있음” |
| 로컬 의자 트레이더 | **설계만** (`chair_trader_design.md`) |
| 티켓→Claude 루프 | **합의됨 · 미구현** |
| 오멘 이전 | 예정 · 윈도우 재구성 필요 |

---

## 3. 부족점 (Gaps) — 분류

### 3.1 운영 갭

| ID | 갭 | 영향 |
|---|---|---|
| G-OPS-1 | auto_trade **상시 미가동** 구간 | 수집·스냅·저널 단절 |
| G-OPS-2 | 맥→윈도우 이전 시 venv/바이너리 복사 위험 | 환경 깨짐 |
| G-OPS-3 | 매크로/뉴스 축 상실 시 운영 표면 가시성 약할 수 있음 | “꺼진 줄 모름” |

### 3.2 데이터·품질 갭 (수집은 되나 약함)

| ID | 갭 | 영향 |
|---|---|---|
| G-DAT-1 | Yahoo ^VIX/^TNX **DEGRADED** | 지수 레벨 축 불안정 |
| G-DAT-2 | level_regimes 비는 경우 | 매크로 레짐 라벨 공백 |
| G-DAT-3 | GEX **record-only** 성격 | 진입/시나리오에 미반영 |
| G-DAT-4 | LocalOrderBook **production 미배선** (설계 P1) | gap-aware 호가 권위 부재 |
| G-DAT-5 | ObservationFrame **실체 부재** | 심볼+매크로+이벤트+WS 미 pin |
| G-DAT-6 | 캔들 cadence gap → HEALTHY 가능 (설계 P1) | 파생 팩트 오염 위험 |
| G-DAT-7 | basis/index 등 additive 필드 **소비 미흡** 가능 | 수집≠판단 |
| G-DAT-8 | 스테이블 디페그 전용 축 약함 | 시스템 리스크 실측 약함 |
| G-DAT-9 | 멀티 거래소 OI/펀딩 단일 거래소 편향 | 노이즈 |
| G-DAT-10 | social/Cryptopanic 사실상 비핵심 | 무시 가능 |

### 3.3 제품·에이전트 갭 (아직 없음)

| ID | 갭 | 영향 |
|---|---|---|
| G-AGT-1 | 의자 트레이더 틱 루프 미구현 | 상시 관점·저널 없음 |
| G-AGT-2 | TG/앱 **설명 창구** 미구현 | “왜?” 즉시 답 불가 |
| G-AGT-3 | 코드 요청 **티켓 시스템** 미구현 | 개선 루프 수작업 |
| G-AGT-4 | 위원회(순차 멀티 역할) 미구현 | 단일 편향 |
| G-AGT-5 | World snapshot **한 JSON 브리핑 API** 없음 | 에이전트 입력 조립 비용 |
| G-AGT-6 | 전략 메뉴를 에이전트에 공식 주입하는 포트 없음 | 시나리오 선택·비판 약함 |

### 3.4 의도적으로 비범위인 것 (갭이 아님)

| 항목 | 이유 |
|---|---|
| Binance 주문 키 | V3 정책 · paper-shadow |
| 차단 우회·유료 대시보드 로그인 크롤 | 필수도 아니고 리스크 |
| 비공개 주문장·계정 데이터 | 불가·불법 영역 |
| 소셜 감성 전면 의존 | 잡음 · 비필수 |

### 3.5 핵심 진단 (한 문장)

> **자격증명·공개 코인 수집 뼈대는 이미 두껍다.**  
> 부족은 “키/우회”가 아니라 **(1) 상시 런타임, (2) 모은 축의 판단 연결·프레임 통합, (3) 호가 시퀀스·디페그 등 보강, (4) 의자 트레이더+티켓 개선 루프 제품화**.

---

## 4. 목표 아키텍처 (To-Be)

### 4.1 전체 그림

```
                    ┌─────────────────────────────────────┐
                    │     대표님 + Claude (fable 등)         │
                    │  티켓 승인 · V3/수집/전략 코드 패치      │
                    └──────────────────▲────────────────────┘
                                       │ tickets done + changelog
┌──────────────────────────────────────┴──────────────────────────┐
│                    Local AI Trading Desk (오멘)                   │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────┐  │
│  │ Chair Trader│  │ Chat (TG/App)│  │ Ticket Writer        │  │
│  │ tick / tools │  │ /view /why   │  │ DATA_GAP / REVIEW…  │  │
│  └──────┬───────┘  └──────▲───────┘  └──────────▲───────────┘  │
│         │                 │                     │               │
│         └──────────── state / journal / memory ─┘               │
│                           │                                     │
│                    World Snapshot Builder                         │
│              (V3 observe export + 공개 보강 파이프)                 │
└───────────────────────────┬─────────────────────────────────────┘
                            │ read-only / paper opinion only
              ┌─────────────▼─────────────┐
              │  V3 auto_trade (paper)     │
              │  Observe→…→Risk→Execute    │
              │  LLM 주문 권한 0            │
              └───────────────────────────┘
```

### 4.2 역할 분담 (고정)

| 주체 | 한다 | 안 한다 |
|---|---|---|
| **코드 World** | 가격·레벨·캘린더·스냅·툴 결과 SSOT | 감으로 숫자 생성 |
| **로컬 LLM** | 판단 JSON · 설명 · 툴 요청 · 티켓 · 위원회 의견 | 실주문 · 레포 직접 수정 · 킬 우회 |
| **결정론 합산기** | 투표 · FLAT 충돌 · 일부 DENY 룰 | — |
| **대표님** | 우선순위 · 봇 기동 승인 · Claude 지시 | — |
| **Claude** | 수집기·전략·시나리오·스키마 구현 | 현장 24h 트레이더 대체 |
| **V3 Risk/Execute** | 사이징·게이트·shadow 체결 | LLM 출력 맹신 |

### 4.3 의자 트레이더 (요약)

상세 SSOT: [`chair_trader_design.md`](./chair_trader_design.md)

- 상태머신: SLEEP → WAKE → SNAPSHOT → TOOLS → DECIDE → SELF_CHECK(티켓) → JOURNAL → NOTIFY  
- 주기: 기본 15분 + 이벤트 깨움 (오멘 열·전력 고려)  
- 출력: side / confidence(참고) / action enum / evidence / tools_wanted  
- 대화: 동일 state·journal · TG `/view` `/why` `/today` `/tickets` · 선택 `/think`  
- VRAM: **14B Q4 메인** · 동시 멀티모델 금지 · 20B+는 실험 게이트 후  

### 4.4 개선 티켓 루프 (품질 엔진)

| type | 의미 |
|---|---|
| `DATA_GAP` | 필요 정보 없음 |
| `TOOL_FAIL` | 툴 실패·빈약 |
| `STRATEGY_REVIEW` | 시나리오/전략 이상 · please_inspect |
| `FEATURE_REQ` | 필드·파이프 추가 |
| `PROMPT_OR_RULE` | 게이트/룰 제안 |
| `BUG_SUSPECT` | 부호·숫자 이상 의심 |

흐름: 틱 발견 → `requests/open/` + TG → 대표님 선별 → Claude 패치 → `done/` + `memory/changelog.md` → 다음 틱 사용.

### 4.5 위원회 (선택 v1)

동일 14B · **순차** 3 역할 (추세 / 리스크 / 레드팀) → Python 투표.  
“확률 평균”보다 **투표·충돌 시 FLAT·disqualifier 우선**.

### 4.6 데이터 원칙: 필수 vs 우회

**코인 필수 데이터는 차단 우회·불법 수집이 필요 없다.**

| 층 | 내용 |
|---|---|
| 필수·합법 | Binance 공개 선물 축 · (키) 매크로/뉴스 · 키리스 옵션 체인 · 이벤트 캘린더 |
| 보강·합법 | 스테이블 페그 · 멀티 거래소 공개 API 병합 · ObservationFrame · OB 시퀀스 배선 |
| 유료 API (선택) | 온체인·ETF 플로우·라벨 (돈 내고) |
| 금지 | 로그인 우회 · 비공개 계정 데이터 · 유료 대시보드 무단 스크랩 · 캡차 우회 |

---

## 5. 어떻게 채울 것인가 (To-Be 로드맵)

### 5.1 원칙

1. **신규 소스 남발 < 있는 축 소비·통합**  
2. **LLM은 의견·티켓 · 주문은 V3**  
3. **오멘 = 현장 데스크 · 맥/Claude = 공장**  
4. **한 번에 하나씩 end-to-end** (틱 1회 → TG 3명령 → 티켓 1종)  
5. **검증 = 파일·프로세스·sqlite·스키마 준수율** (의도 완료 금지)  

### 5.2 Phase 로드맵

#### Phase A — 운영 안정 (즉시, 승인 게이트)

| 항목 | 산출 | 완료 조건 |
|---|---|---|
| A1 봇 기동 정책 | 대표님 승인 시 `./ctl bot status/start` | 프로세스 생존 + 스냅 mtime 갱신 |
| A2 매크로 가시성 | “macro/news 최근 성공” 한 줄 헬스 | DEAD/ELEVATED 관측 가능 |
| A3 오멘 이전 체크리스트 | clone · venv · `.env` · Ollama · nvidia-smi | 14B run + import 성공 |

#### Phase B — World 브리핑 면 (데이터 조립)

| 항목 | 산출 | 완료 조건 |
|---|---|---|
| B1 Snapshot export | V3 관찰 결과 → `world/latest.json` (심볼+매크로 요약) | 파일 스키마 고정 · 1분 내 생성 가능 |
| B2 freshness 맵 | 필드별 age / DEAD | 에이전트가 DATA_GAP 근거로 사용 |
| B3 Event+뉴스 요약 슬롯 | hazard · next event | chair 입력에 포함 |

**채우는 갭:** G-AGT-5, 부분 G-DAT-7, G-OPS-3  

#### Phase C — 의자 트레이더 v0 (로컬 제품)

| 항목 | 산출 | 완료 조건 |
|---|---|---|
| C1 틱 1회 CLI | decide JSON + journal 1줄 | 스키마 검증 통과 |
| C2 state/current | `/view` 급 포맷 | 파일만으로 관점 응답 |
| C3 SELF_CHECK 티켓 | open 티켓 1종 이상 샘플 | DATA_GAP 또는 STRATEGY_REVIEW |
| C4 TG 읽기 창구 | `/view` `/why` `/tickets` | 허용 chat_id만 |
| C5 페르소나+위원회 프롬프트 | md/yaml freeze | 레포 문서화 |

**채우는 갭:** G-AGT-1~4, G-AGT-6(초보)  
**상세:** `chair_trader_design.md` P0–P3  

#### Phase D — V3 품질 보강 (코드 공장, Claude 주력)

| 항목 | 산출 | 채우는 갭 |
|---|---|---|
| D1 ObservationFrame pin | 설계 이행 슬라이스 | G-DAT-5 |
| D2 candle gap → health | builder/health | G-DAT-6 |
| D3 LocalOrderBook production 또는 명시적 한계+imbalance | observe | G-DAT-4 |
| D4 GEX 사인 검증 후 소비 여부 결정 | INN-1b 또는 “저널 유지” | G-DAT-3 |
| D5 basis/cascade/divergence **무기·게이트 소비 감사** | 매핑표 | G-DAT-7 |
| D6 USDT/USDC 페그 모니터 | 공개 가격 폴링 | G-DAT-8 |
| D7 STRATEGY_REVIEW 티켓 → 시나리오 패치 파이프 | 세션 결과+plan | G-AGT-6 |

#### Phase E — 확장 (데스크 후)

| 항목 | 조건 |
|---|---|
| dense 20–32B Q4 메인 후보 | 24GB+ · schema valid rate 게이트 |
| 틱 주기 단축 · 컨텍스트 확대 | 열/전력 여유 |
| 유료 온체인 API (선택) | 예산·약관 · 우회 아님 |

### 5.3 작업 분배: 누가 무엇을

| 작업 유형 | 주 담당 | 비고 |
|---|---|---|
| 티켓 스키마 · SELF_CHECK · 위원회 프롬프트 | 기획 세션 / 문서·레포 | 지금 작성 가능 |
| 의자 P0 스캐폴드 · TG 골격 | 구현 세션 (로컬 또는 Claude) | Ollama 연결 |
| 공개 크롤 템플릿 | 로컬 LLM 또는 여기 | rate limit · 합법만 |
| V3 observe/시나리오 패치 | **Claude fable + 검수 스택** | review_priority 준수 |
| 상시 루프 실행 | 오멘 | 절전 정책 |
| 봇 start/stop | **대표님 승인** | 정책 불변 |
| 성인 개인 텍스트 파이프 | 로컬 양산 · 구조는 설계 가능 | 합법·성인 한정 |
| 차단 우회 | **하지 않음** | — |

### 5.4 성공 지표 (측정 가능)

| 지표 | v0 목표 |
|---|---|
| 틱 저널 연속성 | 가동 중 결측 < 합의 임계 |
| `/view`↔`current.json` 일치 | 100% |
| 티켓 → 코드 반영 리드타임 | 추적 (일자 단위) |
| decide JSON 스키마 준수율 | ≥ 합의 임계 (예 95%) |
| DATA_GAP 재발률 (동일 title 7일) | 감소 추세 |
| V3 paper 판단과 모순 시 DENY/FLAT 비율 | 저널로 관찰 (목표 숫자 Stage2) |
| 실주문 경로 LLM 유입 | **0** (아키텍처 테스트) |

---

## 6. 리스크와 가드

| 리스크 | 가드 |
|---|---|
| LLM 과신 → 잘못된 사이징 | confidence = 참고 · 주문은 RiskGate only |
| 환각 설명 | journal 근거 없으면 “기록 없음” |
| 티켓 스팸 | 24h dedupe · 틱당 상한 · priority |
| VRAM OOM | 14B 단일 · 순차 위원회 · 동시 ComfyUI 금지 |
| 노트북 절전으로 봇 사망 | 어댑터 · 절전 정책 · 이후 데스크 상주 |
| 시크릿 유출 | TG/로그에 키 금지 · `.env` git 금지 |
| 약관·법적 | 공개 API · 개인 연구 범위 · 우회 금지 |
| V3 안전 정책 | endpoint allowlist · kill · paper-shadow 불변 |

---

## 7. 문서·산출물 배치

| 산출 | 위치 |
|---|---|
| 본 기획서 | `docs/local_ai/LOCAL_AI_TRADING_DESK_PLAN.md` |
| 의자 트레이더 상세 | `docs/local_ai/chair_trader_design.md` |
| 구현 코드 (착수 시) | `scripts/` 또는 합의 패키지 · V3 본선 침범 시 `00_auto_trade` + 테스트 |
| 티켓/저널 런타임 | 오멘 로컬 `trader/` (git 대용량 저널 제외 권장) |
| 세션 증거 | `pipeline/results/session_*` |
| V3 계획 반영 | 해당 시 `01_flow_V3/01_observe/plan.md` 등 **슬라이스 단위** |

---

## 8. 의사결정 로그 (합의된 것)

| # | 결정 |
|---|---|
| 1 | 데스크는 나중에 중고 3090+ · 당분간 오멘 메인 |
| 2 | 로컬 = 현장 트레이더+티켓 · Claude = 공장 코딩 |
| 3 | 멀티 모델은 동시 말고 **순차** |
| 4 | 확률보다 **투표·게이트·저널** |
| 5 | 필수 코인 데이터 = 공개/키 경로 · 우회 불필요 |
| 6 | Finnhub/FRED/TG **키 배선·live 수집 확인됨** (2026-08-08) |
| 7 | 품질 병목 = 런타임 상시성 + 소비 배선 + 에이전트 제품화 |
| 8 | V3 실주문 경로에 LLM 권한 부여 안 함 |

---

## 9. 다음 즉시 액션 (우선순위)

1. **대표님:** 봇 상시 기동 여부 결정 (승인 시에만 start)  
2. **문서 freeze:** 본 기획 + chair 설계 (본 커밋/보관)  
3. **구현 착수 시 1순위:**  
   - 티켓 스키마 + SELF_CHECK + 위원회 프롬프트 파일화  
   - World `latest.json` export 스케치  
   - 의자 P0 (틱 1회 + journal + current)  
4. **오멘 도착 시:** 드라이버 · Ollama 14B · clone · venv · `.env` · TG 3명령  
5. **Claude 큐 (티켓 기반):** ObservationFrame / gap health / OB / 페그 / 시나리오 리뷰  

---

## 10. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-08-08 | 초안: 현황 검증·갭·아키텍처·로드맵·역할·금지선 종합 |

---

## 부록 A — 현황 검증 체크리스트 (재실행용)

```text
[ ] .env FINNHUB/FRED/TELEGRAM configured (값 미출력)
[ ] env_macro_credentials("finnhub"|"fred") present
[ ] collect_and_record 1회: ETF FRESH / news severity / gamma keys
[ ] sqlite mtime: macro / news / gex / observation_snapshots
[ ] pgrep/ps auto_trade 생존
[ ] ./ctl bot status (승인 후)
[ ] nvidia-smi (오멘)
[ ] ollama run 14b (오멘)
```

## 부록 B — 관련 코드 앵커 (읽기 전용 지도)

| 주제 | 경로 |
|---|---|
| 심볼 캡처 | `00_auto_trade/src/auto_trade/market_data/capture.py` |
| 필드 상수 | `observe/source_fields.py` · `sources/binance_rest.py` |
| 매크로 수집 | `observe/macro_collector.py` · `build_macro_collector` |
| 부트스트랩 게이트 | `app/bootstrap.py` (macro_collector if credentials) |
| risk_score | `observe/risk_score.py` |
| MarketContext | `observe/market_context.py` |
| Observe 설계 결함 목록 | `01_flow_V3/01_observe/CODEX_DESIGN.md` §3 |
| 의자 상세 | `docs/local_ai/chair_trader_design.md` |

## 부록 C — 용어

| 용어 | 의미 |
|---|---|
| World | 코드가 만든 시장 스냅샷 SSOT |
| Chair Trader | 로컬 LLM 현장 판단 에이전트 |
| Ticket | 코드/데이터 개선 요청 구조화 산출 |
| Paper-shadow | 실주문 없이 공개 데이터 기반 내부 체결 |
| Committee | 순차 멀티 페르소나 + 코드 합산 |
