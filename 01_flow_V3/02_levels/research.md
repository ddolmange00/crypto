---
type: research
status: active
updated: 2026-07-30
component: 02_levels
tags: [crypto, flow_v3, levels, vpvr, support-resistance]
authority: implementation research
---

# 02_levels 자료조사

> 조사일: 2026-07-16
> 범위: `01_flow_V3/02_levels/Goal.md`, 01 관측 계약, current
> `00_auto_trade/src/auto_trade/levels/**`와 관련 테스트·소비부. 아래 `trade/**` 언급은 V2 purge 전 역사 조사
> 기록이며 현재 파일 존재나 runtime authority를 뜻하지 않는다.
> 목적: 02를 방향 결정기가 아닌, 과거 시점 재생이 가능한 구조 좌표 SSOT로 만든다.

## 1. 결론

02의 핵심 산출물은 단순한 `POC/VAH/VAL` 세 숫자가 아니라 다음 속성을 함께 가진 불변 `LevelBook`이다.

1. 어떤 닫힌 봉과 watermark로 계산했는지 추적 가능하다.
2. POC/HVN은 거래 집중 구조, LVN은 저거래 통과 구조로 역할을 분리한다.
3. swing cluster와 completed session high/low는 structural candidate, round는 context-only, AVWAP은 dynamic overlay,
   naked POC는 special fact다. 서로 다른 output class는 VPVR ancestry를 요구하지 않지만 candidate로 뭉개지 않는다.
4. base 좌표와 원시 증거만 제공하고 long/short, 돌파/반등 판정은 하지 않는다.
5. 빈 입력·오염 입력은 가짜 좌표가 아니라 명시적 품질 상태가 된다.

공격성은 레벨 개수를 늘리거나 검증되지 않은 strength를 과대평가하는 데서 나오지 않는다. 좁고 재현 가능한 구조 좌표를 04의 손익비 설계와 07의 체결 가능성에 연결하여, 손절 거리를 줄일 수 있을 때만 더 큰 위험 예산을 허용하는 방식이어야 한다.

## 2. 로컬 구현에서 확인한 사실

### 2.1 V2 purge 전 역사 자산에서 확인한 재사용 아이디어

- 아래 `trade/**` 경로는 현재 tree가 아니라 `5dbc104^` 이전 git history다. 구현·runtime authority가 아니며 수식 아이디어만
  현행 V3 코드와 재검증한 뒤 사용할 수 있다.
- `trade/observe/analysis/volume_profile.py`의 v2는 캔들 거래량을 고가~저가 겹침 비율로 bin에 분산한다. v1의 중심가 한 bin 몰림보다 좌표 생산에 적합하다.
- 같은 파일의 v2는 POC, value area, HVN, HVN 사이 LVN을 산출하며 합성 bimodal 회귀 테스트가 있다.
- `trade/levels/api.py`는 TF별 ATR 척도, chain merge 폭 상한, center 단일 라우팅, touch/age/volume raw feature를 구현했다.
- `trade/levels/sources/swing.py`, `key.py`, `vwap.py`는 각각 확인된 피벗, 이전 세션 구조, anchor VWAP 후보를 제공한다.
- `trade/levels/model.py`의 frozen dataclass 방향은 맞지만 provenance와 품질 계약이 부족하다.

### 2.2 그대로 가져오면 안 되는 결함

- v1은 각 캔들 전체 거래량을 중심가 한 bin에 넣어 넓은 봉의 분포를 왜곡한다.
- v2의 bin 수, HVN factor, peak separation이 함수 내부에서 env를 직접 읽는다. 동일 snapshot 재생 결과가 프로세스 환경에 따라 달라져 provenance가 끊긴다.
- `trade/levels/api.py::_raw_aux_levels`는 broad exception을 삼킨다. 소스 실패와 정상적인 레벨 부재를 구분할 수 없다.
- `GradedZone.strength/tier` 계열은 연구 라벨과 운영 판정을 혼합하기 쉽고, 비용후 예측 edge로 검증되지 않았다.
- `project_liq_clusters`는 실제 청산 체결 분포가 아니라 레버리지별 투영값이다. Binance `forceOrder` 스트림도 일정 구간의 마지막 청산 snapshot이므로 전체 사건량으로 간주할 수 없다.
- 현재 레벨 map은 01의 field별 source/event time/quality를 이어받지 않아 stale candle로 만든 좌표가 정상 좌표처럼 보일 수 있다.

## 3. 외부 자료 교차 확인

### 3.1 공식 거래소 계약

- Binance USD-M 공개 market-data stream은 주문 인증과 분리된다. shadow 입력에는 공개 GET/WSS만 사용하고 서명·주문 endpoint는 02에 존재하지 않아야 한다.
- 로컬 order book은 공식 diff-depth sequence 규칙을 만족한 01 snapshot만 소비해야 한다. 02가 호가 재동기화를 재구현하지 않는다.
- liquidation stream은 짧은 간격 내 모든 이벤트 원장이 아니라 제한된 snapshot이다. 따라서 청산 정보는 보조 evidence이며 단독 major 좌표가 아니다.

참조: Binance Futures WebSocket Market Streams 및 liquidation order stream 공식 문서.

### 3.2 시장 미시구조와 volume-at-price 해석

