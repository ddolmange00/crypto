# 미장·이벤트 축 — 소비 통합 설계 + Stage 1 라이브 배선 (record-only 반려 반영)

- 일시: 2026-07-21
- 성격: **설계 확정(B/C/D) + Stage 1 라이브 배선 실구현(A)**
- 선행 문서: `pipeline/results/session_20260721_us_index_event_axis_design.md`(V2 발굴·API 실사·Stage 설계 SSOT). 본 문서는 그 위에 **대표님 지시("record-only 걷어내고 실제 매매에 넣으라")**를 반영해 소비 지점을 확정한다.
- 대표님 지시 원문 요지: *"왜 record only야? 봇이 포지션관리할 때 참고하고 관련 전략도 구현하라고 미장데이터 넣어준 건데 왜 기록만 하는데?"* → 소비 4종(방향 편향·이벤트창 사이징·위험회피·전용 전략) + **동적 홀드**(핵심) 전부 배선.

---

## 0. 이번 세션에서 실제로 한 것 / 설계만 한 것

| 항목 | 상태 | 근거 |
|---|---|---|
| **A. Stage 1 라이브 배선** | ✅ **실구현 + 실데이터 증명** | 아래 §1 — 실코드 변경 + live probe 7필드 durable 적재 |
| **B. 소비 배선(방향·사이징·위험회피·동적홀드)** | 📐 **설계 확정(file:line·강도·VOL_SHOCK 근거)** | §2 — 슬라이스로 구현 예정(정책급 변경 = 교체 전 2-lens 선검증) |
| **C. 전용 전략 신설** | 📐 **설계 확정(weapon 계약)** | §3 |
| **D. 뉴스 실시간성** | ✅ **1차출처 실측 완료** | §4 — RSS는 실시간·무료, NewsAPI는 24h 지연 |
| **대표님 결정 필요** | 📋 §5 | — |

> **왜 B/C를 이번에 구현하지 않았나:** B는 `direction·sizing·risk` = review_priority 정책급 변경이다. 프로젝트 도리(§7-8⑤·§9②)상 정책급/민감 변경은 **검증 슬라이스로 나눠 교체 전 오프라인 검증(2-lens REFUTE + pytest)을 끝낸 뒤 전면 교체**한다. 이번 턴은 A(관측 배선)를 확정해 **데이터가 실제로 쌓이게** 만들고(소비의 전제), B/C의 정확한 배선 계약을 file:line으로 못박았다. A가 없으면 B는 빈 입력을 소비한다.

---

## 1. A. Stage 1 라이브 배선 — 실구현 + 실데이터 증명

### 1.1 무엇이 이미 있었나 (어젯밤 산출물, record-only)

`observe/`·`infra/`에 O6 매크로 관측 계층이 **완성돼 있었으나 라이브 워커에 미배선**이었다:

| 파일 | 역할 |
|---|---|
| `observe/market_context.py` | `MarketContext`·`UsMarketContext`·`MacroField`(필드별 event_time+freshness) |
| `observe/us_session.py` | `UsSessionState`·`MacroFreshness`·세션 캘린더·freshness 판정 |
| `observe/macro_calendar.py` | FOMC/CPI/NFP 창 판정 + 소진 가드(`EventContext`) |
| `observe/macro_collector.py` | `MacroContextCollector.collect_and_record` + `build_macro_collector` 조립 엔트리 |
| `observe/sources/macro_sources.py` | `FinnhubQuoteSource`·`FredSeriesSource`(파싱, DEAD 계약) |
| `observe/sources/macro_transport.py` | 키-주입 read-only GET 트랜스포트(키 redact·off-host 차단) |
| `infra/macro_endpoints.py` | Finnhub/FRED 호스트 allowlist(거래소 호스트 금지·서명 0) |
| `infra/macro_observations.py` | `macro_observations.sqlite3` durable append-only 스토어(observed_at ≤ as_of 룩어헤드 실드) |

문제: `grep`상 파이프라인(detector/materializer/risk/app) 어느 것도 이걸 읽지 않았고, **워커도 없어 데이터가 한 줄도 안 쌓이고 있었다.**

### 1.2 실배선 (이번 구현 — 변경 파일)

미장 수집을 **분 단위 slow 워커**로 배선했다. 2초 scan 레인과 격리(외부 IO 실패모드·캐이던스가 다름), 비-critical(피드 사망이 kill로 에스컬레이션 못 함).

