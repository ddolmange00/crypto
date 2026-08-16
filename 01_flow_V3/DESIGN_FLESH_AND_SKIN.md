---
type: design
status: proposal
created: 2026-08-16
updated: 2026-08-16
tags: [crypto, flow_v3, audit, backtest, ui, llm, data, plan]
---

# 뼈대와 살 — 전면 감사·보완 계획 (2026-08-16)

> **대표님 지시 (2026-08-16, 원문):** "종목 데이터 수집부터, 자동매매 파이프라인, 그리고 이 모든걸 다루는 데스크 앱까지 완벽하게 최적화 및 llm이 데이터 잘 읽고 정확한 판단 빠르게 내릴 수 있게 데이터 적재 및 벡터방식이나 뭔 방식 써서 정리하게 하고 … 자동매매 백테스팅페이지를 좀 제대로 해서 제대로 로컬에서 백테스팅 돌릴 수 있거나 아니면 캐글 연동해서 백테스트 돌릴 수 있게 하고 전체적인 ui나 디자인도 정보 전달좋게 배치하고 … 수집한 데이터의 정확성, 유효성 검증하고 … 전략들 패키지도 한번 싹 검수하고 일단 현재 부족한 점과 개선방향 조사하고 또 외부 자료 오픈소스나 자료들 조사해서 … 계획문서 생성해줘. 기본 뼈대는 얼추 잡았으니 이제는 뼈대와 살, 그리고 디자인 ui 쪽 개선해야해"
>
> **작성 방법:** 병렬 감사 5축(데이터 수집·전략 패키지·백테스트/Replay·데스크앱/UI/LLM·외부 오픈소스) — 전 finding 은 `file:line` 실코드 근거로만 채택, 확인 못 한 것은 `미확인` 표기. 외부 주장은 1차 출처(리포 LICENSE·S3 실측) 기준.
>
> **권위 관계:** 실행 큐 권위는 [`PLAN.md`](PLAN.md) → [`11_replay/plan.md`](11_replay/plan.md)가 유지한다. 이 문서는 ①기존 감사([`SYSTEM_AUDIT.md`](SYSTEM_AUDIT.md) 2026-07-29)·기존 큐가 **아직 안 담은 신규 findings 의 원장**이고 ②그것들을 기존 큐 위에 얹는 **우선순위 제안**이다. 채택되면 각 layer plan 에 슬라이스로 이관하고 이 문서는 원장으로 남는다.

---

## 1. 한 장 진단 — 뼈대는 실재한다, 끊긴 곳은 "수집→판단"과 "백테스트→루프"다

**이미 있는 것 (이번 감사로 재확정):**

- **무기 19종 전부 규격 완결** — TODO/stub 0건, 5파일 규격 + 부팅 8불변식 기계강제(`app/composition.py:211-214`), 테스트 커버리지 구멍 없음.
- **백테스터는 이미 존재** — Replay Lab R1 완결: 가상시계·역사 transport(PIT 봉확정+1ms)·프로덕션 `build_runtime` 그대로 재사용·결정론 리포트·desk 백테스트 페이지·Kaggle 킷(`replay/driver.py:311`, `scripts/ops/crypto_desk.py:1152-1374`). 외부 엔진이 판매하는 "backtest-live parity"를 이미 충족한다.
- **데스크 앱 Windows 셸 실물** — pywebview→WebView2 `CryptoTrader.exe` 이 기기에서 빌드·자가검증 완료(`desktop/windows/dist/final-self-test.json` ok:true), 허브+5페이지(브리핑/관찰/자동매매/백테스트/자가발전).
- **관측 검증 규율은 실제로 강함** — closed-bar 이중 절단(`observe/builder.py:131-150`), lookahead 3중 가드, 강제청산 coverage epoch(`observe/sources/binance_ws.py:289-322`), 값-라벨 원자성.

**끊긴 곳 (패턴은 하나 — 생산자만 있고 소비자가 없다, §3-O):**