- volume-at-price는 어느 가격 구간에서 거래가 수용됐는지를 기술한다. POC/HVN을 무조건 반등점, LVN을 무조건 돌파점으로 보는 것은 예측 법칙이 아니다.
- OHLCV 캔들만으로는 봉 내부 실제 체결 경로를 알 수 없다. high-low overlap 분배는 midpoint lump보다 덜 왜곡되지만 여전히 추정치다. `allocation_method`를 provenance에 기록해야 한다.
- profile shape는 정규화된 histogram의 형태 기술값이어야 한다. D/P/b/bimodal 같은 이름을 바로 매매 판정으로 연결하면 재현성과 calibration이 깨진다.
- 비용과 체결 현실성을 포함하지 않은 레벨 반응률은 경제적 edge가 아니다. 02는 좌표 품질까지만 책임지고, net-edge 승격은 09 AcceptanceSpec이 맡는다.

### 3.3 채택하지 않은 주장

- 특정 value-area 비율이나 HVN threshold가 모든 심볼·TF에서 최적이라는 주장.
- POC/HVN/LVN만으로 높은 승률 또는 수익을 보장한다는 마케팅 수치.
- Fibonacci 비율을 독립적인 major 승격 근거로 보는 방식.
- 미래 봉으로 확인된 swing을 과거 시점에도 존재한 것처럼 사용하는 방식.

## 4. 목표 계약

### 4.1 핵심 타입

```text
LevelBook
  symbol, frame_id, as_of, watermark, config_fingerprint
  profiles: ProfileLayer[]
  supports, resistances, nodes: Level[]
  quality, errors

Level
  id, role, kind, band, mid, base_strength
  timeframe, profile_id, evidence, provenance

LevelEvidence
  volume_share, touch_count, age_bars, prominence_atr
  family_count, source_families, liquidation_density?, approach?
```

`base_strength`는 좌표 자체의 상대적 구조 밀도이며, 예상 수익률·등급·risk size가 아니다. 03은 evidence를 전략별로 해석하고 04는 선택된 레벨 ID만 참조한다.

### 4.2 결정론과 lookahead

- 모든 입력 candle은 `close_time <= watermark`여야 한다.
- 확인형 swing은 `confirmed_at`을 별도로 기록한다. pivot time이 아니라 확인 시점 이후에만 book에 나타난다.
- profile 설정은 env를 내부에서 읽지 않고 불변 `LevelConfig`로 주입한다.
- `config_fingerprint + input frame_id`가 같으면 결과 직렬화가 같아야 한다.

### 4.3 major 선택

- 노드 후보 생성과 major 선택을 분리한다.
- 최소 간격은 ATR과 가격 tick의 명시적 조합으로 계산한다.
- 같은 구조의 중복 후보는 provenance를 합치되 source family 수만으로 무조건 강화하지 않는다.
- support/resistance는 현재 가격 대비 위치, node는 구조 유형이다. LVN을 support/resistance로 오라벨하지 않는다.
- 최대 개수는 스타일별 고정 마법수가 아니라 소비자가 요청하는 범위와 구조 분리 제약으로 제한한다.

## 5. 창의적 확장 아이디어

### 5.1 Multi-resolution profile pyramid

동일한 임의 bucket 수 하나 대신 tick-aware coarse/medium/fine profile을 계산하고, 여러 해상도에서 위치가 안정적인 노드를 `resolution_stability`로 기록한다. 단일 bin 경계에 민감한 가짜 peak를 줄일 수 있다.

### 5.2 Acceptance/void graph

HVN을 정점, LVN 통로를 간선으로 보는 그래프를 LevelBook에 파생 view로 제공한다. 04는 다음 수용 영역까지의 경로를 TP 후보로, 구조 바깥을 invalidation 후보로 사용할 수 있다. 방향 판정은 여전히 하지 않는다.

### 5.3 Causal touch ledger

현재 한 번에 touch_count를 재계산하는 대신 각 level version에 최초 형성·재접촉·이탈 사건을 append-only evidence로 연결한다. 09가 레벨 형성 이후 반응만 평가할 수 있어 selection/lookahead 오염을 줄인다.

### 5.4 Coordinate uncertainty band

OHLCV 추정 profile의 불확실성을 숨기지 않고 bucket size, tick size, 여러 해상도 분산으로 `uncertainty`를 산출한다. 04의 stop은 단일 mid가 아니라 `band + uncertainty + execution buffer` 바깥에서 계산한다.

## 6. 구현 판단

| 자산 | 상태 | V3 처분 |
|---|---|---|
| historical `trade/observe/analysis/volume_profile.py` v2 | pre-purge 구현·테스트 이력, env 결합 | range-overlap 수식은 현행 V3에 별도 검증되어 부분 착지 |
| historical v1 profile/bonus | pre-purge 역할 혼합 | 폐기. 방향 bonus는 02 금지 |
| historical `trade/levels/model.py` | pre-purge 부분 적합 | 타입 아이디어만 참고; 현행 authority 아님 |
| historical `trade/levels/api.py` | pre-purge 부분 적합·수치 잠정 | chain 실패모드 참고만; ATR 계수 승격 금지 |
| historical swing/key/session | pre-purge 구현 이력 | 현행 V3 producer 계약으로 재작성 필요 |
| historical fib/trendline | pre-purge 구현 이력 | 02 기본 producer 제외 |
| historical projected liquidation | pre-purge 투영 | D02-05 승인에 따라 02 catalog 미등록 |