| 파일 | 변경 | 근거 |
|---|---|---|
| `app/types.py` | `DEFAULT_MACRO_INTERVAL_SECONDS=120.0`·`DEFAULT_MACRO_TIMEOUT_SECONDS=90.0` 추가 | 120s = FRED 일간·ETF 분단위 컨텍스트엔 충분 + 7 GET/cycle=3.5/min(Finnhub 60/min budget의 6%). 90s 타임아웃 = 7순차 fetch(각 10s)도 coalesce |
| `infra/config.py` | `APP_MACRO_INTERVAL_KEY="app.macro_interval_seconds"` 등록(NUMERIC_TUNING_KEYS+BOUNDS(0,3600)) | env 토글 아닌 typed config 다이얼(구조확정 env 정책) |
| `app/worker_group.py` | `macro_collector` 옵션 주입 + `_macro_tick`(executor 오프로드) + `"macro"` 루프(비-critical) 조건부 등록 | clock/calibration 패턴 승계. collector 없으면 루프 미등록=워커셋 byte-identical |
| `app/bootstrap.py` | env-gated collector 빌드(`env_macro_credentials` finnhub/fred 中 1개라도 있으면 `build_macro_collector(base)`) + `AppWorkerGroup(macro_collector=...)` | notifier의 "미설정=inert" 관습 승계. 키 없으면(모든 테스트·keyless deploy) 매크로 워커 0 = 트레이딩 경로 무변 |
| `tests/auto_trade/app/test_bootstrap_runtime.py` | (1) 8-루프 테스트에 `monkeypatch.delenv` 매크로 키(ambient env 결정론화) (2) **신규 테스트**: 매크로 루프 등록·비-critical·collector 구동·kill 무트립 검증 | — |

**격리 보장(왜 안전한가):**
- 매크로 워커는 **비-critical** → `_critical["macro"]=False`. 피드 사망은 `MacroFreshness.DEAD`로 grade+로그, kill authority 무트립(clock 루프가 raw-local로 degrade하는 것과 동형).
- 매크로 스토어 = **전용 `macro_observations.sqlite3`** — effect/learning/observation 어떤 트레이딩 sqlite plane과도 write-lock 무경합.
- `collect_and_record`는 per-field 실패를 내부에서 DEAD로 흡수, 예상외 결함만 `MacroCollectionError`로 표면화 → CadencedLoop이 non-escalating failed tick으로 기록.
- **매매 경로 소비 = 0** (Stage 1). detector/risk/manage 무접촉.

### 1.3 실데이터 증명 (키 비노출)

**probe 1 — collector 단독 (temp store):** 7필드 전부 수집, DEAD 0.
```
session_state: AFTER_HOURS
SPY  etf  SESSION_CLOSED value✓ change_pct=-0.16 event_time=2026-07-20T20:00:00Z
QQQ  etf  SESSION_CLOSED value✓ change_pct=+0.10  ...
DGS10 fred FRESH value✓ (4.57) event_time=2026-07-17
VIXCLS fred FRESH value✓ ...
durable rows_persisted: 7 · rows_as_of_2016(룩어헤드 실드): 0
```
**probe 2 — REAL `build_runtime` env-gated 경로 (temp data-dir, fake exchange transport):**
```
worker loops: [calibration, clock, entry, exit, kill, macro, manage, scan, watch]   ← "macro" 배선 확인
collector built from env: True
session_state: AFTER_HOURS  any_dead: False
durable rows in runtime data-dir store: 7   fields: DGS10 QQQ SPY TLT UUP VIXCLS VIXY
```

→ **세션 인지 정상**: 21:51 UTC(=17:51 ET, 마감 후) → ETF는 `SESSION_CLOSED`(직전 20:00Z=16:00ET 종가 보유, 정상), FRED는 `FRESH`. **"장 마감"이 실패가 아니라 정상 상태로 grade됨**(§3.2 VOL_SHOCK 재현 방지의 핵심). 키는 os.getenv로만 소비·로그/출력 0.

- `pytest -q tests/auto_trade` = **2665 passed, 0 failed**.
- **라이브 봇·라이브 data-dir 무접촉**(probe 전부 temp dir). 매크로 워커는 **다음 재기동 시 lead가 점화**(봇 재시작 = 대표님/lead 소관).

---

## 2. B. 소비 배선 설계 (record→소비) — file:line·강도·VOL_SHOCK 근거