| 절단 | 실측 |
|---|---|
| 수집 → 진입 판단 | open_interest·index_price(basis 재료)·호가 depth·봉별 CVD·파생 3블록(trend/bar_flow/range_vol)·매크로 — **전부 수집되지만 진입 판단 소비 0** (§2-A) |
| 백테스트 → 전략 수립 루프 | 데이터셋 이 머신 0건 + 파라미터 변주 하드 거부(`replay/driver.py:511-524`) + 채점 대상이 폐기 지시된 동적 관리 (§2-C) |
| 라이브 하자드 → 리플레이 | 진입 사이즈를 움직이는 hazard 4축 중 3축(뉴스·^VIX·pre-2025 이벤트)과 fade 6무기 차단 조건(캐스케이드)이 리플레이에서 구조적 침묵 (§2-C D1) |
| UI 진실 → 표시 | 은퇴 선언된 :9102 대시보드가 desk 와 공존 + `ctl bot start` 가 그걸 동반 기동 (§2-E) |
| 데이터 → LLM | 호출 5지점이 각자 sqlite 를 열어 4중 독립 조립 — 공유 컨텍스트 API·롤업·스키마 규약 부재 (§2-D) |

**성적의 진실 (SYSTEM_AUDIT 실측 재인용):** 기대값 −0.122R·손실의 71%가 수수료·관리 제거 후에도 목표 도달 15~17%·R폭 1.2%+ 구간만 두 레짐 플러스. → **로스터 재수립(백테스트) 없이 살을 붙이는 것은 순서 역행**이다. 따라서 이 계획의 1순위는 대표님이 이미 정한 방향(2026-08-01 "백테스팅 프로그램 먼저") 그대로 **백테스트 루프 개통**이고, 살(데이터→판단 배선)은 그 루프로 검증하며 붙인다.

---

## 2. 축별 부족한 점 → 보완방향

### 2-A. 데이터 수집·검증 (부족 8건 → 보완방향)

수집 인벤토리 전수: Binance 공개 19항목 + 매크로 레인 8항목 + 파생 사실 6항목. 판정 분포 = CONSUMED 다수 / **RECORDED-ONLY 6** / **DEAD 5**(index_price·top_LSR 원값·openInterestHist allowlist·LocalOrderBook·실적캘린더).