## 7. L2 naked POC용 profile epoch와 touch lifecycle (2026-07-16)

legacy `NakedPOCRevisit`는 마지막 48개 H1을 36개 prior + 12개 recent로 매 tick 다시 나눈다. 이 좌표는
시간이 한 칸 이동할 때 prior 구성과 POC가 함께 바뀌므로, 동일 세션의 미체결 POC를 추적하는 계약이 아니다.
V3 L2는 legacy 수치 parity가 아니라 다음의 안정된 02 사실로 재작성한다.

```text
NakedPocFact
  profile_id, symbol, timeframe=1h
  session_policy=UTC_DAILY, session_open, session_close
  formed_at, profile_config_fingerprint, allocation_method
  poc_band(low, mid, high), poc_volume_share
  state=UNTOUCHED|TOUCHED|UNKNOWN|EXPIRED
  untouched_through, first_touch_at, age_sessions
  source_frame_id, source_watermark
```

- Binance event-time의 UTC 00:00~24:00에 정확히 정렬된 **완결 24개 H1**만 profile epoch가 된다. KST 또는
  평가시점 rolling 36h와 섞지 않는다.
- V3 range-overlap profile을 사용하고 POC 단일가격이 아니라 해당 bin 전체를 band로 보존한다.
- session close 이후 평가 watermark까지 모든 폐쇄 H1 bar를 스캔한다. `bar.low <= band.high &&
  bar.high >= band.low`이면 보수적으로 spent=`TOUCHED`; OHLC만으로 dwell/체결량 acceptance를 추정하지 않는다.
- 원시 이력으로 동일 상태를 재구성할 수 있어 초기 구현은 별도 mutable store가 필요 없다. 향후 store는 cache일
  뿐이며 replay 결과와 byte-equivalent여야 한다.
- 현재 available history 안에서 continuity가 증명되지 않으면 `UNKNOWN`이며 전략은 사용할 수 없다.

외부 근거는 제한적이다. 2025 WIG20 연구는 전일 POC 도달 후 눈에 띄는 반응을 보고하지만 단일 지수·6개월
관찰이며 crypto 수익성이나 naked POC 10-session fill을 입증하지 않는다. 2021 연구는 POC를 equilibrium
price로 해석하는 이론적 근거다. TradingView의 survival-analysis 도구와 실무 자료는 session-close level,
censoring, age/distance/sample-size의 필요성을 보여주는 설계 아이디어일 뿐 검증 권위가 아니다. legacy의
"10세션 80%" 문구는 원자료를 찾지 못했으므로 폐기한다.

- Jóźwicki & Trippner, *Use of the volume profile in making investment decisions on the stock market*, 2025.
- Chutka & Rebetak, *The volume profile method and its theoretical connection with microeconomic theory*, 2021.
- TradingView, *Naked POC Magnetism - Fill Probability & Median Wait*, 2026 (실무 방법론, 비권위).

## 8. 검증 질문

1. 같은 frame/config를 100회 계산해 byte-stable한가?
2. watermark 이후 봉을 추가해도 과거 frame 결과가 변하지 않는가?
3. 넓은 봉의 volume이 midpoint에 몰리지 않고 총량이 보존되는가?
4. bimodal profile에서 두 HVN과 사이 LVN이 분리되는가?
5. stale/unknown-time candle이면 book quality가 정상으로 승격되지 않는가?
6. 빈 book에서 하위 계층이 임의 좌표를 만들지 않는가?
7. Level ID와 provenance로 04 scenario 좌표를 완전히 재생할 수 있는가?

---

## VPVR 좌표 선택 — 외부 이론 (Stage 0 A3, 2026-07-16 · Grok. 설계 SSOT = `04_scenario/research.md §SL/TP 산출`)

> Auction Market Theory(Steidlmayer/Dalton): VA≈거래 68–70%, POC=최다거래 공정가. HVN=수용(지지/저항), LVN=거부(빠른 통과). 근거 = 다출처 합의(높음). nPOC 자석·벤더 수치 = 가설.

**좌표 → 용도 매핑 (02가 04에 공급):**
- **HVN outer edge** = SL 1순위 좌표(Long은 아래, Short은 위 + 버퍼). 이탈 = 센티 전환.
- **LVN** = 통과 구간 → SL을 LVN **안쪽**에 두지 말 것. 돌파 TP 경로.
- **POC / VAH·VAL** = 중간 TP·트레일 앵커. 밸런스 데이 range 페이드는 VA 가장자리.
- **nPOC(미재방문 POC)** = TP 후보·자석(가설 — 성공률 공개통계 약함). 코인 24/7 세션 정의 필요.
- 프로파일 창 = 셋업과 **같은 이벤트 구간**(스윙 composite/session), 화면 VPVR 맹신 금지.
- 다중 TF: HTF HVN/POC로 존, LTF 스윙으로 정밀 좌표.

## 9. D02-05 producer family 계약 조사 (2026-07-30)

### 9.1 current-tree 재분류

