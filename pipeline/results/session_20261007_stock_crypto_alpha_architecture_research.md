# STOCK CRYPTO 통합 알파 의사결정 아키텍처 연구

대표님 운용 목적에 맞춘 결론은 **검증된 기회의 순수익과 공동 손실위험을 기준으로 자본을 배치하고, 그 기회의 수익 발생 원인이 유지되는 동안 보유하는 구조**다. 전략 수, 지표 수, 승률, 좋은 차트 점수는 이 목적의 대용물이 될 수 없다.

기존의 시나리오·무효화·결정론적 관리·단일 집행·복구 구조는 유지할 가치가 크다. 바꿔야 할 중심은 ① 외부 근거가 축적된 수익 원천의 선정 ② 실제 비용과 보유기간에 맞는 진입·관리 ③ 공통 손실위험을 제한하는 자본 배분이다. 큰 포지션은 높은 확신 점수의 보상이 아니다. **기본 위험 예산에 제한적으로 가감하고, 검증된 승자의 새로운 기회에 추가하는 방식**을 우선한다. 소표본의 정밀 기대수익 순위를 먼저 만들어 집중하는 설계는 권하지 않는다.

연구 기준일은 2026-10-07 KST다. Stock 기준 저장소는 `C:/Users/ddolm/orca/stockbot-v3`이며 확인한 HEAD는 `afb160a3234b50ba204fa773be6c29010da31479`, Crypto는 현재 작업 저장소이며 HEAD는 `a424ed0a123c51fc4d2a7fb8d1d250e916b3956c`다. 작업 트리의 기존 변경을 포함한 열람 시점의 소스를 조사했다. `stockbot-v3-gpt`는 루트 지침·커밋 시점만 확인했고 현재 구현 판단에는 섞지 않았다.

Crypto의 조사 중심은 실제 존재하는 Rust v3 구현이다. Arm A는 현행 아키텍처 문서가 D-36에 따라 live 영구 정지·봉인 비교 대상으로 규정하므로 신규 운용 설계의 기준으로 삼지 않았다. 이것은 문서 계약의 확인이며, 이번 세션에서 프로세스 상태를 실측했다는 뜻은 아니다. [runtime 소유 계약](C:/Users/ddolm/orca/crypto/ARCHITECTURE.md:500)

아래에서 **코드 확인**, **문서 계약**, **내부 연구 기록**, **외부 연구**, **제안·미검증 가설**을 구분한다. 코드 경로를 확인한 것은 현재 배포·가동·수익성 확인을 뜻하지 않는다. 계좌·포지션·kill·실시간 데이터 연속성은 이번 연구에서 조회하지 않았다. 실제 운용자본·허용 낙폭·투자자 전체 자산은 미제공이므로 새로운 운용 비율을 확정하지 않는다.

이 문서는 A–G 연구 산출물이며 기존 `STRATEGY.md`, `ARCHITECTURE.md`, `PLAN.md`를 개정하지 않는다. 새 실행 backlog도 만들지 않는다. Crypto는 CORE 5종목의 paper-shadow 경계를 유지한다. 주식의 KR·US 계좌 분리도 유지한다. 공통 설계는 판단 기준의 공유이며, 계좌 합산 사이징·자금 이동·실거래 승인이 아니다.

## 추가 조사 후 확정한 설계 판단

대표님의 후속 지시에 따라 공개 운용사·증권사 리포트의 결과와 방법, GitHub 코드, Reddit 본문·댓글을 추가 대조했다. **기초 알파의 존재부터 다시 연구하는 일은 줄이고, 아래 방향을 설계안으로 선택한다.** 설계 채택은 현재 코드의 수익성 입증이나 운용 활성화와 다르다.

| 대상 | 이번에 내린 결론 | 앞선 안에서 바뀐 우선순위 |
|---|---|---|
| KR 주식 | **이익 전망 개선·실적 재평가로 후보를 고르고, 섹터/잔차 강도와 가격 수용으로 선별한 뒤 구조로 진입·보유** | 가격 돌파 변형 확대보다 S3 정보 재평가와 S4 선택 축을 앞세움. 재무 조건을 모든 기존 구조 전략의 공통 gate로 소급하지 않음 |
| US 주식 | **가격/잔차 모멘텀과 실적 정보의 결합**, 유동성 있는 leader 중심 | 순수 가격 순위 하나보다 정보 원천을 나눠 보되, 서로 관련된 momentum을 독립 알파 세 개로 계산하지 않음 |
| Crypto | **비용을 버틸 수 있는 더 긴 추세 논지 C1/C2가 중심**, 빠른 입력은 발화·체결·위험 조절에 사용 | C4 청산 반전·C5 range를 반드시 갖춰야 할 수익 축에서 보류 후보로 내림. 모든 국면을 거래로 채우지 않음 |
| 자본 배분 | **family별 기본 위험 예산 + 변동/구조 위험 환산 + 공통 노출 한도 + 제한적 가감** | 정밀 기대값 optimizer를 첫 개선으로 삼지 않음. 보정되지 않은 A등급·PRIMARY·room을 큰 배팅 근거로 쓰지 않음 |
| 포지션 관리 | 추세의 큰 승자를 보유하고 새 구조가 생긴 경우만 추가. 사건형은 사건 가치 소진을 별도로 판단 | 모든 패키지 공통의 조기 본절·부분익절·낙폭 정지에서 수익 개선을 기대하지 않음. 비상 보호는 유지 |
| 파생 데이터 | funding은 실제 보유비용, OI·basis·liquidation은 상황 해석과 실행 위험의 증거로 우선 사용 | 높은 funding 역매매, OI 증가 방향 확정, 청산 heatmap 가격 예언을 독립 기본 전략으로 채택하지 않음 |
| 전략 관리 | 데이터·실행 불능에는 즉시 제약, 성과 약화에는 원인별 점진 조정 | 최근 손익을 보고 전략을 자주 켜고 끄는 meta timing은 제외 |

이 판단을 바꾼 핵심 자료는 삼성증권의 KR 팩터 비교, Robeco의 대체 momentum 비교, Man AHL의 Crypto 추세·유동성 연구, 기대수익 추정오류 연구다. 각각의 표본·비용·이식 한계는 아래 **추가 외부 조사: 결과와 채택 결정**에 적었다. 발표된 수익률을 우리 시스템 예상 CAGR로 바꾸지 않았다.

**제외할 일도 결정했다.** 이동평균·RSI 변형 수십 개 비교, 외부 전략 저장소 일괄 백테스트, HMM/AI 전략 공장, 최고 과거 수익 전략 복제, 모든 regime에 전용 전략 배치, 주관적 확률의 Kelly 집중은 우선 작업에서 뺀다. 조사만으로 확인할 수 없는 것은 G의 네 가지 **우리 데이터·체결·계약에 대한 전이 확인**으로 한정한다.

## A 현재 구조 진단

### A1 Stock에서 확인한 의사결정 경로

`일봉·장중 봉·기업행동·세션 데이터 → 파생 구조·시장/섹터 사실 → 등록된 discovery → CandidateRegistry → ScenarioFactory → 진입 guard → plan의 사이징 → 계좌별 capital arbitration → execution intent → position reducer와 패키지별 관리`

| 영역 | 현재 근거와 판정 | 수익 관점의 의미 |
|---|---|---|
| 후보 발견 | **코드 확인.** 등록된 `DiscoveryRule::ALL`은 `D1_BREAKOUT_DETECTORS_V1` 한 규칙이며 소비 detector는 `MOMENTUM_52W`, `RECTANGLE`이다. 생산자는 `stock-data`의 구조 검출, 소비자는 host `discovery → scan`이다. [등록 규칙](C:/Users/ddolm/orca/stockbot-v3/rust/stock-strategy/src/registry/policy.rs:355), [소비 경로](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/discovery.rs:266) | 문서의 7개 스윙 플레이북이나 여러 관측 태그를 현행 Rust 경로의 7개 독립 알파로 세면 안 된다. 현재 확인 범위의 거래 기회 발견은 돌파에 집중돼 있다. |
| 폭넓은 스크린 정보 | **코드 확인.** `derive_grade`는 일봉 엔진·RS·섹터 단면·잔차 모멘텀 등의 생산물을 읽는다. 등급은 스타터의 등급·소스 판단과 후보 표시가 소비한다. [등급 생산과 소비](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/derive_grade.rs:1) | 다른 분석 축이 전혀 없다는 진단은 틀리다. 다만 데이터가 관측에 쓰이는 것과 독립 진입 패키지가 되는 것은 다르다. |
| 점수와 사이징 | **코드 확인.** S04 품질 점수는 8축 등가중이며 결측·미정 축을 구분한다. 일반 진입 planner의 `context_axes`는 `grade_mult: None`을 전달한다. 후보 등급의 스타터 사용과 일반 진입 확신 배수를 구분해야 한다. [점수](C:/Users/ddolm/orca/stockbot-v3/rust/stock-strategy/src/candidate_grade.rs:1), [실제 사이징 입력](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/plan.rs:803) | 문서의 A/B/C 확신 배수 설명을 현재 일반 진입의 실제 동작으로 간주할 수 없다. 등급 배선을 늘리기 전에 그 등급이 무엇을 예측하는지부터 정해야 한다. |
| 시장 판단 | **코드 확인.** KR benchmark, US의 SPY/QQQ 등 지정 basis에서 국면·실현변동성을 읽는 경로가 있다. 일반 진입은 국면·변동성·과열 배수 등을 사용한다. 현행 기본 변동성 배수 범위는 1.0–1.5로, 고변동성에서 이 축 자체가 1 아래로 줄이지는 않는다. [시장 basis](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/regime_basis.rs:1), [배수 계산](C:/Users/ddolm/orca/stockbot-v3/rust/stock-data/src/quant/risk_sizer.rs:1523) | 이를 계좌 전체의 변동성 목표 관리로 부르면 안 된다. breadth·실적·섹터·유동성 환경이 어떤 패키지를 허용하는지는 별도 경제적 문제다. |
| 시나리오 | **코드 확인.** 핀으로 선택한 factory가 진입·무효화/손절 좌표·만료를 만들고, 진입 guard가 별도로 발화한다. 조사한 builder는 long-only 기하이고 자유로운 양방향 예측기가 아니다. [factory](C:/Users/ddolm/orca/stockbot-v3/rust/stock-strategy/src/lifecycle/factory.rs:1), [계약 생성](C:/Users/ddolm/orca/stockbot-v3/rust/stock-strategy/src/lifecycle/scenario.rs:1) | 조건부 거래라는 좋은 토대가 있다. 그러나 Base/Bull/Bear의 상호 관계, 확률적 payoff, no-trade의 경제적 이유를 추가로 정리할 필요가 있다. Bear scenario가 곧 공매도 지시가 될 수는 없다. |
| 진입·추가 | **코드 확인.** S04 1.4.0은 level respect·RVOL·세션 거래대금·family guard를 선언한다. 이전 버전에서 이어진 스타터·계획 leg와 사후 구조 불타기는 서로 다른 경로다. [패키지](C:/Users/ddolm/orca/stockbot-v3/strategies/packages/S04_SWING_BREAKOUT/1.4.0/strategy.toml:156), [planner](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/plan.rs:1324) | 일찍 잡는 스타터, 확인 후 진입, 아래의 계획 leg가 같은 경제적 가설인지 먼저 따져야 한다. 가격이 낮아졌다는 사실만으로 추가 위험이 정당화되지는 않는다. |
| 관리·청산 | **코드 확인.** 최신 작성 패키지 S04 1.4.0의 `SWING_PM_V4`는 고정 TP·보유 상한·time-stop 등을 제거하고, 구조 손절선 상향·본절·확정 HL 이후 불타기를 쓴다. US 불타기 집행은 해당 패키지 설명상 미지원이다. 구 lot은 이전 핀을 유지한다. [최신 관리 선언](C:/Users/ddolm/orca/stockbot-v3/strategies/packages/S04_SWING_BREAKOUT/1.4.0/strategy.toml:1), [구조 관리](C:/Users/ddolm/orca/stockbot-v3/rust/stock-position/src/policies/ladder.rs:1) | “고정 익절을 없애자”는 이미 진행된 변경이다. 핵심 질문은 이 관리가 추세형 외의 이벤트·수급 반전에도 적합한지다. 최신 작성 버전의 실제 활성 여부는 이번에 조회하지 않았다. |
| 공동 자본 | **코드 확인.** 계좌 snapshot 하나에 동시 요청을 모으고 `OrderingKey` 순으로 전액 승인/거절한다. 현금·예약·종목·섹터 축을 검사하며 v1 planner의 섹터·총예약 한도는 100% 분모로 전달된다. [호출](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/plan.rs:498), [중재](C:/Users/ddolm/orca/stockbot-v3/rust/stock-position/src/arbitration.rs:937) | 자본 이중 배정 방지는 강점이다. 이 중재 자체는 순수익·상관·기회비용을 최적화하는 allocator가 아니다. 결정론적 실행 순서와 경제적 선택 순서를 분리해야 한다. |

**유지할 것:** 완료봉·가용시각·기업행동 정합, 패키지 버전 고정, 후보/진입 권한 분리, 위험을 늘리는 추가진입의 재심사, 손절선 후퇴 금지, 계좌별 원자적 예약·부분체결·UNKNOWN 보호, LLM의 최종 거래 권한 배제.

**수익을 제한할 가능성이 높은 것:** 돌파에 집중된 실제 discovery, 품질 점수와 순수익의 연결 근거 부족, 국면을 주로 배수로만 처리하는 방식, 서로 다른 수익 원천에 동일한 관리 원칙을 일반화할 위험, 자본 경쟁을 경제적 가치보다 처리 순서로 해결하는 방식이다. 이는 구조상 가설이며 손실 기여도를 이번에 측정한 결론은 아니다.

**추가 조사에서 확인한 재사용 재료:** 실적 관련 코드가 없는 것은 아니다. `fundamental_periods`의 공시·수집 시각을 고려해 `scrin_fund`를 만드는 생산자와, `sue_premium`을 후보 태그로 읽는 host 경로를 확인했다. 다만 현재 `compute_sue`는 연간 EPS 변화의 과거 표준편차 대비 크기이며 **애널리스트 EPS 전망 수정이나 발표 당시 consensus surprise와 다른 변수**다. 확인한 FnSpace adapter의 항목도 투자의견·목표가격·참여 증권사 수이며 EPS 전망 시계열을 뜻하지 않는다. 따라서 현재 SUE 재료를 재사용할 수는 있지만 삼성증권의 이익 전망 수정 결과를 같은 변수의 성과처럼 붙이면 안 된다. 확인 범위는 아래 소스이며 저장된 자료의 실제 coverage·가동 상태는 미확인이다. [실적 feature 생산](C:/Users/ddolm/orca/stockbot-v3/rust/stock-analysis/src/screen_inputs.rs:273), [SUE 계산](C:/Users/ddolm/orca/stockbot-v3/rust/stock-data/src/screen/inputs.rs:223), [host 소비](C:/Users/ddolm/orca/stockbot-v3/rust/stock-host/src/composition/runner_inputs.rs:121), [확인한 consensus adapter](C:/Users/ddolm/orca/stockbot-v3/stockbot/markets/kr/sources/fnspace_consensus.py:1)

### A2 Crypto에서 확인한 의사결정 경로

`공개 가격·호가·파생 입력 → PIT/coverage → 구조 지도·레벨 상태·추세 → ScenarioBook → 카드/recipe/trigger → 단계별 sizing·feasibility → 공동 approval → shadow effect → 캠페인 thesis/목표 사건/보호/추가 → 회계·재평가`

| 영역 | 현재 근거와 판정 | 수익 관점의 의미 |
|---|---|---|
| 입력 자산 | **코드 확인.** 공개 market ingest에 OHLCV·mark·funding·basis·OI·거래·최우선호가·L2 source mapping이 있다. 별도 context 경로에 청산 압력, 거시, options, 거래소 간 premium, stablecoin·COT·sentiment·합산 OI 관련 reader가 있다. [공개 source](C:/Users/ddolm/orca/crypto/rust/crypto-runtime/src/live/sources.rs:1), [context](C:/Users/ddolm/orca/crypto/rust/crypto-runtime/src/replay/context/mod.rs:1), [kernel 연결](C:/Users/ddolm/orca/crypto/rust/crypto-runtime/src/kernel/symbol.rs:183) | “가격만 읽는 시스템”이 아니다. reader 존재, 실제 시계열 coverage, 판단 소비, 경제적 기여는 각각 확인해야 한다. 이번에는 첫째와 정적 소비 경로를 조사했다. |
| 지도와 시나리오 | **코드 확인.** 지지 반등 SB·지지 이탈 SX·저항 돌파 RB·저항 거부 RF의 조건부 카드, paired invalidation, TTL, 수정, 동일 레벨 중복 흡수 구조가 있다. [ScenarioBook](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/book/mod.rs:1), [중복·충돌](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/arbitrate.rs:1) | 가격 한 점 예측보다 합리적이다. 다만 네 가지 가격 반응과 여러 recipe는 그 자체로 서로 다른 경제적 알파가 아니다. |
| 국면·우선순위 | **코드 확인.** 추세 건강·성숙·위험·정렬에 따라 PRIMARY/SECONDARY를 정한다. [rank](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/rank.rs:1) | 투명한 정책이지만 PRIMARY가 높은 실측 기대수익을 뜻하지는 않는다. squeeze와 정상 추세가 같은 가격 구조를 만들 때 다른 관리가 필요할 수 있다. |
| 미세구조·증거 | **코드 확인.** CVD·OFI 등은 micro evidence와 SCOUT timing에 연결된다. RF3/RF4/RF6 및 I47/I48 context assessment는 지지·반대·미상과 출처/시각을 보존한다. [micro](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/micro/mod.rs:1), [증거 계약](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/evidence.rs:1), [context 전달](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/evidence/context.rs:1) | 이미 있는 입력을 재수집하는 것이 우선이 아니다. 여러 자료가 같은 군중 포지션을 반복 설명하는지, 어떤 행동을 바꾸는지부터 따져야 한다. 일반 증거 객체는 크기·확률을 반환하지 않는다. |
| 경제성 gate | **코드 확인.** 실제 허용 진입가·비상선·목표까지 거리·비용을 이용해 room/cost를 검사한다. [room gate](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/room_gate.rs:1), [계산식](C:/Users/ddolm/orca/crypto/rust/crypto-scenario/src/risk_geometry.rs:246) | 좋은 기하학적 사전조건이다. `net_room_r`는 목표 도달확률·실패 분포·부분체결을 합친 expected edge가 아니다. 큰 room만으로 높은 자본 우선순위를 줄 수 없다. |
| 사이징·배분 | **코드 확인.** `R0_plan = equity × risk_fraction × alignment × rank`를 정하고, 단계별 물량을 공동 증거금·청산 가능성 아래 우선순위순으로 배분한다. [sizing](C:/Users/ddolm/orca/crypto/rust/crypto-campaign/src/sizing/mod.rs:97), [배분](C:/Users/ddolm/orca/crypto/rust/crypto-campaign/src/approval/allocate.rs:158), [실제 호출](C:/Users/ddolm/orca/crypto/rust/crypto-runtime/src/kernel/campaign/entry/approve.rs:170) | 크기와 증거금이 실행 가능해도 포트폴리오의 좋은 투자라는 보장은 없다. 여러 심볼 동시 손실·기존 보유의 추가위험·미체결 예약을 함께 경제적으로 비교할 필요가 있다. |
| 레버리지 | **코드 확인.** 비상선 바깥 청산거리와 완충을 만족하는 최대 허용 레버리지를 구한다. [feasibility](C:/Users/ddolm/orca/crypto/rust/crypto-campaign/src/feasibility/mod.rs:1) | 필요한 증거금을 줄이는 계산과 적정 계좌 위험은 다른 문제다. 확보된 증거금을 다시 전부 투입하면 공동 tail risk가 커질 수 있다. |
| 관리·청산 | **코드 확인.** 회계·권한·보호 이상, 비상/논지 무효화, 감축, 보호 상향, 승격, 추가의 우선순위가 있다. thesis deterioration와 hard invalidation을 구분하며 펀딩은 cost/checkpoint 경로가 소비한다. [관리](C:/Users/ddolm/orca/crypto/rust/crypto-campaign/src/manage/mod.rs:1), [논지 건강](C:/Users/ddolm/orca/crypto/rust/crypto-campaign/src/thesis_health.rs:1), [비용 재평가](C:/Users/ddolm/orca/crypto/rust/crypto-runtime/src/kernel/campaign/manage/checkpoint.rs:1) | 이 구조를 버릴 이유는 없다. 목표 레벨 반응 외에 “수익 원천이 소진됐는가”와 “남은 자본 가치가 더 나은가”를 연구 대상으로 넣는다. |