| # | 부족한 점 (근거) | 보완방향 | 급 |
|---|---|---|---|
| D1 | **리플레이가 라이브와 다른 봇을 측정** — 뉴스·^VIX·이벤트(pre-2025) hazard 사이징과 청산 캐스케이드 overlay 가 리플레이에서 전부 침묵(`replay/**` grep `force_order|macro|event_window|gamma|news` = 0건). 백테스트 통과 로스터가 라이브 거동을 대표 못 함 | 리플레이에 ①이벤트 캘린더 백필(과거 FOMC/CPI/NFP — 공개 일정 소스로 2020~2024 채움) ②hazard 축은 "명시 결손 기록"(성적표에 `hazard_muted:*` 라벨) 후 단계적 주입. 조용한 무이벤트 둔갑(§3-O②) 금지 | **S1** |
| D2 | **이벤트 캘린더 2025-01 이전 공백 + 2026-12 소진**(`observe/macro_calendar.py:86-115`) — 5년 창의 앞 4년이 "이벤트 없음"으로 측정 둔갑. 갱신 자동화 0 | D1 백필과 동일 슬라이스. 2027+ 일정은 벤더 supplement 훅(`app/bootstrap.py:565-566` 배선 0) 활성 또는 연 1회 수동 갱신 절차를 CHECKLIST 에 못박기 | **S1** |
| D3 | **basis 재료 사장** — `index_price` 가 매 tick 무료 수신(`observe/sources/binance_rest.py:141-146`)되는데 소비·저장 모두 0. 분포 census 조차 불가 | 1단계 = `observation_snapshots` 에 저장(1줄급) → census → 2단계 = basis 무기/증거 축 설계(§2-B N4 와 합류). 레거시 `BasisExtremeFade` 는 "_DATA_MISSING" 이 아니라 "_WIRING_MISSING" 으로 정정 | S2 |
| D4 | **요청 낭비 시간당 ~2,880 GET** — topLSR limit=1(소비 0) + fundingInfo 심볼별 중복 호출(파라미터 없는 전체 응답을 6회) (`observe/capture.py:224-258`). `scan.py:126` "7 fetches" 주석 stale. **+리플레이 측 증상(2026-08-16 프로브 실측)**: HistoricalTransport 가 `/fapi/v1/fundingInfo` 를 미서빙 → 매 틱 `HistoricalDatasetGap` 예외+트레이스백 로그(런은 계속되나 로그 수 MB 오염·성능 드래그) | topLSR limit=1 제거·fundingInfo 1회/tick 공유 캐시(+장주기 캐시 — 정산주기는 사실상 정적). 리플레이는 transport 가 fundingInfo 를 정적 서빙하거나 capture 가 미서빙 경로를 1회만 기록. 주석 정정 | S2 |
| D5 | **수급이 진입에 안 닿음** — OI 는 manage ADVERSE 감축에만(`manage/flow_facts.py:98-101`), 봉별 CVD 는 "gates nothing" 자기 명시(`:52-56`) | §2-B N4(파생 3블록 소비 무기) 슬라이스로 해소 — 진입 알파 축 신설은 백테스트 검증 게이트 통과 후 로스터 편입 | S2 |
| D6 | **LIQUIDITY_DROUGHT 영구 OFF** — 임계 census 미착수(`observe/conditions.py:275` `obi_threshold_census_pending`). depth 는 이미 tick 마다 수신 중인데 관측 평면에 미저장 | OBI 계측기 1개 붙여 census 개시(수집은 이미 있음 — 계측만) | S2 |
| D7 | **완성·테스트된 자산 방치** — `observe/orderbook.py` LocalOrderBook(WS depth diff 상태기계) production 배선 0(설계문서가 P1 지목) · `FinnhubEarningsSource` 호출자 0 | LocalOrderBook 은 maker/큐모델 정밀화(§2-C F4)와 묶어 배선 판정. 실적캘린더는 소비자 설계 없으면 **삭제가 아니라 보류 명시**(anti-idea 아님) | S3 |
| D8 | **freshness 계약이 mark 하나뿐** — 무기 미선언 필드(OI 등)는 등급 없이 통과(`observe/health.py:105-109`) · mark 90s 상한이 구 케이던스 기준(`observe/capture.py:101-106`) · 매크로 레인은 .env 키 부재 시 사이징 2축이 조용히 1.0(게이트 미발견) | 필드별 freshness 기본 계약 + 키 부재를 부팅 로그·desk 에 명시 표면화(조용한 열화 금지) | S2 |

### 2-B. 전략 패키지 (검수 신규 findings 11건 중 실행 필요분)