| family | current disposition | 핵심 근거 |
|---|---|---|
| per-TF VPVR | operational, profile publication partial | `profile.py:316-357`, `book.py:235-268` |
| confirmed swing cluster | operational H1+, provenance partial | `swing.py:250-315`, `book.py:216-234` |
| UTC daily naked POC | operational special fact, readiness/lifecycle partial | `naked_poc.py:100-235`, `models.py:146,200-210` |
| session/round/AVWAP | enum-only, planned | `models.py:38-46`; producer/callsite not found in inspected levels/runtime scope |
| projected liquidation / density | 02 schema-only; position projection is 06/08 | `models.py:46,82`, `risk/liquidation.py:12-35` |

가장 큰 contract gap은 알고리즘 부재보다 **typed disposition과 assessment frontier 부재**다. profile `None`, swing `()`,
naked POC `()`가 coverage 부족·구조 abstain·valid empty·failure를 합치고, mark gate가 candle-only producer output까지
삭제한다. D02-05는 producer별 exact scope result와 mark-free content를 우선한다.

### 9.2 외부 보조 근거와 채택 한계

- TradingView, *Volume profile indicators: basic concepts*:
  https://www.tradingview.com/support/solutions/43000502040-volume-profile-indicators-basic-concepts/
  — volume profile은 정해진 time period와 price rows의 volume histogram이며, lower-timeframe data/row 설정에 결과가
  종속된다고 설명한다. 채택: profile scope·resolution·source-volume unit을 semantic identity에 포함. 비채택: 해당 서비스의
  내부 allocation을 현행 수식 권위로 사용하지 않음.
- TradingView, *Periodic Volume Profile*:
  https://www.tradingview.com/support/solutions/43000703071-periodic-volume-profile/
  — POC/VAH/VAL과 value-area percentage가 period/profile 설정에 종속됨을 확인. 채택: VAH/VAL을 버리지 않는
  `ProfileLayerFact`. 이번 slice에서 VAH/VAL을 persistent candidate로 자동 승격하지 않음.
- TradingView, *Anchored VWAP drawing tool*:
  https://www.tradingview.com/support/solutions/43000669764-anchored-vwap-drawing-tool/
  — AVWAP는 선택한 anchor point부터의 volume-weighted average다. 채택: anchor ref를 overlay semantic identity에 포함.
  추가 안전 계약: retrospective anchor가 N+k에서 confirm되면 N부터 계산할 수 있어도 N+k 전 publication 금지.
- Binance official spot WebSocket docs mirror:
  https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-streams.md
  — kline payload가 start/close/event time과 closed flag `x`를 분리함을 확인. 채택: closed source refs와 event/available
  clocks 분리. Futures execution authority는 여전히 로컬 D01 adapter/tests와 공식 product spec 대조가 필요하다.

Exa search는 `mcp.exa.ai ENOTFOUND`, Jina shell fetch는 `r.jina.ai` DNS failure였다. 네이티브 검색으로 공식/기관성
페이지를 보완했으며, 소셜·블로그 수치나 전략 성과 주장은 채택하지 않았다.

### 9.3 D02-02 A34 superseding disposition

과거 §6의 “projected liquidation = score-only evidence”는 source/authority가 모호하다. D02-05가 다음처럼 교정한다.

- own-position projected liquidation price = 06/08 risk/manage authority, 02 금지.
- current force-order cascade = 01 time/side/notional flow, price density가 아님.
- market-wide liquidation price-density = exact price-bucket source/coverage/model contract가 승인되기 전 02 catalog 미등록.
- `LevelKind.PROJECTED_LIQUIDATION`과 scalar `liquidation_density`는 target 02 schema에서 제거 제안.

## 10. D02-06 canonical merge·major projection 조사 (2026-07-30)

### 10.1 current-tree 분류

| surface | disposition | evidence |
|---|---|---|
| VPVR peak suppression/snap/remerge | operational producer-local | `profile.py:188-270` |
| confirmed swing clustering | operational producer-local | `swing.py:208-315` |
| cross-source/cross-TF canonical merge | not found in inspected levels/tests scope | `book.py:170-272` flat append+sort |
| common major projection | not found; consumer-local filters only | `query.py:169-234`, manage kind filters |
| uncertainty | partial | VPVR=`bin/2`, swing=`span/2`; tick/instability aggregation 없음 |
| tick/ATR/max-width authority | schema/partial only | tick inert; ATR=prominence only; max-band field 없음 |

현행 VPVR remerge는 현재 kept representative와만 비교하므로 rising chain이 first-to-last separation을 넘겨도 중간 peak를
차례로 제거할 수 있다. swing은 span cap이 있어 megaband를 막지만 arithmetic mean과 leftmost equal-gap 선택을 쓴다. 둘 다
producer-local 회귀 자산이며 common canonical partition·semantic ambiguity·cross-kind compatibility 증거가 아니다.

### 10.2 historical V2에서 채택하지 않은 수치

`git show 5dbc104^:trade/levels/api.py`의 `0.5×ATR` merge tolerance, `0.4%×price` cap, `1.0×ATR` max width,
`0.5×ATR` MTF matching은 소스 자체가 모두 잠정/forward 검증 대상으로 기록했다. mark-dependent role과 broad exception도
현 승인 계약에 위배된다. 따라서 실패사례(chain megaband·HTF swallowing)만 채택하고 수치는 target authority로 승격하지 않는다.