> **불변 설계 규칙(VOL_SHOCK 교훈 + 2026-07-15 판정):** 미장·이벤트·뉴스는 **연속 배수/soft prior**로만 들어간다. **하드 차단 게이트 금지**(하드 차단은 도메인 안전선 = kill/실거래차단/심볼제한에만). 미장 입력 부재(장마감·피드 DEAD)는 **fail-open이 아니라 "배수=1.0 중립 = 코인 신호대로"** — 미장이 없다고 코인 매매를 멈추지도, 무근거로 키우지도 않는다.

`ObservationFrame = MarketContext + SymbolSnapshot[]`을 판정에 흘려넣되, **소비 지점마다 강도를 다르게** 배선한다.

### B1. 이벤트창 사이징 (C1/C2) — 연속 배수

| 소비 지점 | file:line | 입력 | 강도 |
|---|---|---|---|
| 이벤트 발표창 축소 | `risk/sizing.py:resolve_leg_sizing` — `allocation_frac`(줄 72·124-128)에 곱하는 `macro_size_mult` | `EventContext.window`(발표창 D-3h~D+1h) | **×0.5 연속**(V2 최종값 prior, clamp [0.3,1.0]) |
| 사후 변동성창 확대 | 동 seam, `macro_size_mult>1` | `EventContext.window`(D+1h~D+7h) + **방향 확정 시** | **×1.3**, 발표 후 방향 확정되면 그 방향 추가 확대(대표님 지시 2) |

**배선 방법(정곡):** `resolve_leg_sizing`은 min-combine의 입력이 `allocation_frac`(per-trade risk의 연속 share)다. `macro_size_mult ∈ (0, cap]`를 **`allocation_frac`에 곱해** 주입 → 모든 budget cap과 청산버퍼는 그 아래에서 그대로 min-combine된다(안전선 무손상, 축소는 항상 안전 방향). **하드 차단 아님**: mult가 0으로 안 감(floor 0.3). 발표창↔사후창은 상호배타(발표창 우선, V2 승계).

### B2. 위험회피(risk-off) — heat/노출 축소 + 숏 가중 (대표님 지시 3)

| 소비 지점 | file:line | 입력 | 강도 |
|---|---|---|---|
| 전체 heat 축소 | `risk/heat.py:project_heat`(줄 62·105-110) — `max_portfolio_heat_fraction`·`max_cluster_heat_fraction`에 곱하는 연속 `risk_off_scale ∈ [risk_off_floor, 1.0]` | `UsMarketContext.risk_score`(연속, VIX 급등·지수 급락) | **연속 축소**(하드컷 아님) |
| 그 타이밍 숏 사이즈 확대 | `risk/sizing.py` side별 `macro_size_mult` — side=SHORT일 때 risk-off에서 >1, side=LONG일 때 <1 | `risk_score` + side | **soft 비대칭 배수** |

**VIXY 주의(§2.4·§6-6):** VIXY는 VIX **선물** ETF(콘탱고 드래그) → **절대 레벨 임계 금지**(예: "VIX≥25" 재도입 금지). `risk_score`는 **변화율·백분위**로만 구성. `risk_score` 합성식은 **Stage 1 축적 데이터로 확정**(지금 가중치 하드코딩 = 0-A 위반) — Stage 1은 원재료(각 ETF dp·백분위)만 저널, 합성은 데이터 shrinkage로.

### B3. 방향 편향(soft) — tie-breaker/confidence 조절 (대표님 지시 1)

| 소비 지점 | file:line | 입력 | 강도 |
|---|---|---|---|
| 방향 confidence 소프트 가중 | scenario edge/confidence seam(`scenario/edge.py` `EdgeEstimate` 소비부) 또는 opinion confidence — **veto 아닌 nudge** | `UsMarketContext.risk_score`(지수 강세=롱 prior, 약세=숏 prior) + regime SSOT | **soft, 대칭, 연속** |

**아키텍처 제약(0-ARCH·§5.A):** 미장은 **방향을 정하지 않는다** — 코인 setup이 1차, 미장은 confidence/사이징의 tie-breaker. **파이프라인 전역 방향 veto 금지**(2026-06-15 3곳 veto 폐기 사유 = "~100% 숏 제조"). regime 방향정책은 폐기 상태(`CLAUDE.md:262`). → 미장 방향은 (a) 여기 soft nudge + (b) §3 전용 weapon **내부 의견**으로만 발현. regime SSOT 정합: 미장 direction을 regime provider가 아니라 **MarketContext 연속값**으로 흘려 casing/이산 라벨 whipsaw 회피(§3.3-C3).

