---
type: research
status: active
updated: 2026-07-16
component: 02_levels
tags: [crypto, flow_v3, levels, vpvr, support-resistance]
authority: implementation research
---

# 02_levels 자료조사

> 조사일: 2026-07-16
> 범위: `01_flow_V3/02_levels/Goal.md`, 01 관측 계약, `trade/levels/**`, `trade/observe/analysis/volume_profile.py`, 관련 테스트와 소비부.
> 목적: 02를 방향 결정기가 아닌, 과거 시점 재생이 가능한 구조 좌표 SSOT로 만든다.

## 1. 결론

02의 핵심 산출물은 단순한 `POC/VAH/VAL` 세 숫자가 아니라 다음 속성을 함께 가진 불변 `LevelBook`이다.

1. 어떤 닫힌 봉과 watermark로 계산했는지 추적 가능하다.
2. POC/HVN은 거래 집중 구조, LVN은 저거래 통과 구조로 역할을 분리한다.
3. 스윙·세션·라운드·AVWAP은 별도 의견이 아니라 VPVR 노드에 붙는 독립 증거다.
4. base 좌표와 원시 증거만 제공하고 long/short, 돌파/반등 판정은 하지 않는다.
5. 빈 입력·오염 입력은 가짜 좌표가 아니라 명시적 품질 상태가 된다.

공격성은 레벨 개수를 늘리거나 검증되지 않은 strength를 과대평가하는 데서 나오지 않는다. 좁고 재현 가능한 구조 좌표를 04의 손익비 설계와 07의 체결 가능성에 연결하여, 손절 거리를 줄일 수 있을 때만 더 큰 위험 예산을 허용하는 방식이어야 한다.

## 2. 로컬 구현에서 확인한 사실

### 2.1 재사용 가치가 높은 자산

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
| `trade/observe/analysis/volume_profile.py` v2 | 구현·테스트됨, env 결합 | range-overlap 수식만 이식, config 주입형으로 재작성 |
| v1 profile/bonus | 구현됨, 역할 혼합 | 폐기. 방향 bonus는 02 금지 |
| `trade/levels/model.py` | 부분 적합 | 타입 아이디어 하베스트, provenance/quality 포함 신규 schema |
| `trade/levels/api.py` | 부분 적합 | TF/merge/touch 알고리즘 선별 이식, broad exception 제거 |
| swing/key/session | 구현됨 | 확인시점·source metadata를 추가해 adapter로 이식 |

## 8. L2 naked POC용 profile epoch와 touch lifecycle (2026-07-16)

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
| fib | 구현됨, 경제 근거 약함 | 기본 major producer에서 제외; 연구 evidence로만 보존 가능 |
| trendline | 구현됨 | 수평 LevelBook에 편입하지 않고 03 동적 구조 evidence로 이동 |
| projected liquidation | 부분 구현 | score-only evidence, 단독 level 금지 |

## 7. 검증 질문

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