| # | 부족한 점 (근거) | 보완방향 | 급 |
|---|---|---|---|
| N1/N2 | **R_gex 백테스트 발화 불가**(리플레이 격리 store 에 gamma 생산자 미주입, `replay/driver.py:416-421`)인데 성적표는 "심볼 궁합 0건"으로 오분류(`11_replay/plan.md:112`) + 라이브 공급이 무관한 FINNHUB/FRED 키에 결박(`app/bootstrap.py:548-559`, Deribit 자체는 무키) | 성적표에 `unjudgeable:no_gamma_producer` 재분류(즉시) → Deribit 스냅샷의 데이터셋 시리즈 편입은 후순위 판정. 키 결박은 macro 키와 분리 | **S1** |
| N3 | **A6/BM3 "미배선" 독스트링 stale** — 실제로는 fetch_limits 자동 유도로 공급됨(`app/scan.py:426-432`). 믿으면 로스터 판정 왜곡 | 독스트링 2곳 정정(문서만, 소액) | S2 |
| N4 | **파생 3블록(trend/bar_flow/range_vol facts) detector 소비 0** — 매 프레임 계산되는 알파 피처가 死자산 + 무기가 EMA/ATR 자체 재계산(이원화, §7-8③) | ①무기 primitives 를 organ 파생 사실로 수렴(이원화 제거) ②CVD·수급 증거 축 무기 설계 — 로스터 확장 1순위 후보, 백테스트로 검증 후 편입 | S2 |
| N5 | **CROSS_ASSET_MACRO 증거그룹 소비 0** — 프로젝트 정체성("미국 지수 관계성") 대비 최대 간극. 관측층은 `macro_observations` 수집 중, 판단층만 끊김(SYSTEM_AUDIT 횡단3 재확인) | 미장 정렬(risk-on/off)·이벤트 방향 축을 **증거 그룹**으로 설계해 무기 1~2종 신설 — D1 리플레이 hazard 주입과 같은 데이터 평면 사용. 백테스트 검증 게이트 통과 후 편입 | S2 |
| N6 | **롱 전용 0 / 숏 전용 3(A6·C1·C2)** — Goal §7.4 원칙과 반대 방향의 구조적 숏 편중. 상승장에서 전용 무기 전량 유휴 | C1/C2/A6 의 롱 대칭 무기 설계(백테스트 검증 후 편입) | S2 |
| N7 | **UNKNOWN 레짐 허용 무기 0** — 판정불가 프레임 = 무기고 전체 정지인데 그 분모 미측정 | 리플레이 성적표에 UNKNOWN 프레임 비율 컬럼 추가(측정 먼저, 무기 신설은 데이터 후) | S2 |
| N8 | **arbiter 가 미졸업 edge 를 경제성 스크린 면제**(`scenario/arbiter.py:127-135`) — 로스터 재수립 국면에서 신규 무기가 검증된 무기보다 선택 우위 | R2 통과 기준 설계 시 전제로 반영(부트스트랩 의도 자체는 유지 — 검열 방지 원칙과 충돌하지 않는 선에서 큐 경쟁 규칙만 명시) | S2 |
| N9/N10 | **하드코딩 리터럴 클래스 미완** — A_pullback confidence/reliability 리터럴 방치(B_breakout 만 다이얼 승격, §3-K 위반) + L1/L3 트리거 대기 900s 가 SPEC 밖이라 `parameter_overrides` 실험 불가 | 전 무기 리터럴 → manifest parameters 승격 전수(변주축 개방 A2 의 전제 작업) | S2 |
| N11 | **positioning_fade 3종 단일 엔드포인트 평면 결박**(RF3 자기굶주림 41.9% 실측 이력) | 이미 660/960s 완화로 대응됨 — 리플레이 성적표에 데이터 평면 결손율 표기만 추가 | S3 |

### 2-C. 백테스트 / Replay Lab (핵심 축 — 현행 Phase 2-R 그대로)

**한 줄 판정: 백테스터는 만들 것이 아니라 4개의 마개를 뽑는 것이다.**