**문서 계약상 중요한 충돌:** Crypto `STRATEGY §8 RISK-00/RISK-01`과 Stock `STRATEGY §8`은 heat·상관·낙폭 기반 차단/감쇠를 관측·경고로 제한한다. 현재 목적의 “치명적 손실 회피”를 실질적으로 구현하려면 계좌 차원의 동시 스트레스 손실 예산이 필요하다는 것이 본 연구의 판단이다. 과거의 단순 일손실·연패 자동정지를 그대로 복원하자는 뜻은 아니다. **계좌 위험 예산을 실제 제약으로 승격하는 것은 별도 정책 변경**이며 이번에는 제안만 한다. [Crypto 계약](C:/Users/ddolm/orca/crypto/STRATEGY.md:1354), [Stock 계약](C:/Users/ddolm/orca/stockbot-v3/STRATEGY.md:393)

### A3 기존 경제적 증거의 해석

Stock의 2026-10-06 관리 연구는 구조 관리 안 C/C2가 앞선 A/B 결과를 본 뒤 추가됐다고 명시한다. 또한 US 표본은 상장폐지 종목 부재를 인정한다. 최신 패키지는 그 시뮬레이션에 없던 H1 본절 등도 포함한다. 따라서 구조 관리 유지의 연구 단서는 있으나, 현재 production 조합의 독립 검증 성과로 부를 수 없다. [내부 연구 기록](C:/Users/ddolm/orca/stockbot-v3/docs/research/2026-10-06-acc-factor-search/README.md:156)

Crypto의 2026-09-30 진단에는 되돌아오는 카드만 지정가 체결되는 선택 편향이 기록돼 있다. 후반 실험에서는 진입가·관리 변경만으로 수익 부호가 개선되지 않았고, 카드의 레벨·방향 선정이 다음 연구 축으로 지목됐다. 이것은 당시 RESEARCH·체결 모형의 결과다. 현재 시스템의 성과나 시장가 전환의 정당화로 확대하지 않는다. **선정·발화·체결·관리별 손실 원인을 분리해야 한다는 근거**로 사용한다. [전체 진단과 후속 반례](C:/Users/ddolm/orca/crypto/pipeline/results/session_20260930_entry_diag.md:12)

### A4 모든 판단에서 분리할 일곱 축

| 축 | 질문 | 다른 축으로 대체하면 생기는 오류 |
|---|---|---|
| SIGNAL QUALITY | 패키지가 정의한 현상을 얼마나 명확하고 신선하게 관측했는가? | 관측이 선명하다고 수익성이 높은 것은 아니다. |
| EXPECTED EDGE | 지금의 비용·체결·관리 정책을 포함한 조건부 순이익은 무엇인가? | 목표/손절 거리나 승률만으로 순이익을 추정한다. |
| PAYOFF ASYMMETRY | 실패·성공·갭·미체결·장기 보유 경로의 손익 분포는 어떤가? | 보기 좋은 RR을 실현 가능한 payoff로 착각한다. |
| REGIME FIT | 해당 수익 발생 원인이 현재 환경에서도 작동할 이유가 있는가? | 모든 전략을 같은 bullish/bearish 배수로 처리한다. |
| EXECUTION QUALITY | 원하는 가격에 체결될 때도 edge가 남는가? | 높은 체결률·낮은 수수료가 좋은 거래라고 착각한다. |
| POSITION SIZE | 추가 수량이 만드는 순가치와 손실위험은 얼마인가? | 확신 점수나 레버리지를 먼저 정한다. |
| PORTFOLIO INTERACTION | 이미 보유한 위험과 함께 나빠지는가, 다른 기회를 막는가? | 종목 수를 분산 효과로 착각한다. |

## B STOCK MASTER ARCHITECTURE

### B1 전체 흐름과 책임

```mermaid
flowchart LR
  M[시장과 실적 환경] --> U[거래 가능한 유니버스]
  U --> S[경제적 알파별 스캔]
  S --> R[중복 제거와 후보 비교]
  R --> D[상위 후보 심층 분석]
  D --> C[조건부 시나리오]
  C --> T[발화와 체결 대안]
  T --> A[계좌별 공동 자본 배분]
  A --> E[단일 집행 경로]
  E --> P[논지와 잔여 가치 관리]
  P --> X[보호와 청산]
  P --> A
  X --> A
  M --> C
  M --> P
```

**제안.** Stock의 핵심 단위는 종목 점수가 아니라 `종목 × 경제적 논지 × 조건부 진입 기회`다. 같은 종목을 세 scanner가 찾더라도 같은 실적 변화·같은 돌파를 근거로 한다면 하나의 기회로 합친다. 서로 다른 논지여도 실제 보유는 한 종목 총노출로 제약한다.

자본층은 진입 마지막에 형식적으로 승인만 하는 곳이 아니다. 후보 비교 때 예상 수용 가능량과 자본 점유를 알려주고, 발화 시점에는 최신 기존 보유·예약과 함께 최종 재판정한다. 기존 scanner·scenario·position·execution의 권한 분리는 그대로 둔다.

### B2 Market은 거래 방식의 선택지와 위험 예산을 만든다

단일 Risk-on 점수 대신 아래의 적은 수의 관측 축을 유지한다. 각 축은 실제로 **활성 family, 요구 확인, 보유 논지, 위험 예산 중 무엇을 바꾸는지** 정해져야 한다. 아무 행동도 바꾸지 못하는 축은 참고 표시 이상으로 승격하지 않는다.

| 관측 축 | 판단할 내용 | 대응하는 거래 방식 |
|---|---|---|
| Index regime | 방향·추세 지속/전환·지수 내부 괴리 | 추세 추종 허용 범위, 역방향 진입의 증명 부담 |
| Breadth | 상승 참여 폭, 신저가 확산, 종목 간 dispersion | 지수 상승이 소수 대형주만의 현상인지 구분; 넓은 beta 매수와 개별 사건 선택을 구분 |
| Sector rotation | 지속적 섹터 RS, 섹터 내부 확산, 리더 교체 | 이미 보유한 섹터와 같은 기회를 중복 확대하지 않기 |
| Factor leadership | 잔차 모멘텀·수익성·저변동·소형주 등의 상대 기여 | quality를 무조건 가산하지 않고 해당 환경의 부도/유동성 거르개 또는 선택 가설로 사용 |
| Volatility와 liquidity | 실현변동, 갭 분포, spread·depth·거래대금, 거래정지/가격제한 상태 | 수량·진입 허용 가격·청산 소요·야간 위험을 조정 |
| Rates와 macro/event | 발표 일정, 금리/달러 충격에 대한 종목 민감도 | 공통 이벤트 위험 집중을 줄이고 발표 전후를 다른 비교 집합으로 취급 |
| Earnings environment | 실적/가이던스 변화의 폭, 좋은 실적에 대한 실제 가격 반응 | 정보 반영 지연형과 기대 과열형을 구분; 실적 직전 방향 베팅과 발표 후 drift를 분리 |

해석은 `확산 추세`, `소수 리더 추세`, `박스/높은 dispersion`, `회복 전환`, `유동성 스트레스` 정도의 거래 모드와 event overlay로 압축한다. 추세·폭·유동성이 다르면 하나의 Bull 라벨로 지우지 않는다. Unknown은 Neutral이 아니다.

국면은 두 단계로 사용한다. 수익 발생 조건이 논리적으로 없는 패키지는 **비활성**으로 두고, 적격인 패키지 사이에서는 연속적인 위험 예산을 조절한다. 단순 지수 하락만으로 모든 long을 금지하거나, 표본 확보를 위해 음의 기대값 거래를 강제하지 않는다. 비활성 패키지는 관측만 지속할 수 있다.

### B3 Universe와 Scan

유니버스는 거래 시점의 상장·상폐·기업행동·거래정지·실제 매수 가능성·청산 가능성을 보존한다. KR/US는 거래일·통화·세금/비용·공시 시각·세션을 따로 처리한다. 공매도는 대차·회수·비용·시장별 집행 계약이 검증되기 전까지 연구용 branch다. 현재 long-only 경로에서 Bear는 매수 보류·기존 보유 감축으로 해석할 수 있다.

**ADV 비율 하나로 유동성 적격을 끝내지 않는다.** 예정 수량을 평시뿐 아니라 발표 후·급락·호가 축소 시 얼마의 비용과 시간으로 줄일 수 있는지 평가한다. 청산에 여러 날이 걸리는 주식에 장중 손절 가격만으로 위험을 계산하면 손실을 과소평가한다.

스캔은 D의 여섯 패키지 후보로 분류하되 모두 개발하지 않는다. **KR은 실적 전망 변화·재평가 S3와 상대/잔차 강도 S4를 우선 선택 축으로 삼고, S1/S2를 진입·보유 구조로 결합하는 방향을 채택한다. US는 가격/잔차 지속과 실적 정보를 함께 보되 시장별 근거를 섞지 않는다.** 실적 자료가 없는 기존 구조 패키지는 별도 논지로 유지·평가한다. 돌파·VCP·accumulation·거래량 확대는 같은 논지의 setup/evidence일 수 있다. 일시 수급 왜곡 S5는 독립 수익 원천 후보지만 기본 엔진에 반드시 넣지 않는다.

각 스캔 출력에는 `economic_source`, `event/anchor`, `known_at`, `decision_horizon`, `data_quality`, `failure_mode`, `capacity`를 붙인다는 개념 계약을 둔다. 필드는 의사결정이나 검증에 쓰일 때만 채택하며 새 서비스나 데이터 수집부터 만들지는 않는다.

### B4 Ranking과 Deep Analysis

단순 점수합은 “조사 순서”의 보조 도구로 남길 수 있다. 자본 순위는 다음 순서로 정한다.

1. **거래 불가 제거:** 필수 데이터 미상, 비용 후 양의 경로가 불가능한 기하, 청산 불가, 논지 무효, 충돌하는 보유/미체결.
2. **같은 기회 합치기:** 종목·사건·구조 앵커·보유기간이 겹치는 신호를 묶고 하나의 자본 청구권을 만든다. 다수 detector의 찬성을 표본 수나 독립 증거 수로 세지 않는다.
3. **family 안에서 비교:** 조건부 payoff, 비용 민감도, 기대 보유기간, 촉매, 상대강도, 구조, crowding과 불확실성의 벡터를 비교한다. 점수가 같아도 관측 축의 coverage가 다르면 동급으로 보지 않는다.
4. **심층 분석의 가치 평가:** 분석으로 기각/확인하면 실제 배분이 바뀌는 후보부터 본다. 알려진 좋은 이야기를 반복 요약하는 데 시간을 쓰지 않는다.
5. **family 사이의 비교:** 기본 위험 예산과 공동 손실 제약을 먼저 적용하고, 비용·점유기간·기존 보유와의 중복으로 조정한다. 기대값 추정이 불안정하면 미세한 순위를 만들지 않는다. RR순·t값순·연율화 단기수익순으로 전체를 줄 세우지 않는다.

심층 분석은 공개 시점의 실적·현금흐름·희석·자금조달·촉매 일정·기대에 이미 반영된 부분·반대 논지·비용·오류 가능성을 확인한다. LLM은 근거와 반례를 구조화할 수 있지만 확률·확신·최종 수량을 만들어내는 권한을 갖지 않는다. 재무·뉴스가 필요 없는 구조 패키지에 전역 뉴스 gate를 강제하지 않는다.

### B5 Scenario

`Base/Bull/Bear`는 미래 경로의 설명이며 `Invalidation/No-trade`는 판단 상태다. 다섯 이름에 임의 확률을 붙여 합계 100%로 만들지 않는다. 확률을 쓰려면 같은 지평의 상호 배타적 경로를 정의하고 미포함 경로도 처리해야 한다. 추정 근거가 약하면 범위와 break-even 조건을 제시한다.

아래는 실제 종목 추천이 아닌 **공통 구조 예시**다. 지지 구역 L, 돌파 경계 U, 논지 무효선 X, 비상 보호선 H를 사전에 정의한다.

| Scenario | Trigger와 Confirmation | Entry zone | Invalidation와 Initial risk | Target logic와 Expected payoff |
|---|---|---|---|---|
| Base | L 유지 후 매도 압력 감소·RS 유지·상방 재개 | L 위의 미리 정한 회복/리테스트 구역 | L/X의 합의된 실패 사건; H까지의 갭·비용 포함 위험 | 다음 공급 구역까지의 순여지와 그 이후 지속 분포; 목표 도달을 확정하지 않음 |
| Bull | U 돌파 뒤 가격 수용과 거래 참여 확인 | 체결 후 남은 edge가 양수인 U 주변 또는 첫 재시험 | 돌파 실패의 재진입/종가 조건 및 H | 추세 runner의 오른쪽 꼬리; 고정 목표 없는 경우도 경로별 payoff를 추정 |
| Bear | U 거절·섹터/실적 논지 약화 | 신규 long 없음; 회복 조건을 새로 기다림 | 기존 보유는 구조 실패·사건 위험에 맞춰 감축/청산 | 현금 보존과 더 나은 후보의 가치; 숏은 별도 적격성 없으면 실행 불가 |
| Invalidation | X 확인 실패, 회계/공시 핵심 사실의 반전, 거래 불가 사건 | 진입 주문 회수; 이미 보유하면 보호 절차 | H는 기다릴 수 없는 비상 한계; 실패한 thesis의 손절선을 확대하지 않음 | 손실 제한은 목표이며 지정 가격 체결을 보장하지 않음 |
| No-trade | 확인 불일치, 추격 후 순여지 부족, event gap 과다, 필수 자료 미상, 자본 대안 열위 | 없음; 재검토 사건만 기록 | 위험 0의 신규 청구권 | 강제 거래 없이 현금의 선택권 보유 |

각 branch는 생성시점·정보 버전·유효기간·재판정 사건을 가진다. 모든 branch가 실제 주문으로 동시에 대기해야 하는 것은 아니다. 같은 종목의 상충 branch는 하나의 기회 한도 안에서 중재한다.

### B6 Entry

| 방식 | 기대 이점 | 기대 실패 | 채택 조건 |
|---|---|---|---|
| 즉시 breakout | 돌아오지 않는 강한 추세 포착 | 가짜 돌파·spread·갭·추격 | 정보/추세 지속 가설과 허용 가격에서 순edge가 남음 |
| breakout와 confirmation | 실패 초기 일부 회피 | 확인이 늦어져 payoff 소멸 | 실패 감소 이익이 비싸진 진입·미체결 손실보다 큼 |
| retest | 명확한 무효화·좋은 가격 | 강한 종목 놓침, 실패하는 자리만 체결 | 체결된 하위집합의 순edge를 따로 평가 |
| staged entry | 불확실할 때 작게 시작하고 새 증거에 확대 | 분할 수수료, 초기 손실 leg 누적 | 단계마다 독립적 정보 증가와 전체 위험 예산 유지 |
| volatility expansion | 압축 해소의 발화 시점 포착 | 뉴스 급변·spread 확대를 추세로 오인 | 방향 수용·청산 유동성·상위 구조가 동반 |
| volume와 RS confirmation | 가격 움직임의 참여·시장 대비 강도 확인 | 같은 momentum 정보를 중복 가산 | 가격만 쓴 기준 대비 추가 예측/체결 가치가 확인됨 |
| failed breakdown/reclaim | 강제매도 후 수급 정상화 초입 | 실제 악재·하락 추세 지속 | 단순 싸짐이 아닌 reclaim·유동성 회복·논지 생존 |

일찍 사기와 늦게 사기의 절충은 고정 3분할 비율로 해결되지 않는다. `대기`, `스타터`, `확인 진입`, `취소`의 예상 총손익과 체결 조건을 비교한다. 스타터를 정보 수집 비용처럼 부를 때도 실제 손실위험이며, 미검증 알파에 실자본을 배정하는 구실이 될 수 없다.

### B7 Position Management와 Exit

**관리 목표는 현재 가격에서 앞으로 얻을 순가치를 보존하는 것**이다. 최초 진입가격은 회계·원위험·사전 계약의 기준이지만, 이후 좋은 보유인지 판단하는 유일한 기준이 아니다.