### B4. 동적 홀드 seam (핵심 — 대표님 지시 5)

> *"숏 들어가서 타임청산 전에 지수·뉴스가 유리하고 수익권이면 좀 더 홀드"*

| 소비 지점 | file:line | 입력 | 강도 |
|---|---|---|---|
| 소프트 상황 분류 | `manage/soft_facts.py:classify_soft_situations`(줄 155) — `MarketContext`를 `SituationFact` 입력으로 추가 | 포지션 side vs 미장 방향 + 수익권(R-multiple) + 뉴스 | **soft situation**(priority resolver가 랭킹) |
| 타임청산 연기 + 트레일 완화 | `manage/priority.py`(EVENT_WINDOW/hold 정책) + `manage/stops.py:apply_stop_update`(트레일 완화) + payoff time-stop | 위 situation | **연장/완화**(조기청산은 불리 시) |

**seam 계약(관리 슬라이스와 합의 필요):** trail-and-hold seam이 별도 슬라이스에서 준비 중 → 본 설계는 **주입 인터페이스만 정의**: `classify_soft_situations`에 optional `macro_context: MarketContext | None`를 추가하고, `side·미장방향·수익권` 3조건 AND일 때 `Situation.MACRO_FAVORABLE_HOLD`(신규 soft fact)를 emit. resolver가 이걸 보면 time-stop deadline을 연장(불리 시 단축), 트레일 giveback을 완화. **미장 부재 시 situation 미발화 = 기존 관리 그대로**(결측=발화없음, `soft_facts.py:18` 계약). **하드 청산/hold 강제 아님** — 안전(SL no-retreat)은 무손상, hold는 payoff 랭킹의 soft 입력.

**lookahead 규율:** MarketContext는 `learn/point_in_time.py` 가용시계에 필드별 event_time과 함께 기록(§3.2). 리플레이가 일요일 결정에 월요일 시세 못 씀. learning-loop 영역 = `/deep-review learning-loop` 대상(S0 후보).

---

## 3. C. 전용 전략 신설 (weapon 플러그인) — 착탈 구조 보존

`weapons/<id>/` 폴더로 1~2개. **`SymbolSnapshot`·`StrategySpec.field_requirements` 무변경**(기존 전략 영향 0 = 착탈 보존). 새 선언 채널 `StrategySpec.macro_requirements: Tuple[MacroRequirement,...] = ()`(기본 빈튜플 → 미선언 전략은 검사 자체 미통과) — §3.4 SSOT.

| 후보 weapon | 논리 | side | `accept_session_closed` |
|---|---|---|---|
| `macro_decouple_long` | 나스닥(QQQ) 강세 + 코인 눌림(코인 setup=지지반등) → 롱 가중 | long | `False`(미장 개장 중만 발화 = 시간의 ~19%, 설계된 의도) |
| `macro_riskoff_short` | 지수 급락(risk_score↓) + 코인 약세(setup=저항거부) → 숏 가중 | short | `False` |

**핵심:** MarketContext를 detector 입력으로 받되 **StrategyOpinion(의견)만 생산** — 주문 아님(0-ARCH). 방향 생성이 여기서 처음 참여하되 **전역 veto가 아니라 weapon 내부 의견**. `MacroRequirement`는 `accept_session_closed`(세션마감 수용 스위치)·`max_stale_sessions`(세션 단위 나이)로 fail-closed 신선도를 세션-정규화(주말 전멸 방지, §3.2). 실격 사유 어휘 분리: `macro_session_closed`(정상 미발화) ≠ `macro_feed_dead`(이상).

---

## 4. D. 뉴스 실시간성 — 1차출처 실측 결과

| 소스 | 실측(2026-07-21) | 판정 |
|---|---|---|
| **NewsAPI 무료** | 최신 기사 age **24.1~24.3h**(무료 Developer = 24h 지연 정책) | ❌ 실시간 재난게이트 불가(해킹을 24h 뒤 아는 게이트=가치 0) |
| **RSS cointelegraph** | HTTP200, 최신 **0.32h(~19분)**, 30 items, **무키** | ✅ **실시간·무료** |
| **RSS decrypt** | HTTP200, 최신 **0.81h(~49분)**, 35 items, 무키 | ✅ 실시간·무료 |
| RSS coindesk | HTTP 308(URL 갱신 필요) | 🟡 재확인 시 사용가능 |
| **CryptoPanic keyless** | HTTP **403 Forbidden**(무료지만 token 필요, .env 부재) | 🟡 무료 token 발급 시 가능 |
| Finnhub 경제캘린더 | HTTP 403(유료) | ❌ |