### 10.3 외부 수학 근거

- SciPy complete linkage: https://docs.scipy.org/doc/scipy/reference/generated/scipy.cluster.hierarchy.complete.html
  — 두 cluster의 farthest-point/max distance를 사용한다. 채택: 전체 member diameter/span cap. 라이브러리 구현 자체는 의존하지 않음.
- SciPy linkage: https://docs.scipy.org/doc/scipy/reference/generated/scipy.cluster.hierarchy.linkage.html
  — linkage가 distance matrix와 merge 순서를 명시함을 확인. 채택: metric·input set·tie disposition을 recipe identity에 포함.
- scikit-learn clustering guide: https://scikit-learn.org/stable/modules/clustering.html
  — single linkage가 noise에 brittle하고 complete/average와 다른 cluster-shape bias가 있음을 확인. 채택: 인접-pair chaining 금지.
- Stanford IR book, single/complete link: https://nlp.stanford.edu/IR-book/html/htmledition/single-link-and-complete-link-clustering-1.html
  — local nearest connection이 긴 chain을 만드는 failure mode를 설명한다. 채택: A~B, B~C, A!~C hostile fixture.
- Holý & Tomanová, *Modeling Price Clustering in High-Frequency Prices*: https://arxiv.org/abs/2102.12112
  — tick multiple price clustering과 volatility 관계가 시간척도에 따라 달라질 수 있음을 확인. 채택: authoritative tick-domain과
  horizon-specific scale; 비채택: 논문의 모델을 구조 merge 공식으로 직접 사용.

Exa는 doctor에서 available로 표시됐지만 실제 호출은 `mcp.exa.ai ENOTFOUND`였다. native search로 공식 library 문서와 논문을
교차했고 마케팅 성과수치·소셜 전략 주장은 채택하지 않았다.

### 10.4 설계 결론

1. canonical merge는 mark·side·entry·position·consumer/latest ATR과 무관한 base structure 계산이다.
2. merge scale은 input 전 base catalog가 고정한 canonical merge scope+resolution class의 tick, fee floor, class width만 사용하고
   candidate-set max resolution나 named major policy로 사후 팽창시키지 않는다. D02-06 승인 계약의
   `MajorProfileLayerPolicyRef`가 merge와 분리된 named projection identity·spacing을 소유하며, ATR은 identity merge가 아니라
   그 projection의 horizon spacing에만 exact frozen ref로 허용한다.
3. compatibility graph의 maximal valid cluster가 겹치면 arrival/ID winner를 만들지 않고 typed ambiguity다.
4. representative는 origin-family flood를 막는 capped family-balanced weighted-median set에서 파생한다.
5. uncertainty는 member measurement, between-member dispersion, resolution instability, tick quantization을 보존하며 evidence 수가
   늘었다는 이유만으로 축소하지 않는다.
6. major는 base catalog를 삭제하지 않는 named projection이다. rank displacement는 tombstone/lineage disappearance가 아니다.

## 11. D02-07 query·consumer·geometry boundary 조사 (2026-07-30)

### 11.1 current-tree 분류

| surface | current evidence | classification |
|---|---|---|
| `nearest_support/resistance` | `query.py:169-200`, frozen role partition에서 `mid<price`/`mid>price`, raw `Level|None` | operational, target full-band relation/PIT/result authority 미완 |
| `levels_between` | `query.py:203-210`, S/R(+optional nodes)의 mid inclusive | operational in 08, band-intersection/path semantics 미완 |
| `invalidation_candidates` | `query.py:213-234`, side+entry band로 strict outer-edge filter | implemented+tested, production call not found in inspected scope |
| 03 direct traversal | A/B/S가 structural partitions를, L2가 `naked_pocs` special facts를 직접 읽음 | operational 4 callsite groups, typed query ref 미배선 |
| 04 direct traversal | opinion anchor, pattern retest, materializer presence gate, 13 weapon TP blueprints | operational, actual-used-anchor proof 미배선 |
| 05/06 | LevelBook direct import/query 없음; copied scenario geometry 간접 소비 | indirect consumer, current continuity proof 미배선 |
| 08 queries | evidence/payoff/barrier에서 nearest 10 callsites, between 1; manage가 latest snapshot으로 book 재조립 | operational, birth/current pin·readiness totality 미완 |
| UI summary | scan이 raw partition을 bounded slice | operational display, authority=false 표기 필요 |

current architecture census는 nearest callsite와 13 weapon TP kind admission을 정적으로 잠그지만
(`tests/auto_trade/levels/test_architecture.py:26-97,121-230`), committed publication/query result/actual-used geometry ref를
증명하지 않는다. `LevelRelationView`, typed query spec/result, durable query trace, full structure revision ref는 inspected production
scope에서 찾지 못했다. 이는 부재 일반화가 아니라 위 파일·호출부 범위의 판정이다.

### 11.2 실배선에서 확인한 실패모드

1. current role은 build mark로 만들어져 later query reference가 band를 통과해도 partition이 바뀌지 않는다
   (`book.py:223-268`, `query.py:169-200`).
2. `nearest_*`의 `None`은 assessed empty, unusable, unjudged, ambiguity를 구분하지 않는다. 08 pyramid의 dependency readiness는
   degraded/profile-error, barrier `None`, legacy abstained flag를 하나의 total query disposition으로 결박하지 않아 일부 조합이
   clear-runway/risk-increase로 해석될 수 있다 (`manage/barrier_facts.py:417-441,521-527`).