| 결정 | 제안하는 판단 | 피할 규칙 |
|---|---|---|
| Initial sizing | E의 공동 배분으로 결정; 구조 위험·갭·체결·자본 점유를 모두 반영 | 점수 A이면 무조건 크게 |
| Confidence sizing | 관측 신뢰, 확률 보정, 순edge 불확실성을 분리; 순edge의 보수적 범위가 개선될 때만 확대 후보 | LLM 확신·지표 합치기 개수를 배수로 사용 |
| Volatility sizing | 단위 수량의 정상 변동과 tail을 따로 계산; 변동성 감소만으로 명목이 폭증하지 않게 한도 유지 | 낮은 ATR로 계산한 큰 수량을 그대로 승인 |
| Pyramid / winner add | 새 HL·새 수용·실적 논지 강화 등 **새 사건** + 지금 가격의 양의 증분 edge + 공동 위험 재심사 | 이익 중이라는 이유만으로 자동 추가 |
| Retest add | 최초 계획의 총수량/손실 한도 안에서만, 원논지 유지와 retest 확인 뒤 허용 | 낮은 평단을 목표로 무한 leg 추가 |
| Partial profit | 수급 회복·사건 재평가처럼 유한한 목표형에서 잔여 edge와 비용으로 판단 | 추세형 전부에 동일 1R/2R 익절 |
| Trailing | 수익 발생 시간척도의 확정 구조를 사용; 새 swing의 **확정 시각** 이후만 반영 | 사후 저점을 해당 저점 발생 시점부터 알았던 것처럼 사용 |
| Break-even | 구조와 비용·갭을 함께 평가; stop이 평단 위여도 손실 가능성은 남음 | “공짜 포지션”으로 간주해 위험 한도에서 제외 |
| Time / capital occupancy | 예상 반응 시한이 지난 event·수급형에서 잔여 edge를 재심사; 추세형에는 기계적 날짜 만기 강제 안 함 | 모든 패키지에 같은 time-stop 또는 모든 시간 정보를 폐기 |
| Thesis deterioration | 구조·실적·RS·regime 악화의 심각도에 따라 추가 금지→감축→무효화 | 약한 부정 지표 하나로 매번 전량 청산 |
| Event risk | 이익의 발생 원인과 무관한 발표 갭이 예산을 초과하면 사전 감축; event 자체가 알파인 패키지는 별도 payoff | 어떤 패키지든 실적 발표를 무조건 피하거나 무조건 통과 |
| Reallocation | 현재 보유의 잔여 가치와 신규 후보의 비용 차감 가치를 같은 계좌에서 비교 | 최근 수익률 낮은 보유를 항상 팔고 상위 점수로 교체 |

추가진입을 세 가지로 명시한다. **계획 build**는 첫 진입 전에 정한 논지·최대 총위험·가격/확인 조건을 따른다. **winner pyramid**는 새로운 유리한 구조를 받은 뒤 새로운 자본 청구권을 낸다. **손실 물타기**는 원손실을 회복하거나 평단을 낮추기 위해 계획을 확장하는 행위이며 금지한다. 계획 build가 최초 체결가보다 낮을 수 있어도, 무효화선 후퇴·총위험 확대·실패 후 leg 증설은 허용하지 않는다. Crypto 현행 단계의 “가격이 내려갈수록 수량 증가 금지”는 별도로 보존한다.

청산 원인을 `비상 보호`, `논지 소멸`, `수익 원천 소진`, `포트폴리오 위험 감축`, `더 나은 기회로 이동`으로 구분한다. price·structure·volatility·time·catalyst·regime·RS는 이 판단의 관측값이다. 관측값 일곱 개를 모두 충족해야만 탈출하는 AND gate를 만들지 않는다.

현재 Stock의 보유시간 폐지·구조 관리 계약에 time-based 재평가나 family별 청산을 추가하려면 별도 전략 정책 변경이 필요하다. 기존 내부 연구가 고정 익절에 우호적이지 않았으므로 고정 익절의 전면 복원은 권하지 않는다. event의 가치 소멸과 계좌의 기회비용을 연구 대상으로 분리하는 것이 우선이다.

## C CRYPTO MASTER ARCHITECTURE

### C1 전체 흐름

`MARKET STATE → REGIME → OPPORTUNITY MAP → SCENARIO → STRATEGY ACTIVATION → TRIGGER → 공동 자본 배분 → ENTRY → POSITION MANAGEMENT → EXIT / DEACTIVATION → 자본 재배치`

**제안.** `Regime → Eligible family`가 먼저 가능한 수익 원천을 좁히고, 지도상의 구체적인 사건에서 시나리오를 만든다. 시나리오가 실제 조건을 충족할 때만 해당 패키지를 arm한다. 이 두 단계는 충돌하지 않는다. 앞의 eligibility는 거래 자격이고, 뒤의 activation은 구체적 기회의 발화 준비다.

현재 지지/저항 카드와 recipe는 재사용한다. **중심 논지는 C1/C2 추세 지속으로 좁히고, 더 긴 논지의 시간척도와 빠른 발화·체결 시계를 분리한다.** 예를 들어 H4/D1 논지와 장중 발화를 결합하는 것은 이식할 설계 후보이지, 외부 연구가 그 봉 주기의 최적성을 증명했다는 뜻은 아니다. Man AHL의 일간 추세 결과를 우리 1분 카드의 edge로 간주하지 않는다. 새 국면 이름마다 executor나 관리 엔진을 복제하지 않는다. kill·CORE 심볼·reduce-only·no-retreat·중복/복구 계약은 그대로다.

### C2 조합 가능한 Market State

TREND_EXPANSION·SHORT_SQUEEZE·ROTATION은 동시에 성립할 수 있다. 서로 배타적인 12개 라벨 중 하나를 찍으면 중요한 차이가 사라진다. 다음 상태 벡터를 사용하고, 실제 거래에 필요한 조합만 패키지의 eligibility에 선언한다.

| 축 | 상태 표현의 예 | 매매에 쓰는 이유 |
|---|---|---|
| 방향·구조 | UP / DOWN / BALANCE / TRANSITION, 구조 건강·성숙 | 추세 지속과 균형 회귀를 분리 |
| 변동성 경로 | COMPRESSION / NORMAL / EXPANSION / SHOCK | 조용한 시장의 큰 명목과 급변의 꼬리위험을 구분 |
| 유동성 | HEALTHY / THIN / DISLOCATED / UNKNOWN | 같은 패턴의 실제 체결·청산 가능성을 구분 |
| 포지셔닝 압력 | BALANCED / LONG_CROWDED / SHORT_CROWDED / DELEVERAGING / UNKNOWN | 정상 수요, 신규 레버리지, 강제청산 흐름의 경쟁 설명을 유지 |
| 시장 참여 | BTC_LED / BROAD / ALT_ROTATION / NARROW / UNKNOWN | BTC 추세와 알트의 상대 기회를 구분 |
| 사건·연결성 | 예정 macro/event, venue 이상, cross-asset risk shock | 독립처럼 보이는 종목의 공통 급변을 평가 |

`TREND_EXHAUSTION`, `PANIC`, `RECOVERY`, `BREAKOUT` 등은 이 벡터와 관측 사건을 요약하는 파생 표현이다. 예컨대 price impulse와 OI 감소만으로 SHORT_SQUEEZE를 확정하지 않는다. 강제매수 가설, 신규 현물 수요 가설, 거래소 간 이동 가설을 함께 유지한다.

국면 변경은 확정 사건·지속성·데이터 신선도로 판단하고, 경계 왕복에는 hysteresis를 둔다는 연구 원칙을 세운다. 구체적 기간·threshold는 사전 근거 없이 정하지 않는다. 느린 자본환경, 중간 추세, 빠른 체결 사건의 시계를 분리해 1분 노이즈로 전체 국면과 전략을 반복 반전시키지 않는다.

### C3 입력별 역할과 한계

| 입력 | 제안하는 소비 지점 | 현행 정적 확인 범위와 해석 한계 |
|---|---|---|
| BTC/ETH 가격·실현변동·거래량 | 방향·전환·volatility risk·알트 조건 | 가격/봉·구조·추세 경로 확인. 추세 지속성 자체의 수익은 별도 검증 |
| implied volatility·options | 예상 사건 위험·tail scenario | BTC/ETH options context reader 확인. IV는 방향 예측이 아니며 risk premium 포함; OI만으로 dealer net gamma를 확정할 수 없음 |
| funding | 예상 보유비용·crowding 경쟁 가설 | cost/checkpoint·RF4 경로 확인. 직전 정산값, 다음 예상값, 실제 정산값을 구분; 높은 funding 단독 역추세 진입 금지 |
| basis / spot-perp divergence | 가격 발견 주체·수급 왜곡·carry 후보 | premium/cross-venue reader 확인. 무기한 premium과 만기 선물의 연율 basis는 다른 변수; 기준 현물·통화·시각 차이 통제 |
| OI | 총 미결제위험 변화·가격과의 관계 | 공개 OI·positioning·aggregate reader 확인. 계약/코인 단위와 달러 환산을 구분; 가격 상승으로 늘어난 USD OI를 신규 계약 증가로 오인 금지 |
| liquidation | cascade / exhaustion의 조건부 증거 | liquidation context 경로 확인. 피드 누락·표본화·거래소 coverage 미확인 시 전체 시장 청산량으로 해석하지 않음 |
| orderbook·CVD·OFI | 체결 방식·추격 제한·회복 확인 | micro와 SCOUT routing 확인. 보이는 호가가 체결 의지와 같지 않고 취소·선행 움직임·지연에 민감 |
| stablecoin supply/flow | 느린 유동성 환경 | supply context 확인. 발행·체인 이동·거래소 유입을 즉시 매수 수요로 치환하지 않음 |
| dominance·alt breadth | 전파·회전의 폭 | 이번에 별도 전시장 breadth의 생산자→거래 소비 전체 경로는 확인하지 않음. CORE 5의 폭을 전체 alt breadth로 부르지 않음 |
| cross-asset correlation·macro | 공통 shock·event eligibility | macro calendar/regime 경로 확인. 옵션·거시 정보는 발표/관측 당시 가용시각과 정정 이력 필요 |

새 데이터의 기본 채택 순서는 “수집 가능”이 아니라 **기존 판단을 어떤 경우에 바꾸며, 그 변경이 비용 후 순가치를 추가하는가**다. 기본 가격 패키지에는 불필요한 외부 자료를 required로 만들지 않는다. 파생 압력이 핵심인 패키지는 OI/funding이 없을 때 price-only 신호로 조용히 대체하지 않고 해당 패키지만 미준비로 둔다.

### C4 Regime과 family 적격성

| 조건부 시장 모드 | 적격 후보와 이번 채택 수준 | 피해야 할 행동 |
|---|---|---|
| 건강한 추세 + 유동성 정상 | C1/C2 중심; C6은 심볼 선택 조건으로 흡수 | 단순 과매수 역추세, 같은 BTC beta 중복 확대 |
| 압축 + 넓은 참여 + 아직 과도하지 않은 포지셔닝 | C1 양방향 breakout 준비; 발화 전 대기 | 압축만 보고 방향 선결정, 저변동성만으로 고레버리지 |
| 균형 + 안정 유동성 + event 없음 | 기본값 대기; C5의 국소 경제성이 확인된 경우만 예외 | 박스 중간 진입, 추세 전환 때 반복 물타기 |
| squeeze / cascade 진행 | C3는 제한적 후보; 기본 엔진에 강제 포함하지 않음 | funding 극단만 보고 즉시 반대매매 |
| deleveraging 후 reclaim + 유동성 회복 | C4 보류 후보; 회복 관측 자체와 진입 승격은 구분 | 청산량 최대 순간의 무조건 저점 매수 |
| 추세 소진 + perp 주도 괴리 + 실패 확인 | C7 독립 방향 전략 보류; 우선 기존 추세 위험 재평가 | 높은 OI·funding을 방향 정답으로 사용 |
| BTC 안정/상승 + 알트 상대강도 확산 | C6을 같은 추세 예산 내 표현 선택에 사용 | CORE 종목 수만으로 독립 기회라고 주장 |
| 가격/시각/호가 불량 또는 공통 shock 예산 초과 | 신규 위험 NO TRADE, 기존 보호 유지 | 결측을 정상/0으로 채워 진입 |
| 양 leg의 실행·보관·증거금 계약이 검증된 carry 환경 | C8 연구 적격 검토 | 현행 단일 방향 perp 경로에서 arbitrage라고 부르기 |

family를 허용한다는 것은 거래를 강제한다는 뜻이 아니다. setup·trigger·비용·공동 자본 제약을 모두 통과해야 한다. 반대로 큰 변동성만으로 모든 패키지를 끄지 않는다. 일부 강제 흐름형은 그런 환경을 수익 원천으로 삼지만, 청산 가능한 위험량이 극히 작거나 0일 수 있다.

### C5 조건부 시나리오와 진입 가설

동일 심볼에서 다음과 같은 조건부 책을 유지한다. 가격 레벨은 미래 예측값이 아니라 관측 사건을 판단할 구역이다.

| 관측 IF | 경쟁 해석과 확인 | THEN |
|---|---|---|
| 저항 돌파만 발생 | 일시적 quote 이동·유동성 공백·정보 반영을 구분 못함 | 관찰; 단독으로 확대하지 않음 |
| 돌파 + 거래 참여 증가 + spot에서도 수용 | 지속적 수요라는 **가설** | C1 적격 후보; cap에서 net payoff 재계산 |
| 돌파 + native-unit OI 증가 | long과 short 계약이 함께 늘어난 것; 공격 주체는 별도 정보 필요 | 방향 확정이 아닌 leverage expansion 증거 |
| 돌파 + OI 증가 + funding/premium 확대 + spot 약함 | 과열·혼잡이라는 **가설**, 강한 추세의 정상 현상일 수도 있음 | 추격 대기/크기 재평가; C7은 실패 확인 후만 |
| 돌파 + OI 감소 + 강제청산 흐름 | 포지션 청산 주도 squeeze라는 **가설** | C3의 짧은 수명·유동성 조건 적용; C1과 별도 관리 |
| 하락 cascade 후 reclaim + spread/depth 회복 | forced flow 종료라는 **가설** | C4 후보; 새로운 저점은 즉시 반증 후보 |
| 경계 실패 없이 박스 유지 | 균형 지속이라는 **가설** | C5가 경계에서만 arm; C1은 breakout 확인 전 대기 |
| 신선한 데이터 부족·목표 여지 부족·공동 손실 과다 | 어느 방향이든 지금 거래할 경제적 근거 부족 | NO TRADE |

각 THEN에는 trigger, entry zone, confirmation, invalidation, 초기/추가 위험, target logic, 예상 비용과 payoff 범위를 기록한다. 이 표는 조건부 해석을 정리한 명세이며, C3/C4/C5/C7의 활성화 결정이 아니다. OI·funding·청산 조합의 방향성 edge는 확인되지 않았으므로 기본 엔진에서는 위험·비용 설명으로 제한한다. 실제 선택을 바꿀 좁은 근거가 생길 때 G의 전이 확인으로 다룬다.

**체결 선택 문제:** maker 주문은 수수료를 줄여도 불리하게 돌아온 기회만 체결할 수 있다. `P(fill) × E[net payoff | fill]`과 놓친 기회의 대체가치를 함께 본다. aggressiveness 변경은 구현 과제가 아니라 연구 대안이며, 현행 Crypto의 maker-only 계약을 자동 변경하지 않는다. 현행 체결 제약에서 edge가 사라지는 패키지는 실행 부적격으로 남긴다.

### C6 24시간 캠페인 관리

가격·레버리지·시간 위험을 따로 관리한다. 단위 위험은 가격 변동뿐 아니라 mark/index 괴리, 급변 spread, 거래소 중단, 펀딩 경로, 보호 실패 중 손실을 포함한다. 최대 레버리지가 계산됐다는 이유로 그만큼 위험을 늘리지 않는다. 심볼별 증거금은 다른 심볼의 미실현 이익으로 즉시 이동 가능하다고 가정하지 않는다.

관리의 공통 우선순위는 기존 커널대로 보호·무효화·위험 감축을 먼저 둔다. 수익 관리만 family별로 다르게 연구한다.

| family의 수익 원천 | 유지/추가의 근거 | 종료/축소의 근거 |
|---|---|---|
| C1/C2 추세 지속 | 새 지지 수용·건강한 pullback 이후 재개, 추가량의 순edge | 추세 thesis 실패, 잔여 기대값 악화, funding 누적이 우위 소모 |
| C3 강제 흐름 지속 | 강제 흐름과 가격 수용이 아직 지속 | impulse 소진·spot 비동조·호가 급반전; 영구 추세로 자동 승격 안 함 |
| C4/C5 유동성 회복/균형 복귀 | 되돌림 목표까지 남은 순여지 | 정상 가치 구역 도달·반전 실패·국면이 방향성으로 전환 |
| C6 상대강도·전파 | beta 제거 후 강도 유지·참여 확산 | BTC shock, residual leadership 소멸, 혼잡한 한 cluster로 집중 |
| C7 파생 왜곡 해소 | spot/perp 관계 정상화가 아직 진행 | 괴리 정상화, fundamental flow로 재해석, carry 비용 역전 |
| C8 carry | 양 leg·hedge·담보·예상 수취 비용의 계약 유지 | 순carry 소멸, hedge 실패, funding 반전, venue/collateral 위험 |

winner pyramid는 좋은 신규 진입과 같은 비교를 받는다. stop 상승으로 초기 손실이 상쇄돼도 **현재 평가자산에서의 반납 위험**은 살아 있다. 펀딩 수취로 명목위험을 덮거나 수취 금액을 무위험 이익으로 선반영하지 않는다.

24/7의 장점이 무인 상태의 무한 위험 허용이 되어서는 안 된다. 사건·데이터 품질·보호 부채가 달라졌을 때 관리하며, 이유 없이 매 틱 정책을 재선정하지 않는다. 새 주말 상주 프로세스나 추가 collector를 이번 연구의 산출물로 요구하지 않는다.

## D ALPHA PACKAGE LIBRARY

아래 14개는 **연구용 패키지 명세**다. 독립 알파 14개라는 주장이 아니다. Stock S1/S2와 Crypto C1/C2 등은 실행 변형·고상관 후보이며, 관련 family의 같은 위험 예산을 공유한다. 숫자 상관은 측정하지 않았으므로 전부 경제적 노출에 근거한 가설이다. 기존 이름을 바꾸는 것으로 승격하지 않는다.

공통적으로 MARKET은 거래 허용 범위를, REGIME은 경제적 적격성을, REQUIRED DATA는 필수 자료를 뜻한다. 모든 패키지는 비용·가용시각·현행 안전/집행 계약을 통과해야 한다. 다음의 `왜 edge가 있을 수 있는가`는 실전 수익 입증이 아니다.