**결론:** **실시간 무료 뉴스는 RSS로 가능**(publish-time ~sub-hour). 단 **한계**: RSS/키워드는 **방향 예측력 ≈0**(V2 근본한계 — 해킹=ETF승인 동일 impact 축, priced-in/lag). → 뉴스는 **(a) 재난 안전 gate**(hack/delist/halt 키워드, 방향무관 fail-closed, 동적홀드 B4의 "불리" 신호) + **(b) daily_bias soft 기여(±cap)**로만. **방향 예측 뉴스**는 LLM 분류기 필요(V2 `news_classifier.py`가 dead code로 존재 — 재배선은 별도 슬라이스). **대표님 결정 D 참조**: RSS 재구축(무료) vs CryptoPanic 무료토큰 발급 vs 보류.

---

## 5. 대표님 결정 필요 항목

| # | 결정 | 권고 |
|---|---|---|
| **A** | 미장 방향을 **soft nudge(B3)** 강도로 넣는 것 확인 — 전역 veto는 여전히 금지 유지? | **soft nudge + weapon 의견만**. 전역 방향 veto 재도입은 비권고(2026-06-15 폐기 사유 재발) |
| **B** | 이벤트창 = **줄이기(×0.5)** 유지(멈춤 아님)? 발표 후 방향확정 시 확대 강도(×1.3 시작)? | 2026-07-15 판정 승계 = 줄이기. 확대 배수는 Stage 1 데이터로 확정 |
| **C** | 미장연동 weapon이 **미장 개장 시간(~19%)만** 동작 수용? | 수용(착탈 구조라 타 전략 무영향) |
| **D** | 뉴스 = ①RSS 무료 실시간 재구축 ②CryptoPanic 무료토큰 발급 ③보류 | **①RSS 재난게이트 + daily_bias soft** (무료·실시간). 방향분류 LLM은 후속 |
| **E** | `risk_off_floor`·`macro_size_mult` cap 초기값 = Stage 1 축적 후 shrinkage로 확정(지금 하드코딩 금지) 동의? | 동의(0-A) |
| **F** | 이벤트 일정 2026-12 소진 → 연 1회 수동갱신(무료 자동소스 없음) | 소진 가드(§3.5, 60일전 경보) + 수동갱신 |

---

## 6. 검증 결과 / 남은 위험

- `pytest -q tests/auto_trade` = **2665 passed** (매크로 워커 배선 후).
- 신규 테스트 2건: 매크로 루프 등록·비-critical·collector 구동·kill 무트립 / 8-루프 결정론화(env delenv).
- Live probe 2회(collector 단독 + REAL build_runtime env-gated) — 7필드 durable 적재·룩어헤드 실드 0·**키 비노출**.
- **라이브 무접촉**: 봇/라이브 data-dir 재시작 0(모든 probe temp dir). 매크로 워커는 다음 재기동 시 활성.

| 위험 | 등급 | 처리 |
|---|---|---|
| B 소비가 정책급(direction·sizing·risk) → 오배선 시 매매 왜곡 | **S1** | 슬라이스별 교체 전 2-lens(safety-auditor+quant-reviewer REFUTE)+pytest 선검증(§7-8⑤·§9②) |
| bootstrap.py 동시편집(notify 에이전트) | — | notify는 sent-once ledger 영역만, 본 변경은 매크로 영역 — 리전 분리. pytest 2665 통과로 병존 확인 |
| `risk_score`·배수 초기값 하드코딩 유혹 | **S1** | Stage 1 데이터 shrinkage로만 확정(§5.E). Stage 1은 원재료만 저널 |
| VIXY 콘탱고 → 레벨 임계 오용 | **S2** | 변화율·백분위만(§2.4) — 레벨 임계 금지 코드 주석 lock |
| MarketContext PIT 미기록 → 리플레이 lookahead | **S0 후보** | 필드별 event_time 기록(구현됨) + learning-loop deep-review 대상 |