| # | 부족한 점 (근거) | 보완방향 | 급 |
|---|---|---|---|
| B1 | **이 머신에 데이터셋 0건**(`data/replay/datasets` 파일 0 — data/는 gitignore, macOS 산출물 미이전) | RUNBOOK §1 그대로 실행: 4심볼×1825일 다운로드(외부 실측: 5년×6심볼 zip ≈0.8GB, klines+funding+metrics 전부 무료·CHECKSUM 동봉). 결손 1건=런 거부이므로 완주 검증 포함 | **P0(실행)** |
| B2 | **캐시 후 속도 미측정** — 사전파싱 캐시(`5b50d133`) 풀런 byte-identical 프로브가 미실행(RUNBOOK §2 "새 컴 첫 작업"). 캐시 전 5년 1전략 41h | 프로브 실행 → 5년 1런 벽시계 실측 → **로컬 vs Kaggle 판정은 이 숫자로**(측정 없는 인프라 투자 금지). 외부 조사 판정: 이 데이터 규모(2GB급)는 로컬이 기본값, "스윕 총시간 > 하룻밤" 실측 시에만 Kaggle(무료 CPU 밀도 최고: 4코어×12h×5병렬) | **P0(실행)** |
| B3 | **파라미터 변주 하드 거부**(`replay/driver.py:511-524` `_refuse_unapplied_bundle_axes`) — "백테스트 돌리며 전략 하나하나 수립"(대표님 목적) 루프가 코드로 닫혀 있음 | `bundle.parameter_overrides` → 무기 manifest parameters 주입 경로 구현(N9/N10 리터럴 승격이 전제). 완료 정의 = desk 백테스트 페이지에서 파라미터 바꿔 재실행 가능 | **P0(코드)** |
| B4 | **채점 대상이 대표님 확정과 불일치** — 확정 = "동적 관리 폐기, 매뉴얼(playbook)만"(`11_replay/Goal.md`)인데 배치는 빈 매뉴얼로 08 동적 격자를 채점(`replay/batch.py:99-104`) | 배치가 번들 playbook 을 채점하도록 정렬 + 표준 playbook 세트(1R 30%·본절 등) 정의. 이거 안 하면 5년 성적표가 "만들 시스템"의 성적이 아님 | **P0(코드)** |
| B5 | **과적합 가드 미배선** — holdout/walk-forward/AcceptanceSpec 이 `learn/` 타입으로만 존재, replay 소비 0 | 5년 창을 in-sample/holdout 분할 + 통과 기준(R2 미결)에 "두 독립 구간 일관 + 인과 메커니즘" 요건 명문화(기존 R폭 실측이 모범 사례) | **P1** |
| B6 | **집행 fidelity 시대 무관** — 호가북 상수 모델(2026-08 BTC 기준, `replay/book_model.py:42-46` 자인)·강제청산 엔진 부재(`execute/` grep liquidat 0건)·MDD 실현 기준(보유 중 평가낙폭 미포함) | ①청산 = markPriceKlines(무료) 기반 자체 청산가 시뮬 — freqtrade 가 포기를 명시한 지점, 우리가 이길 곳 ②북 모델 심볼·연도별 파라미터화는 후순위(성적 민감도 실측 후) ③MDD 에 mark 기반 평가낙폭 병기 | **P1** |
| B7 | 운영 파편: 배치 스크립트 19전략 하드코딩(`scripts/replay/run_batch_pipeline.ps1:31-37` — 20번째 무기 조용 누락)·run_id 에 코드 digest 없음(`driver.py:48-52`)·1런=1전략(포트폴리오 상호작용 미검증) | 스크립트 동적화(엔진은 이미 동적)·run_id 에 git digest 편입·포트폴리오 합주 런은 로스터 확정 후 | P2 |

### 2-D. LLM 데이터 적재 — "벡터방식이냐"에 대한 판정

**판정: 이 시스템의 봇 원장은 수치+enum+JSON blob 이고 자유 텍스트가 사실상 없다**(스키마 직독 — "사유"조차 코드값, 한국어는 표시층 사전 `desk_data.py:65-204`). 수치 시계열에 벡터 임베딩은 1차 문헌상 역효과(수치 의미 붕괴)이고, 참조 OSS(TradingAgents 98k★·FinMem)도 LLM 에 먹이는 것은 **구조화 텍스트 리포트 + 파일 결정 로그**지 벡터 DB 가 아니다. 임베딩이 값을 하는 유일한 코퍼스 = 세션 문서·복기 노트(자연어) — 그것도 1차 후보는 경로·태그 색인이다.

| # | 부족한 점 (근거) | 보완방향 | 급 |
|---|---|---|---|
| L1 | **컨텍스트 조립 4중화** — ollama 호출 5지점이 각자 sqlite 를 직접 열어 자기 방식으로 추림. 스키마 버전·토큰 예산·`as_of` 규약 없음 | **단일 `GET /api/context`** — desk 가 이미 UI용으로 조립하는 trade_extras/daily_review 를 LLM용 스키마(as_of·schema_version·token_budget 필드)로 재사용. 새 계층 신설이 아니라 기존 조립의 승격 | **P1** |
| L2 | **blob 질의 불가** — `record_json`·`candidate_json`·`event_json` 내부 필드는 전 행 파이썬 파싱 필요(인덱스 극소수) | 자주 조회되는 필드의 JSON1 표현식 인덱스 또는 컬럼 승격(원장 append-only 불변은 유지) | P1 |
| L3 | **롤업 부재** — KST 일·전략·셀 집계가 요청마다 원장 재스캔(`crypto_reader.py:5005,5157`). "최근 30일 전략별 성적"이 매번 비쌈 | 일 단위 사전집계 테이블(자정 KST 1회) — LLM 도 UI 도 같은 롤업을 읽어 이원화 방지 | P1 |
| L4 | **LLM 산출 저장 파편** — sqlite 3개 + 방향 AI 는 메모리 캐시만(재시작 소멸, `desk_data.py:3565`) | 산출 저장 계약 통일(durable + 입력 digest) | P2 |
| L5 | 문서 코퍼스 검색 없음(`pipeline/results/` 수백 건) | 1단계 경로·태그 색인(grep 기반), 임베딩은 파일 수가 커져 grep 이 실패할 때만 | P3 |