### D1 S1 구조 돌파와 추세 확장

| FIELD | 연구 명세 |
|---|---|
| NAME | S1 Structural Breakout and Trend Expansion |
| MARKET | KR/US 주식, 유동성 적격 long; 현행 S04와 가장 가까운 후보 |
| ALPHA SOURCE | 공급 소화 후 가격 지속·새 정보의 점진적 반영 |
| REGIME | 건강한 추세·확산 또는 독립적으로 강한 leader; 유동성 정상 |
| SETUP | 베이스·변동성 수축·overhead supply 여유. accumulation은 가격/거래량의 가설적 해석 |
| TRIGGER | 경계 돌파 후 수용·참여·RS 유지. VCP와 volume expansion은 같은 패키지의 setup/확인 |
| ENTRY | 즉시/확인/첫 retest 중 체결 조건부 순가치가 가장 나은 방식 |
| INVALIDATION | 경계 복귀의 합의된 실패 사건, 베이스 붕괴, 핵심 기업 사실 훼손 |
| POSITION MANAGEMENT | 작게 시작할 수 있으나 고정 비율 아님; 구조 확정 후 winner add; 오른쪽 꼬리 보존 |
| EXIT | 구조 실패·공통 위험 감축; 기계적 초기 분할익절은 기본 가정으로 두지 않음 |
| WHY EDGE MAY EXIST | 투자자 반응 지연·추세 추종 자금. 광범위한 추세 연구는 동기이며 개별주 돌파의 직접 증거는 아님. [Time Series Momentum](https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum) |
| FAILURE MODE | false breakout, 추격, 저유동성, 급반등 때 리더 교체 |
| REQUIRED DATA | PIT OHLCV·기업행동·시장/섹터 RS·spread/유동성·event calendar |
| CORRELATION WITH OTHER PACKAGES | S2/S4와 높을 가능성; C1과도 risk-on shock 공유 가능 |

### D2 S2 추세 눌림과 리테스트

| FIELD | 연구 명세 |
|---|---|
| NAME | S2 Trend Pullback and Retest |
| MARKET | KR/US 주식 long |
| ALPHA SOURCE | 지속 추세 안의 일시적 매도 압력; S1과 같은 가격 지속 계열 |
| REGIME | 추세 생존·구조 건강, panic이 아닌 조정 |
| SETUP | 돌파 후 지지 전환 또는 질서 있는 눌림; 이전 상승 폭만으로 적격 판단 안 함 |
| TRIGGER | 지지 reclaim·매도 압력 둔화 후 재개, RS 악화 중단 |
| ENTRY | 지지 구역 회복 또는 재돌파; 낮아진 가격만 보고 resting buy하지 않음 |
| INVALIDATION | 원지지/추세 무효화, 기업 악재, RS 악화가 주도력 상실을 뜻하는 경우 |
| POSITION MANAGEMENT | 최초 build와 winner retest add를 분리; 확인마다 총위험 재계산 |
| EXIT | 추세 논지 실패; 현재 잔여 payoff가 대체 기회보다 약하면 비용 감안 교체 |
| WHY EDGE MAY EXIST | 일시적 liquidity demand 뒤 추세 재개 가능성. S1 대비 체결 개선은 **미검증** |
| FAILURE MODE | 추세 반전의 첫 하락을 눌림으로 오인; 돌아오지 않는 강한 종목 놓침 |
| REQUIRED DATA | 확정 swing·OHLCV·RS·거래량·공시/event·체결비용 |
| CORRELATION WITH OTHER PACKAGES | S1과 높은 동일원천 상관 예상; 별도 분산 예산 부여 금지 |

### D3 S3 실적과 촉매 재평가