3. current query는 raw in-memory book/float/string을 받고 raw Level을 반환해 committed source, read boundary, cutoff, result durability가
   없다. manage는 latest snapshot을 읽어 book을 다시 만든다 (`app/manage_execution.py:3939-3947`).
4. 04는 kind 존재를 확인하지만 실제 사용 geometry가 그 kind/query hit인지 증명하지 않는다
   (`scenario/materializer.py:349-362`). Scenario/05는 string anchor ID와 copied band를 소비해 birth revision과 current continuity를
   분리하지 못한다.
5. POC/LVN은 `nodes` boolean surface로 함께 묶이지만 target capability는 각각 MAGNET/TRANSIT_CORRIDOR다. barrier nearest,
   corridor intersection, target candidate는 같은 query meaning이 아니다.

### 11.3 외부 근거와 채택 범위

- PostgreSQL 공식 range type 문서: https://www.postgresql.org/docs/17/rangetypes.html
  — lower/upper inclusivity, empty range, canonical representation, overlap/adjacency를 별도 개념으로 둔다. 채택: endpoint openness와
  empty domain을 query spec identity에 포함. 비채택: PostgreSQL storage/index 구현 자체.
- Allen interval algebra summary (UCI): https://ics.uci.edu/~alspaugh/cls/shr/allen.html
  — before/meets/overlaps/contains/starts/finishes/equal과 inverse가 interval 관계를 분할한다. 채택: midpoint boolean 대신
  endpoint 기반 disjoint/overlap shape를 total하게 분리. 비채택: temporal relation composition table을 price query에 그대로 도입.
- Python `bisect` 공식 문서: https://docs.python.org/3/library/bisect.html
  — sorted insertion point는 equality winner를 결정하지 않고 `<` 비교만 사용하며 concurrent mutation은 안전하지 않다. 채택:
  canonical ordering과 economic winner/tie를 분리하고 frozen immutable input에서만 bounded search. 비채택: mutable list insertion.

Exa는 doctor에서 available였지만 actual call은 `mcp.exa.ai ENOTFOUND`였다. native search로 공식 PostgreSQL/Python 문서와 UCI
interval 자료를 확인했다. 외부 자료는 구간 표현 형식의 보조 근거이며 local consumer authority·risk 판정은 실코드가 소유한다.

### 11.4 설계 결론

1. query authority는 `committed catalog/major ref + pinned reference + generated callsite/purpose binding + frozen boundary`의 exact
   closure이며 latest/rebuild는 target에서 금지한다.
2. structural band는 closed interval이다. point/band/path query는 endpoint inclusion과 predicate를 명시하고 mid-only 관계를 쓰지 않는다.
3. `ASSESSED_EMPTY`만 absence다. merge/major ambiguity, quarantine, PIT, resource, invalid spec은 hit 0이어도 clear runway가 아니다.
4. 02는 relation-neutral band/capability/query facts를 반환한다. side·entry·SL·TP·payoff·break/reclaim verdict는 03/04/08이 소유한다.
5. single-return semantic tie와 top-K cutoff tie는 ID/order winner 없이 typed ambiguity다. authoritative decision result는 pagination/
   truncation 없이 bounded full-set이며 UI page는 authority=false projection이다.
6. 03 opinion→04 actual-used-anchor→05 current proof→08 birth/current journal→09 attribution에 exact query/structure refs를 보존한다.

## 12. D02-08 code·store·atomic cutover 조사 (2026-07-30)

### 12.1 current code/store 분류

| surface | current evidence | classification |
|---|---|---|
| levels contracts/codecs/store | target `LevelBookContent`, `AppendPublicationRequest`, `CommittedPublicationRef`, typed query/result/anchor code hit 0 | not found in inspected `00_auto_trade/src/auto_trade` + tests scope |
| scan assembly | `app/scan.py:777-835`가 in-memory `build_level_book` 뒤 같은 raw book을 03/04에 전달 | operational transitional single-process path |
| manage levels | `app/manage_execution.py:1145-1157,1345-1362,3939-3947`가 registry latest snapshot으로 book 재조립 | operational transitional latest/rebuild path |
| snapshot registry | `app/snapshot_registry.py:24-27,41-70` latest-only in-memory, restart/history durable ref 없음 | operational mark SSOT, canonical levels history 아님 |
| observation snapshot DB | `infra/observation_snapshots.py:1-39,119-132,193-253` fat JSON summary, fail-soft, 3-day retention | authority=false projection only |
| scenario durability | candidate+legs는 one `BEGIN IMMEDIATE` transaction; existing scenario ID는 `INSERT OR IGNORE` | operational atomic row bundle, divergent payload conflict 검증 미완 |
| decision journal | append-only ID, same-ID divergent payload conflict, stored digest/corruption guard | reusable store discipline, D02 store 자체는 아님 |
| backup/restore | D01-06 계약은 WAL-coherent backup+manifest+empty-path restore를 요구; inspected infra에 target backup 구현 hit 0 | docs-approved, implementation not found in inspected scope |