이미 잘 돼 있는 것(유지): 로컬 ollama 강제(원격 차단 `scripts/llm/ollama_client.py:40-50`)·compact JSON 손추림·결정론 clamp(`manage/llm.py`)·"LLM=증거 선택기" 제한 패턴.

### 2-E. UI / 데스크앱 / 디자인

| # | 부족한 점 (근거) | 보완방향 | 급 |
|---|---|---|---|
| U1 | **UI 이원화** — 은퇴 선언된 :9102 대시보드(3,919줄)와 desk(:9103)가 공존, `ctl bot start` 가 구 대시보드 동반 기동(`scripts/ops/crypto_ctl.py:993,1023`). 구 대시보드엔 죽은 V2 참조 잔존(차트 마커 영구 빈값 `crypto_reader.py:5336-5344`, Backtest Queue 껍데기) | **은퇴 집행**: desk 로 일원화 — 구 대시보드만 있는 생존 기능(v3_admin 재발감사 등) desk 이관 확인 → `ctl` 기본 `--no-dash` → :9102 제거(plan.md:160 이 이미 "다음"으로 지정). reader 는 desk 가 인프로세스로 계속 사용 | **P1** |
| U2 | **정보 전달 배치** — DESK_UI_CRITIQUE P0~P1 은 브리핑·관찰탭에 집행 완료(v4, 1760px 관제 그리드). 잔여 = 레이아웃 계약의 자동매매·성과 탭 전파 미기록 + P2(히어로 수치·스파크라인) 미확인 | 동일 레이아웃 계약(2열 관제 그리드·KPI 스트립)을 자동매매/성과/백테스트 페이지에 전파. 백테스트 페이지는 로스터 재수립의 주 화면이 되므로: 성적표 비교(런 A vs B)·파라미터 변주 폼(B3 연동)·holdout 표기(B5 연동)를 1급 UI 로 | **P1** |
| U3 | **차트 스택** — 현재 자체 렌더. 5년 백테스트 결과·진입 도면 시각화 수요 증가 | 가격·도면 = TradingView lightweight-charts(Apache-2.0 — **귀속 표기 의무를 템플릿에 하드 배선**, 미표기 = 라이선스 위반) · 통계·분포 = ECharts(Apache-2.0). Plotly 는 대용량 성능 이슈 1차 명시로 기각 | P2 |
| U4 | **문서·문구 드리프트 7건** — DESK_UI_CRITIQUE §11 stale("미착수"인데 집행 완료) · plan.md A-트랙 미결 2줄 실제 해소됨 · 초안 토스트 "엔진 미연결" vs 서버 "connected" · Swift 셸 mac 경로 하드코딩(`CryptoTraderShell.swift:12`) · 03_strategy/Goal.md 로스터 33 표기 등 | 일괄 정정(소액, 반나절) — 낡은 문서가 다음 세션 오판을 만드는 클래스(N3 과 동일) | P2 |
| U5 | 방향 AI 산출 비영속(L4 와 동일 뿌리) · risk_decisions 는 desk 에만 노출(구 대시보드 라우트 없음 — U1 은퇴로 자연 해소) | L4/U1 에 흡수 | — |

스택 판정(외부 조사): **현행 유지가 정답** — Windows 셸이 이미 pywebview(외부 조사의 1순위 권장과 일치, BSD·Python 단일 툴체인). Tauri/Electron 전환 근거 없음. 승격 조건(코드서명·자동업데이트·배포 대상 확대)만 문서로 못박음.

---

## 3. 실행 큐 제안 (의존관계 순)