| FIELD | 연구 명세 |
|---|---|
| NAME | S3 Earnings and Catalyst Repricing |
| MARKET | KR/US 실적 전망 수정·공개 발표 이후 주식 long; 실적 전 방향 베팅은 별도 연구 |
| ALPHA SOURCE | 새로운 이익 전망·실적·가이던스·확정 촉매에 대한 정보 반영 지연 |
| REGIME | 시장이 좋은 실적을 실제 가격으로 보상하는 환경; 극단적 공통 유동성 충격 제외 |
| SETUP | 당시 EPS/이익 전망의 개선 또는 발표 surprise; 서로 다른 측정치를 구분하고 이미 가격에 반영된 기대를 확인 |
| TRIGGER | 수정 정보 공개 후 가격 수용·동종 대비 강도·구조 재개; 발표형은 gap/핵심 구역 유지와 매도 흡수 |
| ENTRY | 지속적인 전망 수정형은 S1/S2 구조 진입과 결합; 발표형은 최초 반응/첫 눌림의 비용·잔여 여지 비교 |
| INVALIDATION | 가이던스 해석 반전·일회성 실적·희석·발표 가격 구역 실패 |
| POSITION MANAGEMENT | 반영되지 않은 정보가 남는지 평가; 단기 price noise와 촉매 소멸 구분 |
| EXIT | 재평가 완료, 다음 정보가 논지 반증, 사전 정의한 정보 반영 시한 이후 잔여 edge 소멸 |
| WHY EDGE MAY EXIST | 주의력 제한과 지연 반응의 과거 증거. 동시에 liquidity risk 보상 설명도 있어 순알파로 단정 불가. [DellaVigna–Pollet](https://www.nber.org/papers/w11683), [Sadka](https://www.sciencedirect.com/science/article/abs/pii/S0304405X05001819) |
| FAILURE MODE | consensus 소급 사용, 장전/장후 시각 오류, 이미 다 반영된 gap, 거래정지·갭 손절 |
| REQUIRED DATA | 수정/발표 당시 원문·최초 공개/수신시각·PIT estimates/가이던스·가격·spread; 연간 EPS SUE와 전망 수정은 별도 변수이며 서로 조용히 대체하지 않음 |
| CORRELATION WITH OTHER PACKAGES | S1과 추세 노출 겹치지만 사건 발생은 일부 독립 가능; 실적 시즌·섹터별 손실은 군집 |

### D4 S4 섹터 리더와 잔차 모멘텀

| FIELD | 연구 명세 |
|---|---|
| NAME | S4 Sector Leadership and Residual Momentum |
| MARKET | KR/US 주식 단면 선택 long; short leg는 현행 범위 밖 |
| ALPHA SOURCE | 지수/섹터 beta를 제외한 상대적 정보 확산과 자금 이동 |
| REGIME | leadership 지속, 충분한 단면 dispersion; 급반등 리더 교체에는 축소 검토 |
| SETUP | 단순 시장 상승을 넘어선 강도, 섹터 내부 확인; quality momentum은 별도 전략 수가 아닌 검증할 conditioning |
| TRIGGER | 강도 순위가 의미 있게 유지되며 구조적 진입 기회 도달 |
| ENTRY | 횡단면 순위만으로 즉시 매수하지 않고 구조·비용·event와 결합 |
| INVALIDATION | residual leadership 붕괴, sector reversal, 공시/자금조달 위험 |
| POSITION MANAGEMENT | leader는 유지, 작은 순위 변동은 turnover band 안에서 무시; winner add도 sector stress 제한 |
| EXIT | 잔차 우위 소멸과 교체 편익이 비용을 넘음, 또는 구조/논지 실패 |
| WHY EDGE MAY EXIST | 가격 지속과 느린 자금 재배분 가설; quality 가산의 현행 경제성은 재검증 대상 |
| FAILURE MODE | beta를 알파로 오인, 모델 window 민감도, crowded winners의 동시 반전. [Momentum Crashes](https://www.nber.org/papers/w20439) |
| REQUIRED DATA | PIT 구성종목·상폐·기업행동·섹터·일봉·재무 최초 공개시각·유동성 |
| CORRELATION WITH OTHER PACKAGES | S1/S2와 높을 가능성; 제거 후 residual 상관과 동시 tail로 판정 |

### D5 S5 강제매도 이후 회복

| FIELD | 연구 명세 |
|---|---|
| NAME | S5 Liquidity Shock Reclaim |
| MARKET | KR/US 주식 long; 급락주 전체를 대상으로 하지 않음 |
| ALPHA SOURCE | 비정보성 매도·일시적 유동성 왜곡의 해소라는 가설 |
| REGIME | shock 뒤 유동성 회복; 기업 가치 훼손/지속 하락 추세와 구분 |
| SETUP | volume/price dislocation, 실패한 breakdown, 사전 가치/구조 구역에서 가격 복귀 |
| TRIGGER | reclaim 유지·매도 압력 완화·실제 거래 가능 spread 회복 |
| ENTRY | 복귀 확인 후 제한 구역; 단순 oversold 지표 진입 금지 |
| INVALIDATION | 새 저점·reclaim 실패·악재가 일시 수급 설명을 부정 |
| POSITION MANAGEMENT | 회복 목표가 유한하므로 잔여 여지 감소 때 부분 실현 검토; 손실 추가 금지 |
| EXIT | 정상 거래 구역/예상 회복 목표 도달, 회복 시한 실패, 논지 무효 |
| WHY EDGE MAY EXIST | 다른 참가자의 즉시 현금 수요를 인수하는 대가. 정보성 매도와 구분 가능해야 하며 **전략 edge 미검증** |
| FAILURE MODE | value trap·거래정지·하한 잠김·회복처럼 보이는 하락 중 반등 |
| REQUIRED DATA | 공시/event·가격/거래량·spread/depth 가능한 범위·거래정지/가격제한·PIT 기업 품질 |
| CORRELATION WITH OTHER PACKAGES | 정상시 S1과 낮을 수 있어도 panic 때 공동 손실 가능; 단순 역상관 가정 금지 |

### D6 S6 기업 현금흐름 변화와 구조 전환

| FIELD | 연구 명세 |
|---|---|
| NAME | S6 Fundamental Transition with Price Acceptance |
| MARKET | KR/US 주식 long; 장기 보유는 결과이며 별도 무손절 축적 계정 아님 |
| ALPHA SOURCE | 지속 현금창출·자본배분·사업 변화가 기대에 덜 반영됐다는 가설 |
| REGIME | 해당 cash-flow/factor가 보상받을 환경; 생존·조달 위험이 낮은 종목 |
| SETUP | 반복 가능한 실적/현금흐름 개선 + 장기 공급 소화; 싸다는 이유만으로 매수 안 함 |
| TRIGGER | 공개된 변화 이후 가격의 구조 전환/수용; S1과 동일 사건이면 하나로 병합 |
| ENTRY | 구조 기반 위험 정의와 분할 가능량; 기존 별도 ACCUMULATE 경로를 자동 복원하지 않음 |
| INVALIDATION | cash-flow 논지·경영/자본배분 사실 반증 또는 구조/보호 계약 실패 |
| POSITION MANAGEMENT | 새로운 사업 증거와 가격 구조로 유지; 품질이 좋다는 이유로 stop 확대 금지 |
| EXIT | 기대 재평가 완료, fundamental thesis 훼손, 위험 대비 잔여 가치 열위 |
| WHY EDGE MAY EXIST | 장기 정보 해석·투자자 지평 차이. 기존 Stock 연구는 재무를 관측/거르개로 쓰는 제한적 근거이며 **독립 알파 여부 미검증** |
| FAILURE MODE | 미래 재무 소급, 저평가 함정, 긴 자본 점유, 좋은 기업과 좋은 가격 혼동 |
| REQUIRED DATA | PIT 재무·공시·희석·부채/현금흐름·기업행동·가격/RS·해석의 출처 |
| CORRELATION WITH OTHER PACKAGES | S1/S4와 상당히 겹칠 수 있음; 사건·잔차 손익이 다르지 않으면 conditioning으로 흡수 |

### D7 C1 추세 지속과 변동성 확장

| FIELD | 연구 명세 |
|---|---|
| NAME | C1 Directional Continuation and Expansion |
| MARKET | CORE 5 perp의 paper-shadow long/short |
| ALPHA SOURCE | 방향성 가격 발견과 참여 확대의 지속 |
| REGIME | 건강한 추세 또는 compression 후 수용; liquidity 정상 |
| SETUP | 구조 경계·공급/수요 구역·남은 여지; 폭발적 leverage crowding은 별도 해석 |
| TRIGGER | breakout/acceptance·거래 참여, 필요한 경우 spot 동조 |
| ENTRY | 허용 cap의 확인/retake; maker 체결 조건부 edge가 남는 경우만 |
| INVALIDATION | 돌파 실패·pair 사건·고정된 thesis/비상선 |
| POSITION MANAGEMENT | trend runner·구조 retest 후 추가; funding-adjusted 잔여 가치 확인 |
| EXIT | thesis death·추세 구조 실패·공동 위험 감축 |
| WHY EDGE MAY EXIST | 추세와 crypto momentum의 문헌적 동기; CORE 5와 짧은 TF의 수익성은 미검증. [Crypto risk factors](https://www.nber.org/papers/w25882) |
| FAILURE MODE | range whipsaw, 과열 추격, maker adverse selection, 시장 전체 반전 |
| REQUIRED DATA | OHLCV·유동성/거래·funding 비용·mark/index; spot/OI는 선언된 경우만 필수 |
| CORRELATION WITH OTHER PACKAGES | C2/C6와 높음; 같은 방향 CORE 5를 한 beta cluster로 먼저 취급 |

### D8 C2 추세 눌림 재개

| FIELD | 연구 명세 |
|---|---|
| NAME | C2 Trend Pullback Resume |
| MARKET | CORE 5 perp paper-shadow long/short |
| ALPHA SOURCE | C1과 같은 지속 원천의 가격·체결 대안 |
| REGIME | 건강한 추세, leverage 정리가 구조 파괴까지 가지 않은 경우 |
| SETUP | 이전 경계의 지지/저항 전환, 질서 있는 pullback |
| TRIGGER | retest 유지 뒤 가격/flow 재개 |
| ENTRY | 회복 구역에서 제한가; 내리는 가격에 자동 수량 확대 없음 |
| INVALIDATION | retest 실패·원논지 무효·비상선 |
| POSITION MANAGEMENT | 신규/기존 캠페인 추가 중복 방지; 새로운 구조 증거 이후만 추가 |
| EXIT | 구조 실패 또는 수익 원천의 약화로 잔여 순가치 소멸 |
| WHY EDGE MAY EXIST | 지속 추세 안의 일시적 재고 정리. C1 대비 우월성은 체결 포함 비교 가설 |
| FAILURE MODE | 강한 추세 미체결, 실패한 pullback만 체결, 추세 반전 오인 |
| REQUIRED DATA | 확정 구조·거래·book 가능한 범위·funding·동일 캠페인 상태 |
| CORRELATION WITH OTHER PACKAGES | C1과 별도 알파로 세지 않음; C6와 BTC beta 공유 |

### D9 C3 강제청산 흐름의 지속

| FIELD | 연구 명세 |
|---|---|
| NAME | C3 Squeeze and Liquidation Continuation |
| MARKET | CORE 5 perp paper-shadow; 현행 체결 제약으로 포착 가능한 구간만 |
| ALPHA SOURCE | 강제매수/매도와 얇은 유동성의 상호작용 |
| REGIME | SHORT_SQUEEZE / LONG_SQUEEZE / LIQUIDATION 진행, 유동성은 최소 실행 가능 |
| SETUP | 포지셔닝 압력·임계 구조 접근·flow 변화; 사전 crowding 단독 진입 아님 |
| TRIGGER | 경계 돌파와 강제 흐름의 실제 가격 수용; OI 감소는 보조 가설 |
| ENTRY | chase cap 안에서만; event보다 체결/판정이 느리면 NO TRADE |
| INVALIDATION | impulse 실패·기준 가격 회복·예상 forced flow 미발생 |
| POSITION MANAGEMENT | 긴 추세와 구분해 위험 작게 제한; 위로 멀어진 가격에서 무조건 불타기 금지 |
| EXIT | 강제 흐름 소진·반대 reclaim·유동성 악화, 비용 후 잔여 추진력 소멸 |
| WHY EDGE MAY EXIST | 비재량 주문이 단기 가격을 밀 수 있다는 경제적 가설; OFI 문헌은 단기 가격관계의 동기일 뿐 이 패키지 증거 아님. [Cont 등](https://arxiv.org/abs/1011.6402) |
| FAILURE MODE | 이미 끝난 청산을 뒤늦게 탐지, feed 누락, 초대형 slip, 반전 tail |
| REQUIRED DATA | 가용시각 있는 liquidation/거래·native OI·mark/index·spread/depth·venue 상태 |
| CORRELATION WITH OTHER PACKAGES | 진행 중 C1과 같고 종료 시 C4와 반대일 수 있음; 같은 event budget 사용 |

### D10 C4 청산 후 반전과 실패한 돌파

| FIELD | 연구 명세 |
|---|---|
| NAME | C4 Post Liquidation Reclaim |
| MARKET | CORE 5 perp paper-shadow long/short |
| ALPHA SOURCE | 강제 흐름 소진 뒤 일시 가격충격 회복 |
| REGIME | DELEVERAGING 이후 RECOVERY, 또는 squeeze 실패 후 정상화 |
| SETUP | 과도한 excursion·레벨 밖 체류 실패·반대편으로 reclaim |
| TRIGGER | reclaim 유지 + liquidity 회복 + 추세적 악재 설명 약화 |
| ENTRY | 회복 확인 후 짧은 무효화 구역; cascade 한복판 역추세 금지 |
| INVALIDATION | extreme 재돌파와 수용, reclaim 실패, 새로운 정보 shock |
| POSITION MANAGEMENT | 정상 가격 구역까지의 유한 payoff; 부분 실현 가능, 손실 중 추가 금지 |
| EXIT | 정상화 목표·구조 실패·반응 시한 만료 후 순edge 소멸 |
| WHY EDGE MAY EXIST | 가격 비탄력적 강제 주문의 종료. **청산 급증 뒤 반드시 반등한다는 증거는 없음** |
| FAILURE MODE | 진짜 재평가를 청산 오버슈트로 오인, 반등 후 두 번째 cascade |
| REQUIRED DATA | 가격·청산 coverage·거래/호가 회복·OI·spot/perp 동조·event |
| CORRELATION WITH OTHER PACKAGES | C3와 동일 사건, C5와 회귀 원천 공유; 위기 때 별도 hedge로 인정하지 않음 |

### D11 C5 균형 구역의 평균회귀

| FIELD | 연구 명세 |
|---|---|
| NAME | C5 Range Boundary Mean Reversion |
| MARKET | CORE 5 perp paper-shadow long/short |
| ALPHA SOURCE | 안정된 거래 균형 안의 일시 재고/주문 불균형 |
| REGIME | BALANCE·liquidity 정상·큰 예정 사건 없음 |
| SETUP | 반복 수용된 range 경계, 중앙까지 충분한 비용 후 여지 |
| TRIGGER | 경계 밖 실패·reclaim·흡수 확인; 단순 RSI 수준 아님 |
| ENTRY | 경계 근처의 제한 구역; 중앙 신규 진입 금지 |
| INVALIDATION | 경계 밖 지속 수용·새 방향성 정보·liquidity shock |
| POSITION MANAGEMENT | range 중앙/반대 경계의 잔여 기대값으로 감축; 손실 pyramid 없음 |
| EXIT | 정상 가치 구역 도달, range 무효화, funding/시간 비용이 우위 소모 |
| WHY EDGE MAY EXIST | 균형이 지속되는 동안의 유동성 제공 보상이라는 가설 |
| FAILURE MODE | 추세 시작 때 반복 손실, range 사후 선택, spread/수수료가 작은 여지 소모 |
| REQUIRED DATA | PIT range/volume profile·가격·호가/거래·funding·macro/event |
| CORRELATION WITH OTHER PACKAGES | 평시 C1과 다를 수 있으나 breakout shock에서 손실 집중; C4와 회귀 계열 |

### D12 C6 상대강도와 BTC 전파

| FIELD | 연구 명세 |
|---|---|
| NAME | C6 Residual Strength and BTC to Alt Transmission |
| MARKET | 거래 대상은 CORE 5만; 전시장 정보는 관측용 가능 |
| ALPHA SOURCE | 공통 BTC 움직임을 넘어선 차별적 수요와 자금 이동 |
| REGIME | BTC 안정/건강한 추세, 알트 참여 확산 또는 특정 독립 catalyst |
| SETUP | beta 조정 후 강도·현물 참여·교차 단면 순위 유지 |
| TRIGGER | 상대강도 유지와 해당 심볼 구조 trigger가 함께 충족 |
| ENTRY | 절대 구조와 상대 가치 모두 타당한 구역; relative strength만으로 고점 추격 안 함 |
| INVALIDATION | BTC shock·잔차 강도 붕괴·participation reversal |
| POSITION MANAGEMENT | cluster 총위험 아래 leader 집중; 미세 순위 변동은 turnover band 적용 |
| EXIT | 잔차 우위 소멸, 원논지 실패, 다른 후보의 증분 가치가 교체비용 초과 |
| WHY EDGE MAY EXIST | crypto 단면 momentum은 문헌적 동기. CORE 5만으로 넓은 단면 factor를 복제했다는 주장은 불가. [Liu 등](https://www.nber.org/papers/w25882) |
| FAILURE MODE | BTC beta를 독립 알파로 착각, 5개 중 순위 노이즈, crowded alt 동시 급락 |
| REQUIRED DATA | 시각 정렬한 CORE 가격/거래·rolling beta·funding·유동성; 넓은 breadth를 쓸 경우 PIT 관측 universe |
| CORRELATION WITH OTHER PACKAGES | C1/C2와 높은 공통 위험 가능; beta 제거 후에도 tail 공분산 확인 필요 |

### D13 C7 파생 포지셔닝 왜곡 해소

| FIELD | 연구 명세 |
|---|---|
| NAME | C7 Derivatives Dislocation Unwind |
| MARKET | CORE 5 perp paper-shadow의 방향성 거래; hedged carry와 구분 |
| ALPHA SOURCE | perp 주도 가격·funding/OI 혼잡이 정상화되는 조건부 움직임 |
| REGIME | TREND_EXHAUSTION 또는 spot 지지 없는 leverage expansion 뒤 실패 |
| SETUP | funding/basis의 과도함 + native OI/spot-perp 괴리; OI-price divergence를 별도 알파 수로 세지 않음 |
| TRIGGER | 구조 실패·reclaim·flow 전환 확인; 높은 funding만으로 short 금지 |
| ENTRY | 왜곡 정상화가 시작된 확인 구역; 예상 지급 funding을 비용에 반영 |
| INVALIDATION | spot 주도 지속 수요 확인·원방향 재수용·괴리 확대와 가격 지속 |
| POSITION MANAGEMENT | 정상화 여지와 funding 경로를 공동 평가; thesis 약화 시 추가 금지 |
| EXIT | 왜곡 정상화, 반대 구조 확인, tail/비용 예산 초과 |
| WHY EDGE MAY EXIST | 레버리지 수요와 제한된 arbitrage 자본의 상호작용. carry 연구가 intraday fade를 입증하지는 않음. [Crypto Carry 2025](https://cepr.org/publications/dp20719) |
| FAILURE MODE | 혼잡한 강세가 오래 지속, hedge용 OI 오독, 거래소별 환산/시차 오류 |
| REQUIRED DATA | funding 관측/정산 구분·perp premium·동시 현물·native OI·거래·구조·보유비용 |
| CORRELATION WITH OTHER PACKAGES | C4와 unwind 사건 중복 가능; C1에 대한 안정적 hedge라는 보장 없음 |

### D14 C8 양 leg를 갖춘 carry

| FIELD | 연구 명세 |
|---|---|
| NAME | C8 Hedged Basis and Funding Carry |
| MARKET | BTC/ETH 현물+파생의 **현행 계약 밖 연구 전용**; 실행/어댑터 추가 제안 아님 |
| ALPHA SOURCE | 레버리지 노출 수요·담보/시장 분절에 대한 자본 제공 보상 |
| REGIME | 순carry가 자금조달·수수료·hedge·stress 비용을 넘고 양 leg가 지속 운용 가능한 상태 |
| SETUP | 만기 basis carry와 무기한 funding carry를 구분; 후자는 미래 수취율이 고정되지 않음 |
| TRIGGER | 양 leg의 동시 실행 가능 가격·담보 여력·venue/custody 적격성 충족 |
| ENTRY | 두 leg를 하나의 경제적 포지션으로 평가; legging·부분체결 위험 포함 |
| INVALIDATION | hedge 실패·수취 funding 반전·담보 이동 불가·venue/보관 위험 |
| POSITION MANAGEMENT | delta와 담보를 각각 관리; 일시 basis 확대를 버틸 유동자본, leverage 제한 |
| EXIT | 만기 정산/순carry 소멸 또는 보호 필요; 양 leg 청산비용·시차 포함 |
| WHY EDGE MAY EXIST | 분절과 arbitrage 제약에 관한 실증 동기. 공짜 이자가 아니라 특정 위험의 대가. [Makarov–Schoar](https://mitsloan.mit.edu/cfi/trading-and-arbitrage-cryptocurrency-markets), [Schmeling 등 2025](https://cepr.org/publications/dp20719) |
| FAILURE MODE | 단일 leg 청산·담보 동결·거래소 부도·funding 역전·cash와 margin의 위치 불일치 |
| REQUIRED DATA | 양 leg 체결·정산·borrow/financing·담보·custody·거래소 규칙; 현재 정적 reader만으로 충족 판정 불가 |
| CORRELATION WITH OTHER PACKAGES | 평시 방향 beta는 낮아질 수 있으나 위기 때 유동성/venue tail 공유. basis와 funding 변형을 독립 알파 둘로 세지 않음 |

### D15 연구 범위와 중복의 처리

Stock의 trend continuation·structural breakout·volatility contraction/expansion·accumulation은 S1, pullback/retest는 S2, earnings drift·gap continuation·catalyst/event는 S3, relative strength·sector leader·cross-sectional/quality momentum은 S4, oversold reversal·failed breakdown·volume/price dislocation은 S5, 긴 기업 변화 논지는 S6가 담당한다. 같은 사건이면 S6도 S1의 conditioning으로 흡수한다.

Crypto의 trend/breakout/volatility expansion은 C1, pullback은 C2, squeeze는 C3, liquidation reversal/failed breakout은 C4, mean reversion은 C5, relative strength/cross-sectional momentum/BTC→alt 전파는 C6, funding·basis·OI-price divergence의 방향성 가설은 C7, 실제 양 leg carry는 C8에서 평가한다.

**독립성 판정:** 공통 요인 제거 후 손익 상관, 손실 동시 발생, 동일 사건/심볼 중복, holding overlap, 체결 유동성·담보 위험의 공통성을 함께 본다. 같은 가격열을 다른 지표로 읽어 나온 두 신호는 독립 표본이나 독립 알파로 세지 않는다. 14개를 모두 활성화하는 것이 목표가 아니다.

### D16 실제로 권하는 최소 목표 구성

| 시장 | 채택할 목표 구조 | 흡수·선별·보류할 부분 |
|---|---|---|
| KR Stock | S3 실적 전망 개선·재평가 + S4 상대/잔차 강도 선택 + S1/S2 구조 진입·추세 보유 | 같은 사건의 신호는 하나의 위험 예산. 실적 데이터 적격성이 확인되지 않으면 이 family만 미준비. S5/S6는 독립 개발 우선순위에서 제외 |
| US Stock | S1/S2 가격 지속, S4 잔차/섹터 선택, S3 실적 정보의 조합 | 가격·잔차·실적 momentum의 관련성을 인정. S5 반전과 별도 장기 S6는 핵심 밖 |
| Crypto | 더 긴 논지의 C1/C2 추세를 중심으로 funding·유동성 비용을 반영. C6은 같은 예산 내 심볼 선택 | C3/C4/C5/C7은 제한된 자료로 구체적 가치를 확인할 때만 추가 후보. C8은 현행 계약 밖. 수익 원천이 없는 range에서는 현금 |

이는 지금 활성화할 전략 목록이 아니다. **소수의 수익 원천과 그에 맞는 entry/management를 갖춘 목표 구조**다. 검증되지 않은 빈 family를 채워 전 장세에서 거래할 필요는 없다. 두 개만 근거가 남으면 두 개와 현금으로 운영하는 구조가 열네 개의 상시 신호보다 합리적이다.

## E CAPITAL ALLOCATION ENGINE

### E1 목적과 적용 경계

**제안하는 중심은 계좌별 기회 배분이다.** 장기 자산 증가를 목표로 하되, 허용할 수 없는 공동 손실·자금 고갈·강제청산은 제약으로 둔다. Sharpe, 승률, 거래 수, 항상 투자된 비율은 목적함수가 아니다. 현금도 다음 기회를 살 수 있는 유효한 선택이다.

Stock KR·US와 Crypto의 경제적 가정과 의사결정 형식은 공유할 수 있다. 그러나 각 계좌의 현금·담보·결제·통화·위험 예산은 따로 계산한다. 사용자 전체 자산의 공통 주식/달러/유동성 충격은 참고할 수 있어도, 계좌 합산 NAV로 주문 크기를 정하거나 자금을 이동하는 것은 현행 계약 밖이다.

투자자 전체의 Stock/Crypto 자본 비중까지 설계한다면 **느린 계좌 예산 결정과 빠른 계좌 내부 배분을 분리**한다. 전자는 각 계좌의 추가 자본으로 얻을 순가치, 공동 tail, 환전·결제·자금 회수 시간과 최소 유동자본을 비교한다. 후자는 이미 배정된 자본 안에서 현재 기회를 경쟁시킨다. 자금이 실제 이동·정산되기 전에 양쪽 계좌가 같은 자본을 사용한다고 가정하면 안 된다. 이 상위 예산·전체 자산 위험 제약은 합리적인 후속 정책 후보지만, 기존 계좌 분리 계약을 변경하는 별도 결정이며 이번 연구가 자동 이체나 계좌 간 거래 차단을 승인하지 않는다.

운용자본, 감내 가능한 낙폭, 최소 유동자본, 보유기간 선호가 주어지지 않았다. 따라서 “매번 1% 위험”, “최대 3배”, “DD 10%에서 중지” 같은 새 숫자를 만들지 않는다. 아래는 그 숫자가 결정된 뒤 일관되게 작동해야 할 배분 구조다.

### E2 자본 청구권의 비교 단위

진입 후보만 비교하지 않는다. 같은 결정 시점에서 `현금 유지 / 기존 보유 유지 / 일부 감축 / 완전 청산 / 신규 진입 / 계획 build / winner add`를 함께 본다. 보호가 필요한 청산은 이 경쟁에 밀려 지연되지 않는다.

| 입력 | 배분에 쓰는 의미 |
|---|---|
| 조건부 순손익 분포 | trigger 이후 **실제 체결 경로와 해당 관리·청산**을 포함한 손익; 이미 지급한 비용과 앞으로 발생할 비용을 구분 |
| 추정 불확실성 | 표본 독립성·국면 coverage·확률 보정·data drift; 신호 선명도나 주관적 confidence와 구분 |
| 수량별 비용·capacity | spread·impact·수수료·funding·borrow/financing·부분체결·청산시간; 수량에 선형이라고 가정하지 않음 |
| 자본 점유 | 현금/담보 예약과 예상 점유 경로, 정산·회수 지연, 다음 기회를 포기하는 비용 |
| 독립 위험 | 종목·섹터·테마·시장 beta·BTC beta·이벤트·유동성·venue/담보 공통성 |
| 손실 경로 | 정상 무효화 손실, 갭·거래정지·청산거리 축소·급격한 funding/유동성 악화의 손실 |
| 기존 승인·미체결 | 대기 주문과 UNKNOWN/취소 미확정의 자본·위험 청구; 확인 전에는 해제하지 않음 |

기대값을 쓸 수 있는 단순 예는 `E[순손익] = Σ p(path) × P&L(path, size)`다. 성공/실패 두 경우만으로 충분하다면 순이익 G와 순손실 L의 손익분기 확률은 `L / (G + L)`이다. 실제 패키지에는 갭·부분체결·시간경과·runner 등 더 많은 경로가 있으므로 이 식을 그대로 성공확률로 간주하지 않는다. 확률 근거가 없으면 필요한 손익분기 조건과 관측 가능한 범위까지 제시하고, 기대수익을 숫자로 만들어 배분하지 않는다.

다른 holding horizon을 비교할 때 단기 거래의 평균 R을 단순 연율화하지 않는다. 동일한 계좌 평가 구간에서 자본 점유·재진입 가능성·겹치는 기회·잔여 포지션을 반영해야 한다. 장기 추세의 오른쪽 꼬리와 단기 mean reversion의 높은 회전율 중 어느 쪽이 유리한지는 이 비교의 결과다.

### E3 배분 절차

1. **보호와 권한을 먼저 확정한다.** kill·심볼·거래 적격성·회계/복구·손절선 후퇴 금지·reduce-only·필수 입력의 유효성이 자본 기회의 우수성보다 우선한다.
2. **같은 사건을 합친다.** scanner·recipe·심볼 이름이 달라도 공통 thesis와 같은 손실 요인이면 공동 청구로 묶는다. 현재 보유와 중복되는 신규 카드도 포함한다.
3. **family별 기본 위험 예산을 둔다.** 검증 수준·손실 원천·유동성·허용 손실에 따라 느리게 정한 상한을 사용한다. 같은 family의 변형·여러 심볼이 예산을 복제하지 못하게 한다. 신호가 없으면 미사용 예산은 현금으로 남는다.
4. **수량을 위험으로 환산한다.** 구조 무효화·정상 변동·갭/급변·청산 유동성·증거금을 함께 보아 예산 안의 수량을 정한다. 낮은 변동성 하나로 수량이 폭증하지 않게 한다. 변동성 조절을 별도의 수익 예측기로 주장하지 않는다.
5. **가감은 제한한다.** 관측이 선명한 정도와 경제적 우위를 구분한다. 재현 가능한 우위·새 구조·수용 가능 비용이 있을 때만 기준량에서 확대하고, 중복·crowding·이벤트 위험에는 축소한다. 점수 차이가 추정오차보다 작으면 같은 수준으로 취급한다.
6. **공동 stress와 교체비용을 적용한다.** 신규 entry·winner add·hold·reduce·cash를 같은 계좌에서 본다. 기존 보유의 논지가 살아 있고 새 후보의 우위가 불명확하면 교체하지 않는다. 명목·손실·담보 한도는 기본 예산보다 우선한다.
7. **선택 수량을 기존 단일 승인·예약 경로로 보낸다.** 최신 snapshot, 실제 fill과 예약 대사를 유지한다. 거절을 다른 executor나 재시도 우회로 처리하지 않는다. 새 구조·비용·위험 여력처럼 의미 있는 사건에 재평가한다.

**앞선 안의 수정:** E2의 기대값은 경제성을 따지는 언어이며, 모든 카드의 성공확률과 평균 수익을 먼저 정밀 추정하라는 요구가 아니다. DeMiguel·Garlappi·Uppal의 비교는 복잡한 배분이 추정오차 때문에 단순 분산 기준을 일관되게 이기지 못할 수 있음을 보여준다. 따라서 처음부터 정밀 기대수익 최적화를 앞세우지 않는다. 이 연구가 모든 시장에서 균등 배분이 최선임을 증명한 것도 아니다. [공식 학술 초록](https://academic.oup.com/rfs/article-abstract/22/5/1915/1592901)

공개 `pysystemtrade`의 forecast→위험 환산→portfolio 계층은 이 분리의 구현 참고가 된다. 우리 시스템에서는 **기존 Rust 경계를 유지하면서 판단 원칙만 채택**한다. 외부 Python 스택·broker·기본 목표 변동성 수치를 복제하지 않는다. 정밀 기대값 배분은 향후 충분한 자체 증거가 있을 때 단순 기준보다 실질적으로 나은 경우에만 추가한다.

현재의 전액 승인/거절 계약을 조용히 “남은 돈만큼 잘라 승인”으로 바꾸면 안 된다. 수량 선택을 승인 **앞**에서 수행하고, 선택된 수량에 대해 기존 예약·거절 계약을 지키는 방향을 먼저 검토한다. Crypto의 고정 R0·stage 계약이나 Stock의 기존 계획 수량과 충돌하는 부분은 후속 정책 설계의 명시적 변경 대상이다. 사건의 실제 시간 순서를 바꿔 사후에 더 좋은 신호를 먼저 체결시키는 것도 금지다. 동시 결정 집합 또는 그 시점에 실제 가용한 후보끼리만 비교한다.

### E4 위험은 원손절·현재 자산·꼬리손실을 나눠 본다

| 위험 장부 | 질문 | 설계 원칙 |
|---|---|---|
| 최초 R0 | 당시 승인한 논지의 원위험은 얼마였는가? | 캠페인 성과·계약의 고정 분모; 이후 손절 이동으로 과거 R0를 바꾸지 않음 |
| 현재 보호선까지 손실 | 현재 평가자산에서 보호 체결 시 얼마나 줄어드는가? | 평단 위 stop인 승자도 이익 반납 위험을 가짐; 보호 체결비용·갭 포함 |
| 공동 stress 손실 | 함께 나빠질 때 계좌에 남는 자본은 얼마인가? | 평시 상관만 믿지 않고 동일 사건·유동성 붕괴·갭·청산 경로를 공동 적용 |
| 유동성·담보 여력 | 손실 도중 보호를 실행하고 다음 기회를 기다릴 수 있는가? | 총자산과 즉시 사용 가능한 현금/담보를 구분; 거래소/통화 위치도 고려 |

`Portfolio heat = 각 원손절 위험의 단순 합`만으로 충분하지 않다. 공동 stress에서는 시장 갭·KR/US 세션 단절·거래정지·BTC 급변·알트 유동성 악화·funding 상승·venue 지연이 기존 보유와 대기 주문에 동시에 미치는 영향을 본다. 반대로 정상 상황의 상관계수 한 개를 이유로 모든 기회를 같은 것으로 처리하지 않는다.

보호선은 확정 수익이나 손실 상한 보증이 아니다. 유한한 stress 집합을 통과해도 알려지지 않은 tail은 남는다. 그러므로 파산 확률을 “0”이라고 출력하는 구조보다, 명목·유동성·담보·동시 손실 예산으로 집중의 상한을 정하는 것이 타당하다. Kelly 계열은 성장과 낙폭의 관계를 생각하는 도구지만, 추정한 승률을 그대로 full Kelly에 넣을 근거는 없다. [Risk-Constrained Kelly](https://web.stanford.edu/~boyd/papers/kelly.html)

### E5 언제 집중하고, 줄이고, 거래하지 않는가

| 상태 | 공격적 투입의 조건 또는 감축 이유 | 자본 행동 |
|---|---|---|
| 기회 집중 | 비용 후 edge의 보수적 범위가 우수하고, 구조·체결이 확인되며, 기존 보유와 다른 손실 원천이고, stress 여력이 충분 | 몇 개의 좋은 기회에 큰 청구권 허용; 명목·capacity·event 한도 안에서만 확대 |
| 기회 중복 | 여러 종목/패키지가 같은 섹터·BTC 방향·발표·자금 흐름에 의존 | 공동 위험으로 묶고 가장 나은 표현을 선택; 신호 수만큼 예산 증식 금지 |
| 확인 부족 | 우수한 가설이나 필수 데이터·확률 보정·경제성 증거가 부족 | 관찰·paper 연구; 낮은 검증 수준을 단지 낮은 confidence 배수로 덮지 않음 |
| 비용 악화 | gross 기회는 있으나 spread·impact·funding·갭 때문에 순가치 소멸 | 대기·수량 축소·가격 재검토; 싸게 체결될 때의 선택 편향도 검사 |
| 구조적 위험 증가 | 상관 상승·유동성 감소·위험 한도 접근·계좌 유동자본 부족 | 신규/추가 위험 축소, 보호와 필요 감축 우선 |
| 유리한 기회 부재 | 적격 패키지 없음, 순edge 불확실/음수, 대체 보유보다 열위 | 현금 유지; 일별 거래 할당량 없음 |

**열 평범한 신호와 두 강한 기회 중 선택:** 신호 수보다 기존 증거로 확인할 수 있는 차이에 따라 결정한다.

| 실제 조건 | 선택 |
|---|---|
| 열 신호가 같은 섹터/BTC 방향이고 두 후보가 그중 더 싸고 유동성 좋은 표현 | 중복을 제거해 두 후보를 선택할 수 있다. 분산이 늘었다고 주장하거나 열 개분 위험을 두 개에 몰아주지는 않는다. |
| 두 후보가 다른 경제적 원인·손실 사건에 의존하고 순경제성의 우위도 안정적 | family·종목·공동 stress 한도 안에서 집중 허용. 이후 새 정보가 생길 때 단계적으로 확대한다. |
| 두 후보가 A등급이라는 것 외에 우위·독립성 근거가 약함 | 특별 집중을 거절한다. 적격 기회에 기본 위험량을 사용하거나 현금으로 둔다. |
| 열 후보가 실제 독립적이고 두 후보의 우위는 추정오차 수준 | 분산 쪽을 우선한다. 두 개만 고르는 선택 자체가 새로운 예측 위험이다. |

같은 방향의 BTC·ETH는 이름이 달라도 독립 기회로 세지 않는다. **공격성은 선택한 위험 예산을 좋은 기회에 사용할 권한이며, 높은 확신 점수를 큰 레버리지로 번역하는 권한이 아니다.**

### E6 전략별 budget과 drawdown state

전략별 예산은 항상 소진해야 할 고정 현금 몫보다 **현재 적격성과 증거 수준에 따른 위험 청구 상한**이 적합하다. 추세 패키지가 쉬는 동안 현금으로 둘 수 있고, 다른 검증된 알파에 여력이 갈 수 있다. 수익 원천이 같은 하위 entry variant는 상한을 공유한다. 신생 패키지의 관찰·검증은 기존 승격·holdout 계약을 따르며 곧바로 실자본 “탐색 예산”을 신설하지 않는다.

낙폭 상태는 다음의 의미로 연구한다. 수치 경계와 실제 차단 권한은 별도 정책 결정이다.

| 계좌 상태 | 판단 | 행동 제안 |
|---|---|---|
| HEALTHY | 자본·유동성 여력과 시스템 무결성 정상 | 좋은 기회의 상한 내 집중 허용 |
| CAUTION | 낙폭/위험 집중이 증가했으나 원인과 edge 변화는 불명확 | 새 위험의 증명 부담 강화, 유동자본 확보, 원인 분해 |
| DEFENSIVE | 남은 위험 예산/자본 바닥이 위협받거나 체결·무결성 위험이 중대 | 신규/추가 축소 또는 차단, 안전한 감축·보호 우선 |
| RECOVERY | 원인과 입력/체결 문제가 해소되고 재진입 증거 확보 | 정해진 회복 조건으로 점진 복귀; 하루 수익으로 원복하지 않음 |

연패나 DD 그 자체를 “알파가 죽었다”는 판정으로 쓰지 않는다. 그러나 edge가 여전히 있다는 믿음만으로 자본 제약을 무시해서도 안 된다. 계좌 위험의 축소와 전략의 폐기는 서로 다른 결정이다.

### E7 META STRATEGY

**전략 건강, 현재 국면의 적격성, 운영 권한을 세 축으로 분리한다.** 건강한 추세 전략도 range에서는 idle일 수 있다. 반대로 range에 적합해 보여도 전략 증거가 훼손됐다면 신규 위험을 허용하지 않는다. kill 해제나 재기동을 meta 계층이 자동 결정하지 않는다.

| 전략 건강 | 의미 | 신규 위험·기존 보유 |
|---|---|---|
| ACTIVE | 승격 근거와 현재 데이터/체결 조건이 유효 | 국면 eligibility와 계좌 한도 안에서 경쟁; 예산 자동 소진 아님 |
| REDUCED | edge 가능성은 있으나 불확실성·capacity·비용 조건이 악화 | 상한 축소·확인 강화; 무조건 전체 청산하지 않음 |
| PROBATION | 구조적 약화 의심 또는 새 분포에서 근거 부족 | 신규 위험 제한과 별도 관찰; 이미 승인된 보호는 유지 |
| DISABLED | 논지 반증·데이터/실행 불가능·승격 근거 무효 | 신규/추가 중단; 기존 포지션은 핀과 보호 계약으로 안전하게 처리 |

최근 손익 악화를 다음 순서로 분해한다.

1. **국면 구성 변화인가:** 추세형이 싫어하는 range가 많아졌지만 같은 국면의 성과 관계는 유지됐는지 본다. 이는 eligibility 문제일 수 있다.
2. **같은 국면의 edge가 약해졌는가:** 동일 경제적 조건에서 gross 반응·실패 경로·payoff가 바뀌었는지 본다. 외부 시장구조 변화나 crowding의 후보 증거다.
3. **체결과 비용이 변했는가:** gross 관계는 유지되는데 fill selection·impact·funding·지연이 순수익을 없앴는지 본다. 진입 방식이나 capacity 문제다.
4. **데이터/운영 오류인가:** PIT, corporate action, 누락, stale, 단위, 회계 문제를 전략 손익과 섞지 않는다. 필요한 보호는 통계적 표본을 기다리지 않는다.
5. **독립 표본이 충분한가:** 한 번의 BTC 충격에 생긴 다섯 손실이나 같은 실적 시즌의 여러 종목을 다섯 독립 실패로 세지 않는다.

전환에는 원인·증거·정해진 재평가 사건을 기록하고 진입/복귀 조건을 다르게 두어 왕복을 줄인다. 거래 수 N, 최근 승률 X 같은 단일 고정 창으로 네 상태를 번갈아 켜지 않는다. 확실한 무결성 문제는 즉시 대응하되, 순수 성과 저하는 국면·비용·불확실성에 맞춰 판단한다. disabled 기간도 실제 가용 정보에 따른 paper 관찰을 유지할 수 있지만, 이를 손실이 없었던 선택적 성과로 다시 합산하면 안 된다.

논문 출판 뒤 예측력 약화는 연구된 현상이지만 모든 실적 저하가 crowding 때문이라는 증거는 아니다. meta 계층도 승격 당시의 비교 기준을 보존하고, 성과가 나쁜 구간을 보고 기준을 바꾼 뒤 독립 검증으로 포장하지 않아야 한다. [McLean–Pontiff](https://afajof.org/issue/volume-71-issue-1/)

## F TOP IMPROVEMENTS

등급은 **구조적 기대효과와 현재 병목에 대한 연구 우선순위**다. 예상 CAGR·개선율이나 구현 승인이 아니다. 모든 항목을 한 번에 추가할 필요도 없다.

| 등급 | 개선 | 현재 대비 바뀌는 결정 | 기대효과의 이유와 채택 조건 |
|---|---|---|---|
| **S** | Stock의 시장별 선정 원천을 분명히 함 | KR 실적 전망 개선·재평가, US 가격/잔차 지속과 실적 정보를 선택에 반영하고 구조를 진입·관리로 연결 | 증권사·운용사 비교 근거가 있다. 기존 돌파의 이름을 늘리는 것보다 우선. PIT 실적 자료가 없으면 새 family만 미준비 |
| **S** | Crypto 추세 논지와 실행 시간척도 정렬 | C1/C2 중심으로 카드 레벨·방향·보유 논지를 정하고 짧은 노이즈·거래비용이 지배하는 기회를 제외 | 외부 추세 근거와 내부 카드 선정 문제를 함께 반영. 일간 외부 결과로 1분 전략을 인증하지 않음 |
| **S** | 계좌 공동 stress·유동자본·기회 집중 한도 | 경고 전용 heat/상관과 개별 청산거리 계산을 계좌 자본의 실질 제약과 연결하는 정책안 | 치명적 손실 회피와 공격적 집중의 공통 전제. 기존 경고 전용 정책 변경이므로 정본·수치·권한 합의가 선행되어야 함 |
| **A** | 위험 예산에 기반한 공동 배분과 제한적 가감 | 처리 순서·rank 배수만의 배분에서 family 기본량·중복·비용·기존 보유를 반영한 배분으로 이동 | 불안정한 기대수익 최적화보다 설명·검증 가능성이 높음. 현행 승인·예약 경로 보존 |
| **A** | family별 보유·청산과 현재 가치 평가 | 추세 runner, event drift, squeeze, range를 같은 익절/무기한 보유 규칙으로 다루지 않음 | 승자를 너무 일찍 자르거나 이미 끝난 사건을 추세처럼 버티는 양쪽 문제에 대응. 동일 진입의 전체 계좌 경로로 검증 |
| **A** | 적은 수의 국면 축과 eligibility | 모두 활성화한 뒤 점수/배수 조정에서, 수익 원천별 적격성과 no-trade로 이동 | 나쁜 시장의 불필요한 거래 억제. 국면 분류 정확도 자체보다 순이익·실패 회피·놓친 기회를 평가 |
| **A** | 진입 방식의 체결 선택 편향 평가 | 저가 retest가 “유리한 가격”이라는 판단에서 체결된 기회의 질·놓친 승자·비용을 함께 비교 | 실행 품질이 gross edge를 없애는 구간을 찾음. 무조건 시장가/지정가 전환이 아니라 패키지별 선택 |
| **A** | meta의 건강·국면·운영 권한 분리 | 최근 손익에 따른 전략 토글 대신 악화 원인별 대응 | 나쁜 시장에 정상 전략을 폐기하거나 죽은 전략을 계속 키우는 오류를 줄일 수 있음. 상태가 행동을 바꾸지 않으면 단순화 |
| **B** | 기존 파생·context 입력의 증분 가치 검증 | 수집/reader 존재를 성과로 보지 않고 eligibility·entry·holding 중 한 행동에 연결 | 현재 데이터 투자를 회수할 가능성. price-only 기준에 추가 가치가 없으면 크기·확률 축으로 승격하지 않음 |
| **B** | 국면·family별 payoff 보정과 정밀 배분 | 등급 A/PRIMARY를 확률로 취급하지 않음. 정밀 optimizer는 핵심 선행조건에서 제외 | 충분한 독립 자료가 쌓여 단순 위험 예산보다 좋아질 근거가 있을 때만. 소표본 정밀 확률·과도한 regime 세분화 금지 |
| **B** | S5 수급 반전·C3/C4/C5 전문 패키지 | 핵심 family가 설명하지 못하는 구체적인 기존 사건이 있을 때만 좁혀 검토 | 국면마다 전략을 채우려는 목적은 기각. 독립적인 비용 후 우위가 없으면 계속 보류 |
| **B** | 포트폴리오 교체의 비용·시간 기준 | 순위 역전 즉시 교체에서 증분 가치가 교체비용을 넘을 때만 이동 | 불필요한 turnover와 장기 승자 조기 청산 억제. 거래하지 않는 구간의 기회비용도 포함 |
| **C** | hedged carry·추가 venue·광범위 옵션 포지셔닝 | 현재 계약 밖의 별도 사업·위험 문제로 취급 | 독립 수익 원천 후보지만 현재 CORE perp paper-shadow와 다른 담보·양 leg·거래소 위험. 지금의 핵심 의사결정 개선보다 뒤 |
| **C** | 패턴 수 증가·고차원 국면·AI 확률 엔진 | 채택을 보류하거나 제거 | 행동과 비용 후 기여를 설명하지 못하면 복잡성만 증가. 높은 모델 점수나 논문 존재만으로 도입하지 않음 |

대표님이 지금 하나의 축에만 자원을 배정한다면 **“외부에서 근거가 쌓인 수익 원천이 우리 후보 선정과 보유 논지에 실제로 연결되는가”**를 택한다. KR 실적 재평가 후보와 Crypto 추세 카드의 시간척도·비용이 그 대상이다. 배분은 그 뒤에서 위험 예산으로 시작한다. 원천 신호의 문제가 남은 채 더 정교한 optimizer부터 만드는 순서는 이번 추가 조사로 수정한다.

## G RESEARCH BACKLOG

외부 결과를 재사용해 앞선 12개 연구 가설을 **네 가지 전이 확인**으로 줄였다. 기초 알파 존재를 처음부터 재현하거나 전략 수를 늘리는 작업은 종료한다. 아래는 실행 승인이 아닌 아직 문헌으로 대신할 수 없는 확인 범위이며, 이번에는 실험·백테스트를 실행하지 않았다.

### G1 외부 조사로 결정한 질문

| 질문 | 결론 |
|---|---|
| 추세·momentum을 기본 원천으로 볼 근거가 있는가 | 있다. AQR·Man·Robeco의 서로 다른 시장·설계 결과를 사용한다. 우리 초단기 카드의 수익성까지 확장하지 않는다. |
| KR에 US식 가격 모멘텀을 그대로 복제할 것인가 | 아니오. 국내 증권사 비교에 따라 이익 전망 변화·재평가를 더 높은 우선순위로 둔다. |
| 복잡한 기대수익 optimizer가 먼저 필요한가 | 아니오. 추정오류를 반영한 기본 위험 예산·제약·제한적 가감부터 채택한다. |
| funding 극단·OI·청산 heatmap으로 독립 방향 전략을 바로 추가할 것인가 | 아니오. 보유비용·포지셔닝·체결 위험에 먼저 사용한다. 공개 성공담은 그 승격을 정당화하지 않는다. |
| 더 많은 stop·익절·meta 토글이 기본 개선인가 | 아니오. 패키지 논지에 맞는 보호·보유를 채택하고 임의의 전역 timing을 추가하지 않는다. |
| GitHub 인기 전략을 일괄 재현할 것인가 | 아니오. 계층 분리·데이터 시각·비용 점검 방법만 재사용한다. |

### G2 우리 시스템에서만 남는 네 가지 확인

| 순위 | 남는 질문 | 최소 확인과 종료 기준 |
|---|---|---|
| 1 | Stock 실적 재평가를 당시 정보만으로 판단할 수 있는가 | A1에서 연간 EPS SUE의 생산→소비와 FnSpace 항목의 차이까지 확인했다. 남은 것은 가용 store의 실제 PIT EPS 전망 수정·발표 기대 자료 또는 명시적으로 구별한 proxy의 coverage다. 소수 기업 사례로 충분한지 판정하고 없으면 해당 variant 미준비로 종료한다. 현재 SUE를 전망 수정과 같은 지표로 대체하거나 새 공급자 설치로 확대하지 않는다. |
| 2 | Crypto 카드가 외부 근거의 추세 지평과 같은 것을 거래하는가 | 기존 내부 진단과 가용 카드에서 논지 방향·레벨·발화·관리 시계가 일치하는지 추적한다. 비용보다 짧은 움직임이나 반복 역추세 레벨에 의존하면 그 카드 유형을 핵심에서 제외하는 결론으로 닫는다. 이익 나는 threshold를 찾는 탐색은 하지 않는다. |
| 3 | 우리 체결·보유 비용에서도 그 기회를 거래할 수 있는가 | 이미 있는 사건에서 체결/미체결, maker 선택 편향, spread·부분체결·급변 stop 비용·funding을 분리한다. 자료가 거칠면 판정 가능한 비용 상한/범위만 제시한다. 비용이 여지를 소모하면 제외; taker 전환이나 비현실적 fill로 구제하지 않는다. |
| 4 | 목표 위험량이 실제 공동 손실·기존 계약과 양립하는가 | 실제 조회 권한 내 기존 snapshot 또는 명시적 예시로 종목·sector/BTC cluster·예약·증거금·보호 실패의 공동 산술을 확인한다. 기본 위험 예산과 현재 all-or-zero·stage·경고 전용 정책의 충돌을 명시하면 설계 확인 종료. 수치 risk appetite는 사용자 자본 조건 없이 발명하지 않는다. |

S5와 C3/C4/C5/C7을 추가하는 별도 연구는 지금 착수 대상으로 두지 않는다. 기존 사건에서 핵심 엔진이 놓친 명확한 원인이 발견된 경우에만 그 한 가지 질문을 연다. 외부 자료가 많다는 이유로 복제 실험 수를 늘리지 않는다.

### G3 확인에서 보존할 비교 기준

- **판단 시점:** 관측시각·발표시각·수신/가용시각·완료봉·확정 swing 시각을 구분한다. 미마감 봉, 미래의 수정 실적, 사후 universe, 나중에 확정된 HL을 앞당겨 쓰지 않는다.
- **비교 집합:** 체결 거래만 남기지 않는다. 후보·no-trade·미체결·거절·취소와 그때 가용한 자본을 보존한다. 동일 사건의 여러 카드를 독립 표본으로 세지 않는다.
- **경제 단위:** gross 방향 예측, fill selection, 실제 비용, 관리, 자본 점유/재배치를 분리한 뒤 마지막에는 한 계좌 결과로 합친다. 리스크가 다른 정책의 거래당 R만 비교하지 않는다.
- **실패 측정:** 평균 순이익뿐 아니라 큰 손실, 연속·동시 손실, 회복에 필요한 자본, drawdown 기간, 기회 포기, capacity를 본다. Sharpe·승률은 보조 정보다.
- **비용 민감도:** 현재 측정된 비용과 보수적 악화 상황을 구분한다. 정밀 호가가 없으면 정밀 체결을 주장하지 않고 결과의 범위와 그 때문에 판정할 수 없는 가설을 적는다.
- **연구 독립성:** 이미 본 자료는 discovery다. 수정 이력을 유지하고 기존 holdout 잠금·승격 조건을 바꾸지 않는다. 겹치는 보유/사건의 시간 누출을 피하고, 불확실성은 사건·시간 묶음의 의존성을 반영한다.
- **반증 우선:** 하나의 사전 경제 가설과 필요한 비교만 수행한다. threshold 조합을 대량 탐색하지 않는다. 원하는 방향의 결과가 나오지 않아도 합격선을 낮추지 않는다.

### G4 결정 가능한 최소 산출

각 연구는 `유지 / 단순화·흡수 / 폐기 / 자료 부족` 중 하나의 결정을 지원하면 충분하다. 의사결정은 다음 여섯 질문으로 닫는다.

1. 어떤 상대방·시장 제약이 수익을 제공하는가?
2. 그 원인이 현재 거래 가능한 시장에서도 남아 있는가?
3. 필요한 사실을 결정 전에 실제로 알 수 있는가?
4. 체결·보유·자본 비용 뒤에도 순가치가 남는가?
5. 다른 보유와 함께 실패할 때 살아남을 수 있는가?
6. 이 규칙을 제거하면 어떤 경제적 판단이 나빠지는가?

마지막 질문에 구체적으로 답할 수 없는 규칙은 기본 설계에 넣지 않는다. 자료가 부족한 규칙은 수익 엔진의 필수 부품으로 격상하지 않는다.

## 추가 외부 조사: 결과와 채택 결정

자료의 이름이나 기관의 명성 대신 **실제로 읽은 결과·표본·비용·코드와 우리 시장으로 옮길 수 있는 부분**을 기준으로 판정했다. 아래 수익 수치는 외부 저자의 결과이며 이번에 재현하지 않았다. 2025년 리포트의 당시 시장 전망을 2026-10-07의 시장 상태로 사용하지 않았다.

### X1 국내 증권사 결과: KR의 선정 원천을 바꿀 근거

삼성증권 「퀀트 모델 추천 종목—2025년 7월」(2025-06-30) PDF p9 방법과 p11 표를 확인했다. 당시 구성종목을 사용한 KOSPI200 계열의 월별·등가중 상하위 10분위 비교다. 2005년 말 기준 이후 보고 시점까지 **L/S 연환산 수익률은 이익 모멘텀 25.6%, 가격 모멘텀 1.7%, 가격 반전 −6.5%**로 보고된다. 가격 모멘텀은 3개월·12개월−1개월, 이익 모멘텀은 이익 전망 수정과 이익 성장 등의 조합이다. **거래비용·공매도 비용을 확인한 실현 순수익이 아니며, 우리 long-only 수익률도 아니다.** 배당 반영과 일부 스타일 정의의 개정 이력이 있어 전체 기간을 처음부터 동결된 외표본으로 읽을 수 없다. [삼성증권 원문 PDF, p9·p11](https://www.samsungpop.com/common.do?cmd=down&contentType=application%2Fpdf&fileName=1010%2F2025063015405554K_02_01.pdf&inlineYn=Y&saveKey=research.pdf)

**판정:** 이 한 자료로 KR 가격 추세를 폐기하지 않는다. 다만 가격 패턴만 세분화하는 것보다 **새로운 실적 정보에 대한 점진적 재평가를 종목 선정의 우선 원천으로 삼는다.** 필요한 것은 당시 전망·발표시각이고, 실행은 gap 이후 가격 수용과 유동성 안에서 한다. 실패 조건은 수정 consensus 누출, 이미 반영된 기대를 추격하는 것, 유동성 위험을 무료 alpha로 착각하는 것이다. 자료의 p8에는 저자가 Live 성과로 표시한 모델 추적도 있으나, 이를 외부 감사된 실제 계좌 체결 성과로 인정하지 않았다.

미래에셋증권 「[11월] Find Edge」(2025-10-29) p4는 당시 혼잡한 업종 안에서도 이익 전망의 지지가 다른 점을 함께 다룬다. **혼잡도 높음→무조건 역매매**라는 결론을 지지하지 않는다. 한 시점의 리서치 판단이므로 인과적 초과수익 입증도 아니다. **채택:** crowding은 실적·가격 수용과 함께 크기와 추격 위험을 조절하는 정보로 쓴다. 당시 추천 업종을 현재 추천으로 옮기지 않는다. [미래에셋 원문 PDF](https://securities.miraeasset.com/bbs/maildownload/20251029071636677_156.pdf)

### X2 Robeco: 가격 momentum보다 원천과 crash 노출을 구분

Robeco의 2023-02-27 비교는 선진국 주식에서 가격 momentum과 **잔차 momentum·이익 전망 수정·뉴스 sentiment의 합성 신호**를 비교한다. 월별·지역/섹터 중립 상하위 포트폴리오이며 장기 표본은 2001-01~2023-01이다. 저자는 합성 신호가 유사하거나 조금 높은 장기 수익과 더 완만한 손실을 보였다고 보고한다. 비용 후 실제 계좌 결과나 US long-only의 직접 검증으로 읽지 않았다. [Quant chart: taming momentum crashes](https://www.robeco.com/en-int/insights/2023/02/quant-chart-taming-momentum-crashes)

**판정:** 시장 beta에 편승한 상승과 기업의 잔여 정보 반영을 구분하는 선택 축을 채택한다. 현재 존재하는 RS·섹터·잔차 경로를 활용하고, PIT 실적 정보의 적격성을 먼저 본다. 유료 뉴스 모델·새 AI 분류기를 필수로 만들지 않는다. 가장 큰 실패는 서로 관련된 세 momentum을 세 개의 독립 알파로 세거나, 중립 L/S 결과를 방향성 long 포트폴리오의 crash 방어로 과장하는 것이다.

### X3 AQR·CFM·Man AHL: 추세 원천을 재연구하기보다 이식 범위를 정한다

- **AQR:** 2017년 「A Century of Evidence on Trend-Following Investing」는 장기간·여러 자산의 역사적 추세 연구다. 추세를 핵심 원천으로 삼을 사전 근거로 사용한다. 1880년대까지의 역사적 모형 결과는 그때부터 실운용한 펀드 성과가 아니며, 개별 주식 돌파나 Crypto 초단기 카드의 인증도 아니다. [AQR 원문 소개](https://www.aqr.com/Insights/Research/Journal-Article/A-Century-of-Evidence-on-Trend-Following-Investing)
- **CFM:** 2018년 「The Convexity of Trend Following」는 추세 손익의 비선형 특성을 분석한다. 긴 움직임의 이익을 성급히 없애지 않을 근거지만, 우리 시스템이 모든 폭락에서 헤지 역할을 한다는 뜻은 아니다. 비용·속도·보유 위험은 따로 남는다. [CFM 연구](https://www.cfm.com/the-convexity-of-trend-following/)
- **Man AHL:** 2024-12-19 「In Crypto We Trend」는 50/200일 이동평균의 단순 예, 위험 배분, 비용·공매도 가능성과 유동성을 포함해 Crypto 추세를 다룬다. 연구 속 코인 추가의 분산 이익은 비용 때문에 한계가 있고, 빠른 모델일수록 유동성 제약이 중요하다. 저자가 제시한 약 10~15개라는 결과는 그 표본·모형의 산출값이지 우리 CORE 확대 근거가 아니다. 짧은 역사와 단순화도 저자가 인정한다. [Man AHL 연구](https://www.man.com/insights/in-crypto-we-trend)

**경제적 해석과 채택:** 지속되는 정보·자금 흐름을 따라가되 잦은 체결이 그 보상을 소모하지 않게 한다. Stock은 추세 보유와 확인된 구조 추가, Crypto는 더 긴 thesis와 빠른 실행의 분리로 옮긴다. 가격·구조·실측 가능한 비용을 우선 사용한다. 빠른 신호의 독립 edge가 확인되지 않으면 거래 횟수를 확보하기 위해 쓰지 않는다. **실패 모드:** 횡보 whipsaw, 급반등, funding 누적, 유동성 악화, 같은 BTC 방향의 중복이다. 외부 이동평균 숫자나 위험 목표는 복제하지 않는다.

### X4 기대수익 최적화와 공개 시스템: 배분의 첫 버전을 단순화할 근거

DeMiguel·Garlappi·Uppal의 「Optimal Versus Naive Diversification」(2009)은 14개 배분 모형과 7개 자료 집합의 외표본 비교에서 추정오차 때문에 최적화가 1/N 기준을 일관되게 이기지 못한 결과를 제시한다. **모든 최적화가 무의미하다는 결과가 아니다.** 기대수익의 정밀 순위가 없더라도 위험 분산과 실행 비용을 관리할 수 있다는 출발점으로 사용한다. [Review of Financial Studies 공식 초록](https://academic.oup.com/rfs/article-abstract/22/5/1915/1592901)

`pysystemtrade`는 README만 보지 않고 introduction과 실제 position sizing 코드를 읽었다. forecast 크기·정규화, instrument 변동 위험 환산, portfolio 계층이 분리돼 있다. 확인 커밋은 `326b5d402c2825cc8561cabb899d1454e593bda9`다. 공개 코드와 저자의 운용 설명은 유용하지만 해당 예제의 숫자를 감사된 실거래 수익으로 사용하지 않았다. [실제 sizing 코드](https://github.com/pst-group/pysystemtrade/blob/326b5d402c2825cc8561cabb899d1454e593bda9/systems/positionsizing.py), [설계 문서](https://github.com/pst-group/pysystemtrade/blob/326b5d402c2825cc8561cabb899d1454e593bda9/docs/introduction.md)

**판정:** E3의 기본 위험 예산·수량 환산·노출 한도·제한적 가감·교체 억제를 채택한다. 경제적 이유는 추정오차와 회전 비용을 줄이는 데 있다. 필요한 자료는 안정적인 위험·비용·노출 측정이며, 매 카드의 정밀 승률이 아니다. 실패는 저변동 때 과대 명목, 공통 위험을 독립 신호로 취급하는 것, 외부 기본값을 우리 계좌에 그대로 대입하는 것이다. 사용한 외부 코드의 broker나 execution 경로는 가져오지 않는다.

### X5 손절·전략 정지에 관한 반례도 반영

Research Affiliates의 2025-10 「Stop the Losses!」는 ARP와 추세 모형에 stop을 적용한다. ARP에서는 시험한 stop이 수익·Sharpe를 개선하지 않았지만 일부 손실 특성은 개선됐고, 추세에서는 급반등 누락 등으로 효용이 상황에 따라 달랐다. 월별 리밸런싱·일말 판단·다음 날 종가 체결이므로 장중 보호 주문의 직접 비교가 아니다. p6는 비용 반영을 명시하지만 p15 일반 면책문구에는 비용 미반영이 적혀 있어 **정밀 순성과를 전이할 근거로 사용하지 않았다.** [공식 PDF, p6·p8·p10·p11·p15](https://media.researchaffiliates.com/1099_stop_the_losses_e389db6127.pdf)

Man AHL의 2025-06-17 논의도 추세 whipsaw와 일부 빠른 전략의 약화를 다룬다. 이를 “모든 손실은 회복한다”는 근거로 읽지 않는다. 전통 추세의 낙폭과 실제 alpha 소멸을 구분해야 한다는 참고다. [Is This Time Different?](https://www.man.com/insights/is-this-time-different)

**판정:** 비상 보호·논지 무효화·계좌 생존 제약은 유지한다. 추가적인 본절·부분익절·DD 토글을 수익 개선 장치로 당연시하지 않는다. 줄인 꼬리위험과 놓친 반등·추세 이익·회전 비용을 구분한다. 이것은 손절 폐지나 현재 안전 계약 완화의 근거가 아니다. 최근 손실만의 전략 교체는 선택하지 않는다.

### X6 GitHub 전략: 가져올 부분과 버릴 부분

| 읽은 저장소와 범위 | 확인한 내용 | 채택·제외 결정 |
|---|---|---|
| [gen-li/Replicate_PEAD](https://github.com/gen-li/Replicate_PEAD/tree/4d99304465aa5b72f366733706fffd6b630d804b), README와 전체 Stata 코드 | 저자는 1983Q3~2022Q1 기업분기 자료를 사용한 PEAD 재현을 제시. I/B/E/S·Compustat·CRSP가 필요하며 원자료가 저장소에 들어 있는 것은 아님. 코드의 `egen sue3r = xtile(sue3), n(5)`는 날짜별 그룹 지정 없이 표본을 나누고 이벤트 상대시점 수익을 비교 | 실적 surprise 구성·자료 연결 참고로 채택. **이벤트 연구 그림을 PIT 포트폴리오 계좌 수익으로 해석하거나 해당 표본 분위수 코드를 실시간 순위에 복사하지 않음.** 원자료 접근성은 코드 공개와 별개 |
| [freqtrade/freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies), README | 작성자가 교육·출발점 성격을 설명하며 그대로 사용 가능한 수익 보증을 하지 않음 | 전략 목록은 경제적 원천을 찾는 색인일 뿐. 일괄 실행·parameter 탐색·indicator 변형을 알파 수로 계산하는 작업은 제외 |
| [iterativv/NostalgiaForInfinity](https://github.com/iterativv/NostalgiaForInfinity), README | 5분봉, 다수 pair와 여러 동시 거래, 자동 stake 배분 등 운용 가정을 확인. 전체 전략 코드·실제 체결 원장은 검증하지 않음 | CORE 5·현재 캠페인/핀·단일 자본 경로에 그대로 이식하지 않음. 수익성이 없다는 판정도 하지 않음. `unlimited stake`를 무한 위험 허용의 증거로 오해하지 않음 |

PEAD 코드의 분위수 처리에 관한 판단은 직접 코드에서 확인한 적용 한계다. 경제학적 anomaly를 반박했다는 뜻이 아니다. [확인한 코드](https://github.com/gen-li/Replicate_PEAD/blob/4d99304465aa5b72f366733706fffd6b630d804b/Gen_replicate_PEAD.do)

### X7 Reddit: 성공담도 읽고 실제로 인정할 증거를 나눔

OpenCLI로 아래 글의 노출 본문과 댓글을 읽었다. 일부 글은 본문이 잘렸고 접힌 답글은 읽지 못했다. 익명 자기보고이며 거래소 원장·감사 자료를 확보한 것이 아니다.

| 사례 | 글과 답변에서 확인한 범위 | 결론에 반영한 부분 |
|---|---|---|
| [여러 전략·HMM·Kelly를 결합한 봇](https://www.reddit.com/r/algotrading/comments/1tdeu7b/built_a_multiasset_algo_trading_bot_from_scratch/) | 작성자는 paper 성과를 제시하고 댓글에서 즉시 체결 등 모형의 낙관성을 인정 | 복잡한 구조와 paper 수익이 체결 가능한 edge의 증거는 아님. 우리의 fill selection 문제를 외부 성공담으로 덮지 않음 |
| [NEPSE 시장의 수익 사례](https://www.reddit.com/r/algotrading/comments/mmp7p8/heres_the_gist_of_my_algorithm_i_want_to_go_big/) | 높은 성공률·자본 증가를 자기보고. 거래 시장과 결제·공매도 제약이 우리 시장과 다름 | 성공 주장도 검토했지만 지역 시장 제약에서 생긴 결과를 KR/US/Crypto 일반 알파로 옮기지 않음 |
| [169건 Crypto 전략과 과최적화 논의](https://www.reddit.com/r/algotrading/comments/1witlif/am_i_still_overfitting_or_is_this_a_genuine_edge/) | 여러 전략 중 선택된 liquidation/momentum 전략의 수익을 주장. 댓글에서 실시간 알림 시각과 사후 손익 평가를 구분하며, 실제 fill 비교 표본은 아직 부족하고 일괄 비용 haircut을 쓴다고 설명 | 실시간 신호 기록도 실체결 수익과 다름. 청산형의 손절·비상 체결 비용을 평균 수익에서 일괄 할인하는 방법으로 충분하다고 보지 않음 |

**댓글도 검수 대상이다.** 마지막 글에는 거래 순서를 섞어 평균 기대수익을 확인하라는 답변이 있다. 고정된 거래 손익의 단순 순서 변경은 산술 평균을 바꾸지 않는다. 경로별 낙폭 분석에는 쓸 수 있지만 양의 edge나 전략 선택 편향을 입증하지 못한다. 이것은 수학적 구분이며 해당 작성자의 진실성에 대한 판단이 아니다. “169건이면 충분”, “500건은 필요” 같은 댓글 숫자도 우리 합격선으로 옮기지 않았다.

**Reddit에서 채택한 것은** 공개 시각·실제 체결·청산 유형별 비용·실패 기록을 분리하는 점검 관점이다. 특정 승률·수익률·청산 heatmap 해석이나 최근 성과 기반 자동 정지를 기본 전략으로 가져오지 않았다.

### X8 서로 충돌하는 결과를 어떻게 결론에 반영했는가

| 충돌 | 채택한 판단 |
|---|---|
| 해외의 강한 price momentum 근거 vs 국내 비교의 약한 price momentum | 시장을 나눔. KR 이익 전망 개선 우선, US 가격/잔차·실적 조합. 국내 구조 추세 전부 폐기라는 일반화는 하지 않음. |
| 운용사의 유리한 volatility scaling 설명 vs 학술 외표본 반례 | 위험 환산 도구로 채택하고 추가 alpha·항상 높은 절대수익을 보장하지 않음. R3의 반대 연구 유지. |
| stop의 낙폭 개선 vs 순수익 손상·반등 누락 | 생존 제약과 수익 timing을 분리. 비상 보호 유지, 임의 전역 stop overlay 확대는 제외. |
| 이론상 최적 배분 vs 추정오류와 단순 분산의 경쟁력 | 기본 위험 예산·제약을 먼저 채택. 정밀 기대값 optimizer의 우선순위를 내림. |
| GitHub 재현·Reddit 성공 vs PIT·비용·실체결의 공백 | 방법과 실패 조건을 재사용하고 성과 숫자는 이식하지 않음. 플랫폼 자체의 가치나 전략 수익성을 일괄 부정하지 않음. |

기관 자료도 자사 운용 방식에 우호적인 표본·설명을 제시할 수 있다. 공개 백테스트, 모델 발행 후 추적, 작성자의 실운용 주장, 감사된 실현 성과를 같은 증거로 세지 않았다. **이번에 읽은 자료 중 우리 시스템의 실제 수익성을 대신 입증하는 것은 없다. 설계 선택에 충분한 외부 근거는 재사용하고, 남은 불확실성은 G의 우리 시스템에 관한 확인으로 제한한다.**

## 외부 연구 근거와 적용 한계

학술 결과는 설계 후보를 만드는 근거로 사용했다. 아래의 문헌은 연구자·저자 소속기관·공식 working paper·학술 출판사의 자료다. 공개 초록·저자 요약·열람 가능한 본문 범위에서 확인했으며 모든 논문의 전체 수식·데이터를 재현한 것은 아니다. 최신 carry 논의는 2025 CEPR 공개 초록과 2023 BIS 본문을 구분해 사용했다. 2026년의 모든 신작을 포괄한 체계적 문헌조사라고 주장하지 않는다.

### R1 추세 지속의 근거와 반대 위험

- **Evidence:** Moskowitz·Ooi·Pedersen의 2012 연구는 여러 자산의 58개 선물/선도에서 시계열 모멘텀을 보고했다. Daniel·Moskowitz의 2016 연구는 전형적인 momentum 포트폴리오가 하락 후 고변동·반등 국면에서 급격한 손실을 겪는 조건을 다룬다. [Time Series Momentum](https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum), [Momentum Crashes](https://www.nber.org/papers/w20439)
- **Economic rationale:** 정보 반영 지연·지속적 자금 이동은 지속성을, 혼잡 포지션과 급반등은 반대 위험을 만들 수 있다. 각각의 설명을 현재 시스템에서 확인해야 한다.
- **Current applicability:** 주식 추세 보유의 연구 동기지만 개별 종목 돌파나 1분 Crypto trigger의 수익성을 입증하지 않는다. long-short momentum의 loser short 손실과 long-only 스윙 손실도 구분한다.
- **Available data:** 기존 가격·구조·상대강도 경로는 출발점이다. 상장폐지·PIT universe와 독립 사건 coverage는 추가 확인 대상이다.
- **Execution feasibility:** 거래 가능 시간·spread·갭·보유 비용 아래서 추세를 버틸 수 있어야 한다. 잦은 확인·부분익절이 오른쪽 꼬리를 없애는지 본다.
- **Expected failure mode:** whipsaw, crowded reversal, 반등 때 포지션 방향 오류, 높은 beta를 alpha로 오인하는 경우다.

### R2 실적 반영 지연과 유동성 위험이라는 경쟁 설명

- **Evidence:** DellaVigna·Pollet의 2009 연구는 금요일 실적 발표와 제한된 투자자 주의의 관계를 다룬다. Sadka의 2006 연구는 momentum·실적 발표 후 drift의 수익이 유동성 위험과 관련될 수 있음을 제시한다. [Investor Inattention and Friday Earnings Announcements](https://www.nber.org/papers/w11683), [Momentum and Post-Earnings-Announcement Drift Anomalies: The Role of Liquidity Risk](https://www.sciencedirect.com/science/article/abs/pii/S0304405X05001819)
- **Economic rationale:** 정보가 늦게 가격에 반영돼 보상이 생길 수 있고, 동시에 유동성 악화 때 손실을 떠안는 대가일 수도 있다. 두 설명은 일부 공존할 수 있다.
- **Current applicability:** S3는 연구할 가치가 있지만 “금요일 발표를 사면 된다”는 현재 규칙으로 옮기지 않는다. KR·US의 공시·거래·기대 형성 차이를 따로 본다.
- **Available data:** 당시 공개 수치·발표시각·수정 이력·당시 기대·가격 수용·기업행동·유동성이 필요하다. 현재 모든 심볼의 완전한 자료가 있다는 확인은 하지 않았다.
- **Execution feasibility:** 발표 직후 gap·spread와 거래정지, 다음 세션까지의 위험을 포함한다. 기대를 초과한 숫자라도 이미 재평가된 가격이면 순edge가 없을 수 있다.
- **Expected failure mode:** 수정된 consensus의 누출, survivorship, 갭 이후 비싼 매수, 유동성 보상을 무료 alpha로 해석하는 경우다.

### R3 변동성 관리: 긍정 결과와 실시간 외표본 반례

- **Evidence:** Moreira·Muir의 2017 연구는 높은 변동성 때 노출을 줄이는 포트폴리오의 유리한 결과를 보고했다. Cederburg 등의 2020 연구는 103개 전략을 대상으로 일반적 우월성이 없고 실시간 외표본 운용에서 구조적 불안정이 문제가 됨을 보고한다. [Volatility-Managed Portfolios](https://www.nber.org/papers/w22208), [On the Performance of Volatility-Managed Portfolios](https://www.sciencedirect.com/science/article/abs/pii/S0304405X2030132X)
- **Economic rationale:** 변동성 증가가 기대수익 증가로 충분히 보상되지 않으면 감축할 이유가 있다. 그러나 조건부 평균·변동성 관계가 변하면 단순 역변동 배수는 잘못된 크기를 낼 수 있다.
- **Current applicability:** volatility sizing은 위험 도구로 연구하되 독립 alpha나 항상 더 높은 수익의 보장으로 채택하지 않는다. 특히 압축 구간의 저변동으로 Crypto 명목을 크게 늘리지 않는다.
- **Available data:** 봉·실현변동·갭은 현재 경로에서 검토 가능하다. 예상 변동·체결 꼬리·stress와 실제 coverage는 별도다.
- **Execution feasibility:** min size·tick·impact·margin·레버리지·노출 상한 아래 적용한다. 위험 감축에 따른 놓친 반등과 거래 비용도 평가한다.
- **Expected failure mode:** 조용한 시장에서 과대 레버리지, shock 뒤 저점 감축, rebound 미참여, 미래 변동성으로 과거 크기를 결정하는 누출이다.

### R4 느린 정보와 거래비용을 함께 보는 배분

- **Evidence:** Gârleanu·Pedersen의 2013 모형은 예측수익의 소멸 속도와 거래비용을 고려한 점진적 거래를 설명한다. Frazzini·Israel·Moskowitz의 2018 연구는 기관의 실제 거래에서 비용·capacity를 분석한다. [Dynamic Trading with Predictable Returns and Transaction Costs](https://www.nber.org/papers/w15205), [Trading Costs](https://www.aqr.com/insights/research/working-paper/trading-costs)
- **Economic rationale:** 더 높은 기대수익이 보여도 교체 비용이 그 차이를 넘으면 보유/대기가 낫다. 느린 알파와 빠른 알파는 같은 turnover 정책을 쓰기 어렵다.
- **Current applicability:** E의 hold/new/add/cash 비교와 B의 미세 순위 교체 억제에 적합한 사고 방식이다. 특정 기관의 낮은 비용 수치를 이 시스템에 이식하지 않는다.
- **Available data:** 주문·체결·거절·cancel/UNKNOWN·가격 경로의 기록과 현재 시장 유동성이 필요하다. 이번에는 원장에 기반한 실측 비용 추정을 수행하지 않았다.
- **Execution feasibility:** 비용은 계획 수량과 장세에 따라 달라진다. KR/US 세션·정산, Crypto 24/7·funding, 각 계좌의 실제 제약을 적용한다.
- **Expected failure mode:** 평균 spread만 차감, 무료 리밸런싱, 선형 impact, 미래의 더 좋은 후보를 미리 알고 자본을 비우는 경우다.

### R5 매도는 별도의 의사결정 기술이다

- **Evidence:** Akepanidtaworn 등의 2023 연구는 기관 투자자의 매수·매도 판단을 비교해 매도에서 체계적 휴리스틱과 열위 결과를 관측한다. [Selling Fast and Buying Slow](https://www.nber.org/papers/w29076)
- **Economic rationale:** 관심과 분석 자원이 신규 아이디어에 집중되고 기존 보유의 매도 판단은 단순 수익률·눈에 띄는 결과에 의존할 수 있다.
- **Current applicability:** 포지션의 잔여 논지·순가치·기회비용을 독립적으로 평가할 동기다. “매도하지 말라”, “구조 stop만 옳다” 또는 특정 부분익절 비율의 근거는 아니다.
- **Available data:** 매수 당시 thesis와 각 관리 시점의 정보·대안·매도 이유를 연결해야 한다. 손익 기록만으로 그때의 판단을 복원할 수는 없다.
- **Execution feasibility:** 보호·hard invalidation은 기회 비교보다 먼저 처리한다. 계좌 전체의 해제 자본과 재배치까지 평가한다.
- **Expected failure mode:** 본절 집착, 최근 수익률만의 교체, 승자 조기 매도, 열위 보유의 무기한 연장이다.

### R6 Crypto의 많은 전략이 적은 공통 요인일 수 있다

- **Evidence:** Liu·Tsyvinski·Wu의 2022 연구는 crypto 단면 수익과 전략들을 market·size·momentum 요인으로 설명한다. [Common Risk Factors in Cryptocurrency](https://www.nber.org/papers/w25882)
- **Economic rationale:** 여러 전략 명칭이 공통 시장 노출과 추세·유동성 보상을 반복 포착할 수 있다.
- **Current applicability:** C1/C2/C6의 중복 및 BTC beta 검토에 유용하다. 폭넓은 연구 universe의 결과를 현재 CORE 5의 단면 edge로 확정할 수 없다.
- **Available data:** 현재 CORE 가격·파생 경로로 제한된 공통 위험은 연구할 수 있다. 광범위 alt breadth나 size factor에는 PIT universe가 별도로 필요하다.
- **Execution feasibility:** 알트의 낮은 평시 상관보다 stress 유동성·동시 청산을 먼저 점검한다. 거래 심볼 확대는 이번 제안에 포함하지 않는다.
- **Expected failure mode:** BTC 상승기 beta 수익을 다중 alpha로 과대계상, 상장폐지 누락, 작은 단면 순위의 불안정이다.

### R7 OFI는 미세구조 설명력과 선행 수익성을 구분한다

- **Evidence:** Cont·Kukanov·Stoikov의 2014 연구는 미국 주식에서 짧은 구간의 order flow imbalance와 가격 변화·호가 깊이의 관계를 분석한다. [The Price Impact of Order Book Events](https://arxiv.org/abs/1011.6402)
- **Economic rationale:** 매수/매도 쪽 유동성 공급과 소진의 불균형은 단기 가격 조정과 관련될 수 있다.
- **Current applicability:** CVD/OFI의 entry timing·체결 조건 연구에 적합하다. 동시 가격 변화를 설명한 결과는 미래 Crypto 수익 예측의 증거와 다르다.
- **Available data:** 현재 micro·호가 reader는 존재한다. 원본 이벤트의 손실·순서·지연·coverage와 실제 판단 가용시각은 별도 검증 대상이다.
- **Execution feasibility:** spread·queue·cancel·지연보다 충분히 오래 지속되는 정보여야 한다. 보이는 대기 물량을 실제 체결 가능량으로 확정하지 않는다.
- **Expected failure mode:** 가격 이동 뒤 OFI를 관측해 원인으로 오인, 취소 호가 과대평가, 거래비용보다 짧은 예측력이다.

### R8 Crypto carry는 독립 후보이지만 무료 수익이 아니다

- **Evidence:** Makarov·Schoar의 2020 연구는 거래소 간 분절과 arbitrage 제약을 다룬다. Schmeling·Schrimpf·Todorov의 Crypto Carry는 레버리지 수요와 제한된 arbitrage 자본의 관계를 분석한다. [Trading and Arbitrage in Cryptocurrency Markets](https://mitsloan.mit.edu/cfi/trading-and-arbitrage-cryptocurrency-markets), [2025 CEPR 공개 초록](https://cepr.org/publications/dp20719), [2023 BIS 본문](https://www.bis.org/publications/working-paper-1087-crypto-carry.pdf)
- **Economic rationale:** 담보·시장 연결·규제·레버리지 제약을 떠안는 자본에 보상이 생길 수 있다. funding의 수취자라고 방향·청산 위험에서 자유로운 것은 아니다.
- **Current applicability:** C7 방향성 unwind의 약한 연구 동기와 C8의 사업적 차이를 구분한다. 높은 funding이 곧 short 신호라는 주장은 이 연구에서 나오지 않는다.
- **Available data:** funding/premium reader만으로 양 leg 순carry를 계산할 수 없다. 현물·선물·financing·borrow·정산·담보·custody 정보가 필요하다.
- **Execution feasibility:** 현행 paper-shadow 한쪽 perp 계약 밖이다. 실제 자금 이동·양 leg execution·새 venue 도입은 제안하지 않았다.
- **Expected failure mode:** basis 확대 중 margin 부족, 변동 funding, legging, 청산·담보 동결·venue 부도, 위기 때 평시 분산 붕괴다.

### R9 낙폭 제약과 전략 수명

- **Evidence:** Busseti·Ryu·Boyd의 2016 연구는 Kelly 성장 목적에 낙폭 위험 제약을 결합한다. McLean·Pontiff의 2016 연구는 학술 발표 후 주식 예측력의 약화를 관측한다. [Risk-Constrained Kelly Gambling](https://web.stanford.edu/~boyd/papers/kelly.html), [Does Academic Research Destroy Stock Return Predictability?](https://afajof.org/issue/volume-71-issue-1/)
- **Economic rationale:** 성장과 생존의 절충, 공개된 알파의 학습·경쟁을 설계에 반영할 이유가 있다.
- **Current applicability:** 자본 제약과 meta 건강 상태를 분리하는 근거다. 논문에서의 모델상 경계는 실제 계좌의 파산 방지 보증이 아니며, 최근 손실이 곧 구조적 alpha 소멸이라는 뜻도 아니다.
- **Available data:** 손익 분포·의존성·실제 비용·탐색 이력·승격 근거가 필요하다. 주관적 성공확률로 대체할 수 없다.
- **Execution feasibility:** 배분은 불확실성·노출 상한·가용 현금 아래에서 결정하고, meta 변화는 기존 보호·핀·holdout 계약을 보존한다.
- **Expected failure mode:** full Kelly 과대배팅, 성공한 논문만 선택, 손실 후 규칙 수정과 재활성화를 반복해 통계적 증거를 스스로 훼손하는 경우다.

## 확인 범위·남은 판단·작업 기록

**수행한 작업:** Stock의 구조 detector→등록 discovery→grade/scenario→planner/arbitration→패키지/position 관리와 실적 feature 생산→후보 태그 소비, Crypto의 공개 source/context→지도/ScenarioBook→evidence/rank/room→sizing/공동 approval→관리/checkpoint 경로를 정적으로 추적했다. 권위 문서와 내부 연구에 더해 운용사·증권사·학술 자료, GitHub의 명시한 범위, Reddit의 노출 본문·댓글을 대조했다. 증권사 PDF의 핵심 표·방법과 Research Affiliates PDF 본문을 읽었고 주요 표를 이미지로도 확인했다. 일부 검색 서비스의 CAPTCHA/빈 응답은 접근 가능한 검색·원문으로 보완했다. 추출할 수 없었던 다른 스캔 PDF는 근거로 쓰지 않았다.

**이번 산출물:** 이 연구 문서 한 개다. 코드·설정·기존 계획/지침·운영 상태·원장·의존성은 변경하지 않았다. 기존 미커밋 변경을 보존했다. commit·push·PR·배포는 수행하지 않았다.

**실행 검증:** 매매 테스트·백테스트·runtime smoke·collector·replay·bot 상태 조회는 실행하지 않았다. 따라서 현재 수익성·봇 가동·kill·포지션·데이터 연속성을 판정하지 않는다. 문서의 A–G 구성, 14개 패키지의 필수 14항목, 로컬 출처 링크 42개의 파일/줄 존재와 수정 후 결론의 정합성을 확인했다. 표 구분선 한 곳을 수정했다. 이는 정적 검토를 보조하는 문서 검사이며 매매 성능 검증이 아니다.

**남은 판단:** 실제 자본·허용 손실/낙폭·기간 선호가 없어 정확한 배분 비율은 정하지 않았다. 설계 방향은 앞부분과 D16·E3에서 선택했고, 외부 자료로 대신할 수 없는 전이 확인만 G에 남겼다. 독립 알파 수나 기대 CAGR은 주장하지 않는다. 경고 전용 위험 정책 변경, family별 관리 정책, 승인 앞 수량 선택은 후속 정책 결정 없이 현행 동작을 바꾸지 않는다.

**재료 정리의 남은 제한:** 소유가 확인된 `pipeline/scratch/alpha_sources_20261007_root`의 PDF·텍스트·확인용 이미지 11개, 합계 **19,901,730B(약 19.0MiB)**가 남아 있다. 확인된 절대 경로의 재귀 삭제와 파일 11개를 명시한 비재귀 삭제를 시도했으나 자동 승인 검토가 모두 `blocked by policy`로 차단했다. 상세 사유는 반환되지 않았고 우회하지 않았다. **삭제 완료·확보 용량은 0B**다. 최종 연구 산출물은 이 문서 한 개이며 원문 출처는 X의 공개 링크로 추적한다. 빌드·테스트 사본·worktree는 만들지 않았고 다른 작업자의 재료는 건드리지 않았다.