`observation_snapshots.levels_json`은 supports/resistances/nodes를 bounded slice로 줄인 dashboard mirror이며 authoritative full
content/dependency/lineage/query ref가 아니다. writer failure는 scan을 중단하지 않고 warning으로 삼키므로 structural decision
authority로 승격할 수 없다. `latest_all()`의 insertion sequence와 event-time latest가 다를 수 있는 projection 결함도 별도 S2이며,
D02 store 설계 근거로 재사용하지 않는다.

### 12.2 재사용할 로컬 durable pattern과 채택 제한

1. `infra/scenario_store.py:641-717`의 one-transaction candidate+leg insert와 FK/CAS discipline은 atomic bundle 참고다.
   `INSERT OR IGNORE` duplicate semantics는 D02에 채택하지 않고 same key+different digest conflict로 강화한다.
2. `infra/decision_journal.py`의 append-only logical ID, exact idempotent retry, divergent payload conflict, read-time digest/corruption
   guard를 canonical publication/receipt에 채택한다.
3. dedicated WAL DB isolation 패턴은 채택하되 authority store failure를 observation sink처럼 fail-soft 성공으로 세탁하지 않는다.
4. D01-06 승인 retention/backup 계약을 상속한다. 3-day TTL·raw file copy·checksum restamp·corrupt row delete는 canonical evidence에 금지한다.
5. cross-SQLite-file write를 atomic transaction으로 부르지 않는다. current 03/04/08은 reusable shared query를 D02 store에서
   먼저 COMMITTED하는 route만 쓴다. 현 manifest의 `ATOMIC_EMBED=DISALLOWED`; future embed는 별도 owner 승인+구체 API/schema
   후에만 가능하다. cross-plane projection은 outbox+apply ledger다.

### 12.3 target code ownership 결론

- `levels/contracts.py`: D02-01~07 approved semantic types/refs/status only; I/O 0.
- `levels/codec.py`: domain-separated canonical encode/decode/digest and golden vectors.
- `levels/assembly.py`: producer manifest runner, merge/lineage reduction, append request construction; store receipt 생성 금지.
- `levels/query.py`: approved typed query pure evaluator로 교체; DB/latest/side/order policy 0.
- `infra/level_publications.py`: dedicated `levels.sqlite3` schema, PREPARED→VISIBLE→COMMITTED, stage/lineage/candidate CAS,
  committed reader, reconciler, projection outbox.