> 원칙: **백테스트 루프가 모든 살의 검증 게이트다.** 새 무기·새 데이터 축은 "만들고 켜기"가 아니라 "만들고 → 리플레이 성적 → 통과 시 로스터 편입". 기존 `11_replay/plan.md` R2·R3 을 대체하지 않고 그 안에 슬라이스로 편입한다.

```
[R-A 백테스트 개통]  ← 현행 Phase 2-R 그대로, 최우선
  A1  데이터셋 다운로드 + 완주 검증 (B1) ······················ 실행, 🔒승인 1건(§5-1)
  A2  캐시 동일성 프로브 + 5년 1런 벽시계 실측 (B2) ·········· 실행 — 로컬/Kaggle 판정 입력
  A3  변주축 개방: 리터럴→다이얼 전수(N9/N10) + overrides 주입(B3)
  A4  playbook 채점 정렬(B4) + R_gex unjudgeable 재분류(N1)
  A5  리플레이 정직화: 캘린더 백필(D1/D2) + hazard 결손 라벨 + UNKNOWN 분모(N7)
  A6  holdout/walk-forward 배선(B5) → R2 통과 기준 확정(N8 전제 반영)
[R-B 로스터 재수립]  ← A1~A6 완료 후, 11_replay R2 본편
  B-i  19전략 × 5년 성적표 → 존폐·파라미터 확정 (기존 R2)
  B-ii 청산 시뮬(B6①) 추가 후 재검증
[F 살 붙이기]  ← R-B 와 병행 가능(설계는 지금, 편입은 백테스트 통과 후)
  F1  수집→판단 배선: basis census(D3) + OBI census(D6) + 파생 3블록 수렴(N4)
  F2  매크로/미장 증거 축 + 무기 1~2종(N5) — 프로젝트 정체성 복원
  F3  롱 대칭 무기(N6) · 수급 진입 축(D5)
  F4  요청 낭비 제거(D4) + freshness 계약 확장(D8)
[L LLM 컨텍스트 계층]  ← 독립, 언제든
  L-i  /api/context 단일화(L1) → L-ii 롤업+인덱스(L2/L3) → L-iii 저장 통일(L4)
[U UI 정리]  ← 독립, 언제든
  U-i  :9102 은퇴 집행(U1) → U-ii 레이아웃 계약 전파 + 백테스트 페이지 1급화(U2, A3/A6 과 연동)
  U-iii 차트 스택(U3) · 문서 드리프트 일괄 정정(U4 — 즉시 가능한 소액)
```

**하지 않는 것 (via-negativa 판정):** 외부 백테스트 엔진 도입(parity 를 파는 거래) · 수치 데이터 벡터 임베딩(문헌상 역효과) · Kaggle 선제 통합(로컬 실측 전 인프라 투자 금지) · Tardis/CoinGlass 유료 데이터(큐-포지션 백테스트 실착수 전까지) · Tauri/Electron 전환(근거 없음) · 실거래 관련 일체(불변).

---

## 4. 외부 조사 채택/기각 요약

| 대상 | 판정 | 근거 |
|---|---|---|
| nautilus_trader(LGPL)·vectorbt(Apache+Commons Clause, 유지보수 모드)·Jesse(MIT)·freqtrade(GPL) | **기각(엔진으로는)** | 자기 파이프라인 리플레이가 이미 parity 충족. freqtrade 문서는 참조 가치(funding 에 mark 캔들 필요·청산 부정확 자인) |
| hftbacktest(MIT) | **모델만 참조** | 큐 포지션·레이턴시 모델을 X7 maker/큐모델 정밀화 시 이식 후보. 코드 통짜 도입은 데이터 비용(tick/호가 전량)이 선결이라 보류 |
| data.binance.vision | **주 소스 확정(이미 채택됨 재확인)** | S3 실측: 1m klines 2020-01~2026-07·funding·metrics(OI/LSR) 전부 무료. 주의 2건 — metrics 아카이브 최근 ~3개월 정체(REST 보충 필요), 청산 히스토리 부재(mark 기반 자체 시뮬로 대체 = B6①) |
| Kaggle | **조건부** | A2 실측 후 "스윕 > 하룻밤"일 때만. 킷은 이미 완비(`scripts/replay/kaggle/launch.py`), 데이터셋 ID 재구축 필요 |
| 벡터 DB/임베딩 | **기각(봇 원장)** / 후순위(문서 코퍼스) | §2-D 판정 |
| pywebview·lightweight-charts·ECharts | **채택(pywebview 는 현행 유지)** | §2-E. lightweight-charts 귀속 표기 의무 필수 |