- `app/level_pipeline.py`, `app/level_pipeline_bootstrap.py`: root refs pin→assemble→commit→query orchestration과 isolated construction.
- `app/scan.py`, `app/bootstrap.py`, `app/manage_execution.py`: 최종 composition/cutover. 직접 builder/latest rebuild 제거.
- consumer/owner의 exact create/modify/delete/BLOCKED path·symbol·AST-access set은 normative
  [`CODEX_DESIGN.md` §85.1](CODEX_DESIGN.md#851-exact-file-ownership--cutover-matrix)이 소유한다. D05/D06은 owner 승인 전
  meaning을 확정하지 않고, 07 durable owner는 `infra/effect_store.py`로 고정한다.

### 12.4 cutover와 failure 결론

1. runtime dual-write/shadow/env flag를 만들지 않는다. offline codec/state/semantic replay와 production composition fixture로 검증한 뒤
   one composition에서 target-only로 전환한다.
2. cutover manifest는 old callsite exact set과 target generated binding exact set을 모두 봉인한다. direct traversal/helper/latest rebuild
   0, durable result/actual-used closure 100% 전에는 target authority 활성화 주장을 하지 않는다.
3. D02 store busy/disk-full/corrupt/unavailable이면 entry·ADD·structure-dependent manage는 `ABSTAIN|REJECT`; zero-hit clear runway 0.
   effect-store truth로 계속할 수 있는 것은 already-committed resting protection/fill handling, manual/full flatten,
   quantity-only reduce, risk-increasing resting order cancel뿐이다. new/replaced/rearmed price geometry, old protection retire,
   compound action은 D06 max-path proof 없이 금지한다. journal 실패는 best-effort `ATTRIBUTION_GAP`이지 허용 범위 확장이 아니다.
4. restart는 PREPARED/VISIBLE reconcile, integrity/codec/chain check, outbox replay, projection rebuild, generated catalog closure 후에만
   levels capability를 READY로 복원한다. process alive나 DB open만으로 recovered라 하지 않는다.
5. open scenario/order/position/effect/learning/replay가 참조한 publication은 prune 금지다. backup은 SQLite backup API 또는
   WAL-coherent snapshot+sequence/checksum/schema manifest를 쓰고 빈 경로 restore+integrity+chain+ref closure+projection parity를 검증한다.

### 12.5 외부 조사 상태

`agent-reach doctor`는 Exa를 available로 표시했지만 actual call은 `mcp.exa.ai ENOTFOUND`였다. SQLite/Python 공식 문서 URL의
native/Jina fetch도 현재 네트워크에서 본문을 반환하지 않았다. 따라서 이번 설계는 외부 문서 내용을 사실근거로 인용하지 않고,
승인된 D01/D02 계약과 현재 repository의 SQLite transaction/CAS/corruption tests만 authority로 사용한다.

## 13. D02-09 acceptance proof·fault-injection 조사 (2026-07-30)

### 13.1 current proof surface 분류

1. D02 target publication/store/query/proof type은 `00_auto_trade/src`, `tests/auto_trade`, `scripts` exact symbol 검색에서
   **not found in inspected scope**다. 현재 D02-09 1~40을 PASS로 표시할 수 없다.
2. 재사용 가능한 패턴은 `test_decision_journal.py`의 byte-preserving migration/tamper/conflict, `test_scenario_store.py`의
   CAS+outbox/real BUSY lock, `test_effect_store.py`의 statement rollback, `test_composition.py`의 AST dynamic-import negative
   fixture, `test_shadow_x10_crash.py`의 restart topology다. 이들은 **reference pattern**이지 D02 proof가 아니다.
3. current X10 “crash/restart”는 대부분 같은 pytest process에서 object A를 버리고 object B를 만드는 형태다.
   abrupt process death/WAL recovery/fsync 증거로 승격하지 않는다.
4. current levels census는 text/regex 중심이므로 alias·re-export·bound method·`getattr`·dynamic import를 모두 증명하지
   못한다. exact file+symbol+AST-access-kind manifest와 poison runtime fixture가 함께 필요하다.
5. `safety_invariant_check.py`는 중요한 보조 가드지만 string/regex 검사이므로 D02 transitive capability-zero의
   단독 증거가 아니다.

### 13.2 official source 교차

- SQLite [Online Backup API](https://www.sqlite.org/backup.html)는 완료된 backup이 source의 시작 시점 snapshot을 만드는
  정식 경로를 제공한다. Python 표준 `sqlite3.Connection.backup()`도 동시 접근 중 backup을 지원한다.
- SQLite [WAL 문서](https://www.sqlite.org/wal.html)는 WAL이 DB 영속 상태의 일부이며 DB와 분리해 복사/이동하면
  committed transaction 유실 또는 corruption이 생길 수 있음을 명시한다. raw `cp` 단독은 proof가 아니다.
- SQLite [result code](https://www.sqlite.org/rescode.html)는 BUSY, FULL, IOERR, CORRUPT를 별개 실패 클래스로 구분한다.
  error message 문자열만이 아니라 extended code/name→typed disposition mapping을 검증해야 한다.
- pytest [monkeypatch 문서](https://docs.pytest.org/en/stable/how-to/monkeypatch.html)는 patch를 test scope에서 복원하는
  방법을 제공한다. 다만 mocked IOERR는 adapter mapping만 증명하며 SQLite engine/VFS 장애 증거가 아니다.

### 13.3 proof 설계 결론

1. D01-09의 `ProofRunStarted→AcceptanceCaseCatalog→FaultInjectionAck→OracleResult→IndependentVerifierManifest`
   artifact contract을 그대로 상속하고 D02용 평행 proof system을 만들지 않는다.
2. harness verdict를 신뢰하지 않고 verifier가 sealed case catalog와 raw rows/process trace에서 verdict를 별도 재계산한다.
3. SQLite file byte equality는 page/freelist/WAL layout 때문에 oracle로 쓰지 않는다. canonical logical row bytes/set-root,
   store identity/sequence/head/ref closure, `integrity_check`/`foreign_key_check`를 분리한다.
4. semantic failpoint, real SQLite engine fault, abrupt child-process death를 서로 다른 proof class로 보존한다. Python exception을
   “power loss”로, object reconstruction을 “process crash”로 서술하지 않는다.
5. BUSY는 competing `BEGIN IMMEDIATE`, FULL은 bounded `max_page_count`, logical/physical CORRUPT는 별도 fixture로
   증명한다. real IOERR engine proof는 현 표준라이브러리만으로 결정적 생성하지 못했으므로,
   승인된 faulting VFS 기제가 없으면 닫힌 proof verdict의
   `INCONCLUSIVE(reason_code=BLOCKED_UNAPPROVED_FAULT_VFS)`로 남긴다. 또한 현재 Python 3.9.6의 `sqlite3`
   exception은 실측상 `sqlite_errorcode/sqlite_errorname`을 제공하지 않았으므로 message parsing으로 추정하지 않고
   승인된 runtime/adapter가 생길 때까지 `BLOCKED_SQLITE_RESULT_CODE_RUNTIME`으로 분리한다.

### 13.3 post-draft REFUTE에서 채택한 근본 보완

- D01 F0의 child+descendant OS default-deny egress와 append-only attempt ledger를 D02 proof에 명시 상속했다.
- acceptance 1~40 각각에 stable positive/negative case ID, exact nodeid, fault/fresh-process class, mandatory oracle,
  minimum cardinality를 봉인했다. ACC18은 current zero/reject와 future concrete-owner atomicity가 모두 mandatory이며 후자가
  없으면 whole proof가 INCONCLUSIVE다.
- semantic store port와 low-level infra DB seam을 분리하고 result/transaction/migration/backup/error/open/close protocol을 완결했다.
- raw bundle과 independent verifier attestation을 서로 다른 digest root로 봉인해 self-hash/검증자 mutation 순환을 제거했다.
- retention 4개 crash seam, migration statement별 before/after, backup snapshot/manifest/READY seam과 fresh replay를 명시했다.
- D05/D06 opaque proof는 byte equality뿐 아니라 decoder import guard, semantic poison, access trace로 non-interpretation을 검증한다.