---

## 5. 대표님 결정 필요 (각 항목: 제가 못 하는 이유)

1. **🔒 A1 데이터셋 다운로드 실행 승인** — 4심볼×5년(~0.5GB zip, 수만 파일)을 이 머신에 내려받는 장시간 네트워크 작업 + "새 컴퓨터에서 실행"이라는 기존 결정(2026-08-02)의 대상 머신이 이 Windows 노트북인지가 문서상 미확정이라(RUNBOOK 은 이 머신용 PowerShell 절차까지 준비돼 있음), 대상 머신 확정은 대표님 소관입니다. **권장: 이 머신에서 즉시 A1+A2 실행** — 승인 한마디면 다운로드→캐시 프로브→벽시계 실측까지 한 번에 보고드립니다.
2. **🔒 백테스트용 봇 무관 장시간 CPU 점유 허용** — A2 실측·5년 런은 수 시간~수십 시간 CPU 점유입니다. 이 노트북의 사용 패턴(다른 작업 병행 여부)을 제가 모릅니다. 야간 실행 등 시간대 지정만 주시면 됩니다.
3. **선택: F2 매크로/미장 축 착수 시점** — 2026-07-21 건의(⭐⭐ 목적의 절반 미구현)의 후속입니다. 당시 기본값 "대시보드·안정화 먼저"였는데, 이번 계획은 R-B(로스터 재수립)와 병행 설계를 권장합니다. 이의 없으시면 권장대로 진행합니다.
4. **선택: :9102 구 대시보드 제거(U-i)** — plan.md 가 이미 "다음"으로 지정했으나 화면 하나가 사라지는 비가역성 인접 작업이라 명시 확인을 구합니다(생존 기능 desk 이관 확인 후 제거, git 이력으로 복원 가능).

무응답 시 기본값: 3·4 는 권장안대로 진행, 1·2 는 승인 전 미착수(계획·코드 작업 A3/A4/U4 등 승인 불요분부터 진행).

---

## 6. 검증 계획·완료 정의

- **각 슬라이스 완료 정의** = 코드 + `pytest -q tests/auto_trade` PASS + (review_priority 영역이면) 2렌즈 REFUTE + 모델-독립 채널(codex/grok) 가산 + 세션 증거 파일.
- **R-A 전체 완료 정의** = desk 백테스트 페이지에서 "전략 선택 → 파라미터 변주 → playbook 채점 → holdout 병기 성적표"가 한 화면에서 돌고, 같은 입력 2회 = byte-identical.
- **F(살) 편입 게이트** = 신규 축·무기는 5년 리플레이 성적표(holdout 포함)에서 기존 로스터 대비 열위가 아닐 것 — 통과 전 라이브 로스터 편입 금지.
- **문서 동기화** = 채택 시 `11_replay/plan.md`(R2 앞 슬라이스 편입)·해당 layer plan·`CHECKLIST.md` 행 26 을 같은 턴에 갱신.

### 이번 감사의 한계 (정직 표기)

- 본 문서의 수치·file:line 은 병렬 감사 에이전트 5기의 실코드 대조 보고에서 왔고, lead 가 핵심 축(SYSTEM_AUDIT·PHASE·건의사항·CHECKLIST)만 직접 재확인했다. 개별 file:line 의 전수 재검증은 각 슬라이스 착수 시 0-A 절차로 수행한다.
- sqlite 실데이터 깊이(행수·이력 일수)·macOS 쪽 산출물·desk 실렌더 품질은 **미확인**.
- 본 문서는 breadth 감사이며 S0 안전 sign-off 가 아니다(안전 검수는 각 슬라이스의 독립 검수 스택 소관).
