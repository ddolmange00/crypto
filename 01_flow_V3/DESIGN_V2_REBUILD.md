---
type: plan
status: adopted 2026-09-08 (대표님 판정 5건) — 실행 중
updated: 2026-09-08
tags: [crypto, v2-rebuild, joint-pm, claude-fable, codex-astra, roadmap]
authority: 채택됨 — 실행 큐 권위는 PLAN.md §V2 rebuild, 이 문서는 설계 근거 + §15 대표님 판정 반영본
authors: PM-A Claude Fable (lead) · PM-B Codex gpt-6-astra (xhigh, 저장소 읽기 전용 3라운드)
---

# V2 전면 재설계 — Claude Fable × Codex Astra 공동 PM 실행 계획

> **대표님 지시(2026-09-07 원문):** "지금 버전을 V1이라고 하고 … ui위젯도 그렇고 전략도 그렇고 트레이딩 방식도 그렇고 완전히 재설계 갈아엎는 수준으로 … 둘이 PM으로 협력해서 팀원들 이끌면서 … 바로 실행은 말고 … 데이터 수집하는건 지금 있는거 반영해서 가져올건 가져오고 추가할거 추가하고 개편할거 개편해서 내 개입없이 … 매일 전체 시드 수익이 20퍼 이상 안정적으로 나오도록, 적어도 월 50%이상 나오도록 플랜."
> **명명:** 제품 명칭은 대표님 호칭대로 현행 = **V1**, 재설계 = **V2** 로 바꾸되 현재 코드·설계 경로(`00_auto_trade`·`01_flow_V3`)와 문서 권위는 유지한다. 이번 재설계에 경로 이동은 포함하지 않는다. 역사 문서 `docs/research/2026-08-08-flow-v2-archive/flow_V2/`(`5dbc104` purge 봇)와는 무관.
> **작성 방법:** 인벤토리 = opus researcher 3명(데이터 플레인·트레이딩 로직·오퍼레이터 표면) + lead 원장 직접 집계. PM-A 초안 → PM-B R1(독립 설계·REFUTE, 1,134s) → 병합 → PM-B R2(오귀속 점검·절별 판정 = **dissent**, 정정 문장 제시) → 정정 반영 → PM-B R3 **sign-with-edits**(핵심 정정 반영 확인, 잔여 3건 = 귀속 컬럼 조건·F5 행 열 밀림·검증 범위 표기) → 3건 반영(이 판). 두 PM 의 불일치·미합의는 §12 에 남긴다(합의된 척하지 않는다). `P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/auto_trade/`.

## 0. 한 줄 결론

**V2 = 결정 계약(공통 경제기하)·전략 체계(패밀리)·검증 체계(멀티심볼 리플레이·실험 하니스)·Desk 정보구조를 갈아엎고, 검증된 안전·집행·복구 장기(organ)는 재사용한다.** 목표(+20%/일 안정, 최소 +50%/월)는 북극성으로 유지하되 **현 증거로는 어느 쪽도 약속할 수 없다**(정책·시기 혼합 38건 표본평균 −0.42R, 현행 정책의 지속 기대값은 미확인). 계획이 약속하는 것은 "엣지를 발견→검증→승격하는 기계"와 "측정 사다리 M0~M4"다. 첫 착수 범위는 S01~S05 와 Desk 정보구조 설계이며, 코드 작업은 §11 의 선행조건과 파일별 단일 작성자 계약을 따른다.

## 1. 현 상태 실측 (V1, 09-07 19:1x KST)

거래·계좌·깔때기는 PM-B 가 R1 에서 직접 재집계해 lead 집계와 일치했다. WS 수신량과 기타 자원 실측은 lead 의 제공 증거이며 측정시각·방법을 항목별로 표시한다.

| 항목 | 값 | 출처·확인 |
|---|---|---|
| 라이브 | paper-shadow 봇 가동(PID 32280), kill_entries=0, 열린 포지션 0, 현재 스캔 후보 0/기권 190 | `./ctl bot status`(lead) |
| 원장(09-02 리셋 이후) | 종결 38건 · 합계 **−16.08R** · 표본평균 −0.42R · 승 10/38(26.3%) · 평균 승 +0.34R / 평균 패 −0.70R — **정책·시기 혼합 표본** | `learning.sqlite3 exit_reviews`(양 PM 일치) |
| 계좌 | 10,000 → 9,366(−6.34%) · 가격 실현 −456 · 수수료 178(**총 평가손실 대비 28%**, 가격손실 대비 39%) · 펀딩 +0.13 | `runtime.sqlite3 shadow_account_state`(양 PM 일치) |
| 일별(KST) | 09-03 −8.20R(21) · 09-04 −6.95R(12) · 09-05 −0.12R(1) · 09-06 −0.82R(4) · 09-07 0건 | PM-B 재집계(UTC 표는 09-02 3건 누락) |
| 공급(KST) | 03 발화 관측 3,201→4,430→2,403→3,620 · 04 candidate 2,419→3,207→753→781 · 06 고유 인텐트 132→207→14→27 | PM-B 재집계 — 03 발화 감소만으로 후단 축소 설명 불가 |
| 코드 | 라이브 137k LOC · 테스트 129k · 스크립트 33k · 최근 회귀 6,4xx passed | `wc -l`(lead), 세션 §4 |
| 리플레이 자산 | 5년 아카이브 BTC/ETH/SOL/XRP(→07-30) 24GB = **6TF 클라인 + markPriceKlines + metrics + fundingRate**(bookTicker 제외 → 모델북 `MODELED`) · 30일 1무기 511~767s · 단일 실행 = 단일 심볼 | `data/replay/datasets/*/manifest.json`(양 PM) |
| 호스트 WS | 09-07 19:2x lead 프로브(40s/30s): 선물 bookTicker 7,869·depth5 268 배달 · aggTrade/kline_1m/markPrice@1s 0프레임 · forceOrder 0/40s(사건 없으면 무전송, 스냅샷 20,505행 중 liq≠0 703행 — 배달 자체는 됨) · 현물 aggTrade 157/30s | 독립 확인 없음(단일 측정자) |
| 학습 원장 계측 | exit_reviews MAE **필드 없음 33/38**(0 아님) · capture_ratio 에 큰 음수(−162) · position_excursions 성숙 5행 — **조사 대상이며 그 자체로 구현 결함을 증명하지 않는다**(현 코드가 결측·음수 허용 `P/learn/exit_review.py:195,367`). 유효 관측 수·계측 도입시점·분자·분모·단위·정책 버전을 확인한 뒤 원인 분류 | lead 조회 + PM-B 코드 대조 |
| 팀 자원 | Claude fable(lead)/opus/sonnet · Codex gpt-6-astra(R1·R2 실측 가동)·gpt-5.6-sol(§10-b)·gpt-5.5 · 로컬 RTX 5070 Ti 12GB(gemma4:12b·deepseek-r1:7b·qwen3.5:9b) · `~/orca/control` 레지스트리·오케스트레이터(**일반 승인 큐 미배선** `control/orchestrator/orchestrator.py:188`) | lead 실측 |

### 1.1 무기별 전 기간 성적 (exit_reviews 38건, `cell_strategy_id` · n≤6 이라 무기 판정 근거로는 부족)

| 무기 | 로스터 | n | ΣR | 승 | avgMFE | avgCostR |
|---|---|---|---|---|---|---|
| L1_fvg_reclaim_day | ACTIVE | 5 | +0.37 | 3 | 0.73 | 0.095 |
| B_breakout_day | ACTIVE | 5 | +0.37 | 2 | 0.63 | 0.092 |
| C1_topping_reversal_swing | PASSIVE | 1 | −0.34 | 0 | 0.27 | 0.093 |
| L2_naked_poc_magnet_scalp | PASSIVE | 3 | −0.42 | 2 | 0.82 | 0.200 |
| A6_breakdown_short_swing | ACTIVE | 2 | −0.59 | 1 | 0.92 | 0.082 |
| R_gex_reversal_scalp | PASSIVE | 4 | −1.36 | 1 | 0.28 | 0.091 |
| RF6_lsr_flat_funding_scalp | PASSIVE | 1 | −1.49 | 0 | 0.00 | 0.200 |
| RF3_crowd_fade_scalp | ACTIVE | 4 | −2.64 | 1 | 0.59 | 0.200 |
| A5_htf_day_pullback | ACTIVE | 2 | −2.78 | 0 | 0.06 | 0.100 |
| A_pullback_swing | PASSIVE | 5 | −3.38 | 0 | 0.61 | 0.087 |
| BM3_day5m_transition_day | PASSIVE | 6 | −3.81 | 0 | 0.14 | 0.097 |
| S·BM1·BM2·L3·L4·RF1·RF4·C2 | — | 0 | — | — | — | — |

확실한 것: 전체 합 음수, 스캘프 왕복비용 0.2R 은 구조적으로 무겁다, 8/19 무기는 체결 0. ACTIVE/PASSIVE 는 시기별로 바뀌었으므로 과거 성과를 현 로스터로 분류하지 않는다.

## 2. 목표의 산술 번역과 냉정한 판정

**목표는 현 안전 계약 안에서 평가한다.** 선형 기대수익 곱셈은 필요조건 역산이며, 달성 판정은 전체 평가자산의 실제 복리 경로·하방·점유자본·용량으로 한다.

**산술.** 일 기대수익 ≈ r(전체 평가자산 대비 실제 위험) × μ(비용 후 E[R]) × N(전 심볼 체결 수). 심볼 수·레버리지를 여기에 다시 곱하지 않는다 — 심볼 수는 N 과 기회 상관에, 레버리지는 증거금 점유에만 들어간다.

| 목표 | 복리 환산 | 필요조건 예(r × μ × N) — 가정 시나리오, 예측 아님 |
|---|---|---|
| 일 +20% "매일 안정" | ×237/월 · 원금 3.8일마다 2배 | 1% × +0.5R × 40건 · 2% × +0.5R × 20건 · 1% × +1.0R × 20건 |
| 월 +50% | ×1.5/월 = 일복리 +1.36% | 0.5% × +0.27R × 10건 · 1% × +0.34R × 4건 |
| 현재 | −6.3%/5일 | 0.5~1% × (표본평균 −0.42R) × 0~23건 |

**용량 제한.** 현재 5심볼·심볼당 독립 포지션 중복 금지(`P/infra/config.py:14`, `P/risk/engine.py:147`) 조건에서, 하루 40개의 독립 거래를 평균 4시간 보유하는 정상상태는 평균 6.67개 동시 포지션을 요구하므로 불가능하다. 같은 조건의 이론적 상한은 하루 30건이며, 40건에는 평균 보유시간 3시간 이하가 필요하다. ADD·부분체결을 독립 거래 수로 세어 이 제약을 우회하지 않는다(균등 가동 가정의 용량 상한이지 거래량 예측이 아님). 또한 r 1% 씩 6.7개면 heat 6.7% 로 현 포트 한도(6%) 초과. 따라서 +20%/일 설계는 (더 높은 μ) ∨ (짧고 유효한 보유) ∨ (비중복 기회 배분) ∨ (위험 감소 후 추가 진입) 중 무엇을 만들지 명시해야 하며, "거래수·심볼·레버리지 동시 증가"는 해가 아니다.

**"안정적"과 연패.** 고정 비율·매 손실 −1R: r 0.5% 5연패 −2.5% · 1% −4.9% · 2% −9.6% · 4% −18.5% · 8% −34%. 승률 45% 라도 100거래 중 5연패 1회 이상 확률 92%. **산술 스트레스 모델(PM-B):** 승률 10/38, 승리 +0.3412R·손실 −0.6963R 만 반복하는 독립 두 점 모델에서, 일손실 정지 없이 300거래를 계속할 때 초기 시드 절반 이하 도달확률은 위험 0.5% 에서 약 8.39%, 1% 에서 거의 100% — 현 봇 예측값이 아니다. 뜻: 음의 엣지 상태에서 빈도를 복원하면 작은 위험으로도 붕괴한다. **일 +20% 목표와 현 일손실 킬(`daily_pnl ≤ −equity×0.05` 제동 조건, `P/infra/kill.py:510`)은 산술적 모순이 아니다.** 현 안전 계약을 유지한 상태에서 필요한 양의 엣지·빈도·보유시간·공유자본 용량을 검증하며, 목표 때문에 손실 한도를 상향하지 않는다.

**외부 base rate.** Crypto Fund Research 2025 — 헤지펀드 평균 −7.2%, 퀀트 +0.4%, 63% 손실. 목표 규모를 비교하는 참고자료다. 같은 기관의 연간·분기 자료 사이 수치 불일치(Q4 지수 −14.5% vs −7.2%)와 표본 차이가 있어 이 봇의 성공확률이나 정밀한 기준분포로 사용하지 않는다. 동일 제약에서 두 목표를 지속한 검증 자료는 `미확인`.

**페이퍼 성과의 뜻.** 페이퍼 수익률은 명시된 체결·비용 모델(`MODELED` 호가·taker 5bp/maker 2bp·λ 1bp·`SNAPSHOT_AT_DOWNLOAD` 거래소 규칙)의 결과다. 실체결 수익의 상한이나 하한으로 보장되지 않으며, 모델 민감도와 재현 한계를 별도로 평가한다(현 정책상 실거래는 영구 차단).

**측정 사다리.** 2주 통과 선언은 기각(14/14 성공도 단측 95% 하한 80.7%, 일수익은 독립도 아님).

| 단계 | 통과 조건 |
|---|---|
| M0 측정 신뢰 | 고유 기회·부분청산·종결·비용·평가자산·PIT 계보가 맞음(S01·S05) |
| M1 양의 엣지 | 비용 후 기대값·하방 추정(LCB)·미사용 holdout·비용 스트레스에서 성립 |
| M2 월 +50% | 전체 시드 실제 월수익·일별 분포·낙폭 |
| M3 일 +3·5·10% | 같은 기준으로 빈도·자본 회전·용량 |
| M4 일 +20% 안정 | 평균 + 목표 달성일 비율·일수익 하위 5% 분위·최대 낙폭/회복기간·연속 미달 기간 |

목표 달성일 비율·하위 분위·낙폭은 안정성 측정 지표이며, 대표님의 "매일" 요구를 자동으로 대체하지 않는다. 무거래일과 손실일을 포함한 전체 KST 달력일을 분모로 사용한다.

정직한 구간(`추정`, 두 PM): 현 증거로 지지되는 양의 지속수익 구간은 **아직 없다**. 1차 탐색 구간 = r 0.5~1%·μ +0.1~0.2R·2~3건/일 → 선형 일 +0.1~0.6%(월복리 +3~20%). 목표를 대신하지 않고 목표까지의 간격을 재는 지점이다. M3+ 도달 확률은 `미확인`.

## 3. 무엇을 갈아엎고 무엇을 남기나

재사용은 현 계약과 회귀를 보존한다는 뜻이며 재설계 이후의 안전 인증을 뜻하지 않는다. 검증된 결함 / 계측 한계 / 미배선 / 설계 선택을 구분하여 처분한다.

| 층 | V1 실측 판정 | V2 처분 | 합의 |
|---|---|---|---|
| 안전 불변식(mainnet 주문 0·kill·no-retreat·청산버퍼·05\|08→06→07·승인 수량 불증가·arch tests) | 검증됨 | **유지 = 제약** | 합의 |
| 10 infra·07 체결/보호/원장 원자성·복구·ctl·Telegram | 작동 | 유지(문서 stale 정정) | 합의 |
| 01 observe | 20소스 치밀 · 소비 0 다수 · 오버레이 4종 선언만 · WS 권한 혼재 | **개편**: 필드별 출처·가용시각·품질·소비 권한 계약(S02). 별도 feature store 신설은 하지 않음 | PM-B 안 채택 |
| 02 levels | 존재 | 유지(구조 목표·무효화 의미 보존 — 단순 수치화 기각) | PM-B |
| 03 strategy | 8/19 체결 0 · ΣR 음수 | **패밀리 체계로 재편**(§6): 19무기를 패밀리별 변주로 재심사. 데이터 부족·소표본·성과 미확정은 삭제 사유가 아니다(INCONCLUSIVE). 구조적 중복·계약 위반·명시적 폐기 근거가 확인된 항목만 성과 계보를 보존하며 정리 | 절충(§12-1, 일괄 삭제는 미합의) |
| 04·05·06 | 04/06 RR 계산식 상이(확정) · `adverse_entry` vs `sizing_reference` 좌표 불일치(확정, 영향 미확인) · 비용의 R 분모가 생산자(논지 무효화 거리)와 소비자(무장 스톱 거리)에서 다름(`P/app/entry_execution.py:914`, `P/scenario/feasibility_builder.py:165`, `P/risk/engine.py:266`) · RR 1.2/drift 1.8 = 미측정 prior · 미졸업 셀은 edge LCB·capacity 조건의 적용 대상이 아니지만 구조 목표·RR·비용·사이징·안전 검사는 존재(`P/risk/engine.py:129,318,401`) | **공통 경제기하 계약 재건**(S03): 계획 입력/승인 입력을 같은 계산에, 가격·수량·비용의 금액 단위와 R 분모를 결속, 승인권은 06 | 합의 |
| 05 진입 | 밴드 부등식·live frame | 진입 허용영역으로 대기/무효 판정(§7), 필요한 이벤트 통지만 추가(전면 event bus 는 uncertain) | 절충 |
| 06 사이징 | min-combine·레버리지 솔버·양자화 존재 | 재사용. 스톱은 구조 무효화+노이즈 후보 → 위험·명목·비용 동시 해 → 불가면 거부. Kelly 는 S15 에서 증거 후 | PM-B |
| 07 집행 | taker 중심, 메이커 큐 모델 미사용 | **총비용 기준**(수수료+스프레드+충격+지연+미체결 기회비용) maker/taker 선택(S12). 무조건 maker-first 기각 | PM-B |
| 08 manage | 27상황 lattice · 홀드 93%(결함 증거 아님) · 포획률 39% 는 07-26 기준선 | 상태기계 유지, **패밀리별 정책 재설계**(S13) — 5개 성숙 표본으로 정책 추정 금지 | 합의 |
| 09 learn | 원장 좋음 · 계측 한계(MAE 결측·capture 음수·strategy_id 는 payload cell) · 승격 하니스 미완(DSR/PBO 입력 미생산) | 유지 + 조회·집계 교정(S01) + 승격 증거 생산(S14) | 합의 |
| 11 replay | 단일 심볼 · 30일 10분 · 종결 수 ≠ 완전 종결(`P/replay/driver.py:911`) | **P0**: 집계 교정→멀티심볼·공유자본→실험 하니스→프로파일 후 가속(S01·S04·S05·S06) | 합의 |
| Desk :9103 | 94카드 · 표시 전용 다수 · 맹점 5 · 심볼 6/5 불일치 · 데몬 5 동거 | **정보구조 재설계**(S16): 5화면, 서버·차트 전부 교체는 불필요 | 합의 |

## 4. V2 아키텍처 (공통 결정 계약 중심)

```
공개 데이터(REST 6TF·mark/index/funding/OI·LSR·taker · WS bookTicker/depth/forceOrder · 현물 aggTrade(추가 후보) · Deribit GEX · 매크로/뉴스)
  → 관측 계약: 값·출처·event_time·received/available_at·품질 사유·유효기간·실제 소비자·계산 버전   (S02)
  → 근거 층: 구조(levels)·추세·포지셔닝·상대강도 facts
  → 전략 의견(패밀리 × 변주 manifest, boot fail-closed 유지)                                     (S08~S11)
  → 공통 경제기하: 무효화가·무장스톱·구조목표·체결가능가·허용영역·수량·위험액·비용(단위·R 분모)·정책버전·사유 (S03)
  → 기회 배분: 관찰 유니버스(5) ≠ 실행 배분(방향·상관·비용·점유자본)                                (S07)
  → 06 승인(최신 입력 재평가, 하드 안전선) → 07 paper 집행(총비용 기준 maker/taker)                 (S12)
  → 08 보호·관리(패밀리별 정책)                                                                  (S13)
  → 결정·체결·성과 원장(고유 ID·잔량·비용·KST·PIT)                                                (S01·S14)
       ├─ 랩: 계약 재생 / 연구 재생 / 승격 평가(봉인 holdout·DSR)                                   (S04·S05·S06)
       └─ Desk v2 · Telegram · 관제(위임 정책 → 승인 기록 → 실행 → 확인)                            (S16·S17)
```

위험 증가는 `(05 또는 08)→06→07`, 위험 감소·보호는 기존 `08→07` 경로를 유지한다. 신규 경제성·배분·승격 조건이나 kill 이 보호·청산을 차단하지 않는다.

## 5. 데이터 플레인 — 가져올 것 / 추가 / 개편 / 버릴 것

| 처분 | 항목 | 계약 |
|---|---|---|
| 가져옴 | REST 6TF 캔들·mark/index·funding·OI·거래소 규칙·시계 · WS bookTicker(확대 활용) · forceOrder(생산자 = `P/observe/sources/binance_ws.py`, 연결 구간/미관측 구간 구분 코드 이미 존재 `:298`) · Deribit GEX · 매크로·뉴스 | 필드별 신선도·출처 보존, 연결 성공 ≠ 수신 성공 |
| 재사용 후 공백만 추가 | **OI Δ**: 자체 축적 생산·관리 소비 경로 이미 존재(`P/app/flow_reader.py:418 → manage/flow_facts.py:354`), Desk 는 `openInterestHist` 직접 호출(`scripts/ops/desk_data.py:4734`) → 추가 히스토리 수집은 기존 경로로 해결되지 않는 coverage 공백이 확인될 때만 · **현물 aggTrade WS**(현물 흐름 근거로만, 선물 CVD 대체 금지) · 선물 aggTrade REST 폴링 승격 여부 = S02 판정 · **매크로 달력 실 fetch**(현 하드코딩 상수표 → 공식 일정·수정 이력) · Coinalyze 청산/LSR 이력(무료 키, 현행 `미재확인`) | 추가 GET 마다 소비자·보존 목적 명시 · S08 의 데이터 추가는 S02 완료에 의존 |
| 개편 | depth5 부분호가 vs 증분 로컬북 구분·갭/재동기화 검증 · forceOrder "사건 없음 vs 수집 불능" 구별(완전 청산 테이프로 간주 금지) · OI/LSR/taker/funding 파생 변화량 · 무수신 WS(kline/markPrice/선물 aggTrade)는 REST 권한 명확화 | S02 |
| 삭제 후보(확인 후) | 별도 `TOP_ACCOUNT_LSR_PATH` leg(`P/observe/sources/binance_rest.py:999` — 공용 global-account 요청 `:970` 까지 삭제하면 기존 LSR·divergence 소비 훼손) · 선언만 된 오버레이 4종 · `FinnhubEarningsSource`(호출자 0) · WS kline/markPrice 구독 | 실제 요청 endpoint 와 공유 소비자를 특정한 뒤 |
| 운영 문맥 | 고래·인물·AI 해석은 운영 목적이 있으면 유지하고 실제 소비 여부를 표시한다. 미국지수·거시 정보는 전략·관리·리스크별 소비 경로를 따로 확인하여(`P/observe/market_context.py:14`) 일괄 비소비로 분류하지 않는다 | — |

## 6. 전략층 — 엣지 패밀리 (PM-B 분류 채택, PM-A 후보 흡수)

| 패밀리 | 엣지 가설(메커니즘) | 기존 자산 | PM-A 후보 흡수 | 입장 증거 3종 |
|---|---|---|---|---|
| ① 추세 지속·변동성 확장 | 방향 지속·확장 구간에서 비용보다 큰 이동 | B·A5·A6·A·L3·BM1·BM2·BM3·C2 | F3 세션/이벤트 돌파(세션 확장 vs 발표 서프라이즈 구분) · F6 HTF 추세+피라미딩(**우선 후보**) | 메커니즘 · 구현(호스트 수신·단일 경로) · 경제성(비용·실패·중복) |
| ② 구조 회복·실패한 돌파의 회귀 | 이탈 후 회복 = 지속 실패 | L1·S·L2·L4·RF1·C1 | — | 동일 |
| ③ 심볼 간 상대 움직임 | BTC/동종 대비 상대 움직임의 후속 정보 | RS·시장관 | F4 BTC 선행 알트 지연(RS 순위와 lead-lag 는 다른 가설 — 분리 실험 S10) | 동일 + 공유자본 |
| ④ 포지셔닝·펀딩 불균형 | 과밀 포지션·비용·청산 압력의 조건부 기회 | RF3·RF4·RF6·R | F1 청산 캐스케이드 반전(청산은 추세 가속도 만듦 — 항상 반전 아님) · F2 펀딩/베이시스 회귀(**연구 후보**, 아카이브 funding·mark 활용) | 동일 |
| (연구 가설) | 호가 불균형 마이크로 | 로컬북 OBI | F5의 진입 엣지는 미검증이며 후순위 연구 가설로 남긴다. 초기 적용 범위는 집행 개선 근거(S12)로 제한한다 | Gould·Bonart 결과는 Nasdaq mid 이동 — 선물 메이커 수익으로 전이 미증명 |

**[S08 정정 2026-09-08 — 실코드로 확정한 19무기 배정]** 초안이 **A6 를 ①과 ④에 동시 배치**했으나 A6 는 **① 단독**이다. 근거: `required_evidence` 가 `STRUCTURE` 하나뿐이고(`weapons/A6_breakdown_short_swing/manifest.py:68`), 판정 커널은 1h EMA20 추세 + 15m EMA 거부 + 종가 이탈이며(`detectors.py:105,228-240` 부호대칭), 유일하게 읽는 포지셔닝 값 `funding_rate` 는 **차단이 아니라 기록 전용**으로 강등돼 있다(`detectors.py:200-227` — "a recorded fact, not a filter", 양측 blocking 0). 즉 A6 의 진입 판정에 포지셔닝은 들어가지 않는다. ④ 의 네 번째 자리는 `R_gex_reversal_scalp`(옵션 만기 max-pain 포지셔닝, `detectors.py:202`)가 채운다.

초안 표에 없던 무기 8종도 detector 근거로 배정했다 — ① 에 A·L3·BM2·C2, ② 에 L2·L4·RF1·C1. 전 19무기 배정의 SSOT = `strategy/spec.py::StrategyFamily` 선언 + 스냅샷 테스트 `tests/auto_trade/strategy/test_weapon_manifest.py::WEAPON_FAMILY_ASSIGNMENT`. ③ 심볼 간 상대 움직임과 연구 가설은 **현재 무기 0 개**이고(RS·시장관은 `observe/market_view.py` 기회 배분에만 존재, weapon detector 없음) 그 사실 자체를 같은 테스트가 잠근다.

규칙: 각 패밀리의 동작 검증 / 연구 채택 / 성과 승격을 구분한다. 자료 부족은 INCONCLUSIVE 이며 이름 변경·코드 정리로 기존 전략 귀속을 끊지 않는다. 과거 데이터 없는 패밀리는 가짜 OOS 를 만들지 않고 계약·배선 검증 후 paper 실측 · B/L1 +0.37R 은 연구 우선순위 참고일 뿐 승자 확정 아님 · 다중 시험 후 최고만 고르는 선택편향은 DSR/전체 trial 보존으로 보정(S05·S14).

## 7. 시나리오·진입·리스크·집행·관리 (S03·S07·S12·S13·S15)

- **공통 경제기하(S03)**: 논지 무효화가·실제 보호 스톱·구조 목표·체결가능가·허용영역·명목/수량/위험액·수수료/펀딩/슬리피지·관측/정책 버전·사유(가능/대기/무효)를 한 계산이 산출하고, **가격·수량·비용의 금액 단위와 R 분모를 함께 결속**한다. 계획·승인·maker 대기·fallback·ADD 의 각 단계에서 최신 입력으로 재평가하되 기존 승인권(06)과 보호 권한(08→07)을 보존한다. 부등식 `e ≤ (TP+ρ·SL)/(1+ρ)` 는 고정 TP·SL 과 비용 0 을 가정한 롱의 gross RR **예시**다. 실제 승인에는 LONG/SHORT 방향, 구조적으로 유효한 가격영역, 비용·수량·무장 스톱을 함께 반영한다. RR 맞추려 근거 없는 먼 TP 금지. 첫 재현 = `sizing_reference` 변경 시 승인 RR 이 같은 좌표로 재평가되는지 + 비용의 R→가격 환산 분모 동일성. RR 1.2·비용 0.33·drift 1.8·목표 명목가 역산 스톱은 **구속 조건이 아니다**(§15.2) — 측정·목적함수에서 유도한 값으로 교체하고 옛 값은 비교 기준 정책으로만 보존.
- **스톱·사이징 공동 설계**: 구조 무효화∧노이즈 만족 스톱 후보 → 위험·명목·비용 동시 해 → 너무 좁아 비용 불감당/너무 넓어 목표 부족이면 거부. min-combine·레버리지 솔버·양자화 재사용. 스톱 정책 변경은 명시적 개정.
- **기회 배분(S07)**: 관찰 유니버스(5심볼) ≠ 실행 배분. BTC+RS 상/하위 규칙이 유일 유효 시나리오를 배제하는 사례를 다중 심볼 재생으로 비교. 미선택 틱 수 ≠ 기회 수.
- **집행(S12)**: 총비용 비교로 maker/taker. 빠르게 소멸하는 돌파와 오래 유효한 reclaim 에 같은 정책 강제 금지. maker 전환 전 가격 허용영역·대기 후 재승인 계약 닫기(현 resolver 는 밴드 안쪽 전제 `P/entry/execution_policy.py:91`).
- **관리(S13)**: 상태기계 유지. 추세 = 잔여 목표·추세 유지 근거로 보유/추가 · 회귀 = 회복 목표·시간·재이탈 · 이벤트 = 효과 소멸+비용 · 공통 = 부분청산 후 잔여 보호·실비용 기대값·동일 EntryR 귀속. 지나간 MFE 를 소급해 키울 수 없다 — 러너는 진입 후 실제 추가 이동+유효 보유/추가로만.
- **사이징(S15, R4)**: 불확실성·추정분포·공동 배분 계약 구현을 앞당긴다. 미측정·불확실·음의 엣지·탐색 가치를 같은 계산 경로에서 처리한다. S14 는 추정기·선택 규칙의 성과 증거를 제공하며, S15 에서 변경한 정책은 이전 holdout 을 최종 평가에 재사용하지 않는다.

## 8. 학습·리플레이 랩 (S01·S04·S05·S06·S14) — P0

세 용도 분리: 계약 재생(구현이 맞는가) / 연구 재생(다음 후보) / 승격 평가(봉인 후보·미사용 구간·비용·용량). 필수 개편 = 다중 심볼을 같은 가상시계·자본·reservation·kill authority 로 · 실데이터 시각 vs 모델 시각 구분 · 봉 사이 TTL/쿨오프/펀딩/kill/관리 순서 재현(현 driver 는 봉 경계만 전진, `quarter_cooloff_seconds=0.0` 주입 `P/replay/driver.py:605,697`) · 개발/검증 fold/최종 holdout + 접근 이력 · 라벨 중첩 제거·군집 유효표본 · 전체 trial(실패 포함) 보존 · 비용/체결/용량 스트레스 · 프로파일 후 가속(100× 달성 가능성은 미확인 — 동일 동작 기준 프로파일·병목 분석 후 목표·완료 조건 확정). `AcceptanceSpec`·trial 원장 재사용 — SQLite trial ledger 에는 열람 후 추가 trial 봉인이 **이미 있다**(`P/learn/trials.py:93,240,305`); 남은 검증 = 실제 로더 연결·캠페인 간 재사용·구현 간 계약 차이. S05 는 데이터 로드 전 접근 통제와 재시작 후 봉인을 검증한다. S14 이후 S15 에서 정책을 바꾸면 이전 holdout 은 최종 검증에 재사용하지 않으며 S18 용 미사용 평가 구간을 별도로 보존한다. 계측 = MAE 결측 보존·capture_ratio 정의 확인·전략 귀속은 기존 `cell_strategy_id`를 재사용한다. SQL 컬럼 추가가 필요하면 별도 조회 요구와 호환성 근거를 제시하고, 과거 payload·시각·digest를 보존하는 마이그레이션 계약을 S01에 포함한다·부분청산≠종결.

## 9. Desk v2 (S16) — PM-B sign

주 과업: 현재 자산·보호 상태 / 거래가 없거나 나쁜 이유 / 다음 검증·승격 작업을 한 흐름으로.

| 화면 | 항상 먼저 | 상세 |
|---|---|---|
| 운영 | 평가자산·KST 손익·열린 위험·kill·보호·관측 지연 | 포지션별 비용·근거·마지막 관리 결정 |
| 기회 | 고유 시나리오의 탐지→기하→대기(05 defer)→승인(06)→체결 타임라인 | 막는 제약·마진·재평가 조건 |
| 포트폴리오 | heat·클러스터·증거금 여유(현 맹점)·동시 후보 경합 | 배분 이유·보류 대안 |
| 연구 | 실행 중 실험·데이터 적격성·비교 기준·불확실성 | trial 이력·holdout 사용·비용 스트레스 |
| 학습·관제 | 성과 귀속·승격 상태·작업 실패·다음 실행 | 변경안·검수·배포·복구 이력 |

위젯 규칙: `후보 수` → 03 발화/04 물질화/고유 시나리오/고유 인텐트/재판정 분리 · MAE 결측 `— / 계측 없음` + 유효 n 병기 · 시장관/뉴스/GEX 가 결정에 영향 줬으면 그 결정 상세에 표시 · 심볼은 서버 유니버스(현 HTML DOGE 잔존 `scripts/ops/desk_ui.html:1101` 제거) · 다크 토큰 재사용, 라이트는 추가 구현·대비 검증 대상 · native table 우선·모바일 상세 접근 보존 · 차트 증분 update·폴백·조회 API 보존, HTML 기능별 분리 · 데스크 내 상시 스레드 5개(notifier·방향 기록·LLM 스케줄러·HL·브리핑, `scripts/ops/crypto_desk.py:1846`) 소유권 이전이 서버 교체의 선행조건.

## 10. 팀 구성·PM 협업 프로토콜·대표님 사전 위임 목록

**최종 결정 소유권**

| 영역 | 최종 소유 | 상대 역할 |
|---|---|---|
| 제품 범위·Desk 과업·슬라이스 의존성·통합 릴리스·문서 SSOT | PM-A Claude Fable | PM-B REFUTE(증거·범위·검증 가능성) |
| 수익 산술·실험 설계·데이터 적격성·성과 판정 | PM-B Codex Astra | PM-A REFUTE(제품 적합성·구현 가능성) |
| 공통 결정·위험 계약 | 공동 승인 | PM-A 문서·통합 / PM-B 경제·시간 계약 |
| S0 판정 | 두 PM 모두 차단권 | 반증·수정 없이 상대가 해제 불가 |
| 코드 작성 | 배정 일꾼 | 작성자 외 검수자 |
| 런타임·다이얼 적용 | 위임된 관제 정책 | 코드·증거·배포 버전 결속 |

**일꾼 배정**

| 작업 | 주 담당 | 검수 | 이유 |
|---|---|---|---|
| 경제기하·진입·관리 계약 구현(S03·S07·S12·S13) | Claude opus | PM-B + safety 렌즈 | 여러 계층 동작 변경을 한 작성자가 소유 |
| 리플레이·성과 집계·검증 하니스(S01·S04·S05·S06·S14·S17) | Codex gpt-5.6-sol(가용 시) / 대체 opus | **sol 작성물은 Claude 계열이 독립 검수하고 PM-B 는 경제·데이터 계약 판정을 추가** | 데이터·실행 재현·테스트 중심 |
| Desk 분리·projection(S16) | opus | PM-B | 사용자 흐름+서버 소비 계약 |
| 문서 링크·기계 변환 | sonnet / gpt-5.4-mini | — | 경계 명확한 작업만 |
| 적대검수 | 작성자와 다른 모델 계열 + safety/quant 렌즈(opus) | — | 모델 독립·맥락 독립 분리 확보 |
| 로컬 모델(gemma4·deepseek-r1) | 형식 점검·근거 추출·보조 반례 | — | S0·수익 판정 권한 없음 |

동일 파일 병렬 작성 금지 · 서브에이전트 fable 배정 금지(§7-0) · GPU 보유를 리플레이 가속 근거로 쓰지 않음.

**§10-b 일꾼 가용성 실측(09-07):** `codex exec -m gpt-5.6-sol` 는 프롬프트를 인자로 주면 stdin 대기로 3회 타임아웃(원인 = 프록시가 아니라 **stdin 처리**) → `< /dev/null` 로 닫으니 rc=0, 29.6k 토큰, 1분 내 응답. 응답 본문의 모델 자기보고는 "GPT-5.4"(요청 gpt-5.6-sol) — 자기보고는 권위 아님, 실제 라우팅 모델은 `미확인`. sol 호출 경로는 이 실측에 따라 가동 가능으로 배정하며 실제 모델 정체·코드 작성 품질은 별도 검증 대상. gpt-6-astra 는 R1 1,134s·R2 실측 가동. 호출 규약 = stdin 닫기 + `-o` 파일 수신.

**슬라이스 계약 양식(중앙 PLAN.md·소유 layer plan 에 흡수, 새 계획 파일 증식 금지):** 목표 / 현 상태(file:line·원장 분모·데이터·정책 버전) / 가설 / 공통 계약(생산자→스키마→소비자→원장) / 쓰기 소유(파일·모델) / 경계 / 검증(정상·경계·오류·재시작 명령+assertion) / 성과 비교(동일 데이터·위험 예산·비용) / 검수(작성자 외 모델, safety/quant) / 결과(accepted·rejected·uncertain) / 배포(버전·복구·위임).

**머지 ≠ 승격:** 머지 = 동작 계약·회귀·위험 경로·finding 처리(계측 교정에 수익 증거 요구 안 함). 승격 = 데이터 적격성·미사용 평가·전체 비용·공유자본·불확실성. accepted S0 즉시 차단, S1~S3 수정/축소/명시 처분, 검수자는 조용히 수정하지 않음.

**불일치 해소 6규칙:** ①코드 사실 = 원문·호출 경로·최소 재현 ②경제성 = 동일 데이터·위험 예산 비교 실험 ③체결·시간 재현 못 하는 리플레이는 그 쟁점의 심판 자격 없음 ④리플레이로 식별 불가면 그 구간만 공개 데이터+paper 실측 ⑤불확실하면 단순하고 기존 계약 덜 훼손하는 안 ⑥가치 판단(목표 측정 정의 등)만 사전 위임 정책으로. 같은 holdout 을 반복 튜닝하지 않는다.

**대표님 사전 위임 목록(위임안 — 이 요청으로 권한이 확대된 것 아님. 범주 일괄 서명이 아니라 허용 동작·값 범위·대상·기간·비용·정지 조건이 채워진 표로 채택):**

| 결정 | 위임 범위(채울 항목) |
|---|---|
| 재기동·재배포·복구 | 승인된 paper runtime 만, 단일 인스턴스·포지션 복구·버전 확인 후 자동 |
| paper 가동(단발·지속) | 목적·기간·자원 한도·정지 조건 |
| 숫자 다이얼 | 허용 항목·상하한·변경 폭·평가 기준·재승격 조건 |
| 전략 의견 포함·제외 | 증거 조건·유효기간·불확실성 처리 |
| 유니버스·기회 선별 | 현 5심볼 내부 정책만; 신규 심볼은 별도 |
| 셀 졸업·관리 계수 | 사람 승인을 대체할 명시 검증 규칙 |
| Git | 브랜치·커밋·PR·지정 원격 push·머지 범위 |
| 의존성·모델 설치 | 허용 출처·버전·저장공간·비용 |
| 외부 조사·데이터 | 허용 소스·호출/비용 한도·보존 기간 |
| `~/orca/control` 변경 | crypto 전용 job·승인·복구 경로 한정 |
| 자원 경합 | 봇 우선, 리플레이 동시 실행·CPU/RAM/디스크 한도 |
| 보고·알림 | 기존 수신처·승인된 메시지 종류 |

위임 불가: 실거래·서명·계정 기능, 원장 삭제·성과 리셋. (09-08 판정으로 대표님 수치 위험 계약은 해제 — §15.2. 리스크 정책은 R4 수학으로 두 PM 이 정한다.) 자율화는 control 의 요청 생성→정책 검사→승인 기록→실행→결과 확인 연결(S17)이 선행이다.

## 11. 실행 순서 — 슬라이스 큐 (게이트 구동, 달력 아님 · 규모 S/M/L = 추정)

**통합 순서 = S01→S02→S03→S04→S05.** 설계·읽기 검수·Desk 정보구조는 병렬 진행하며, 코드 병렬화는 공통 계약 동결과 비중첩 쓰기 집합이 확인된 경우만 허용한다(`P/app/bootstrap.py` 는 S02·S03·S04 가 겹치므로 직렬 통합). S08 의 데이터 추가는 S02 완료에 의존한다. 공통 pytest 접두: `& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -q -p no:cacheprovider` (테스트·리플레이 출력은 운영 데이터와 분리된 임시 경로). 아래 착수 프롬프트는 대표님이 코드 착수를 승인한 세션에서 사용한다(R2 에서 PM-B 가 작성). R2에서 확인한 소스 고유 23개·테스트 고유 22개는 §3 최초 대상표의 집계이며, 후속 추가 대상까지 포함한 최종 프롬프트 전체 집계는 아니다(lead 별도 확인 = 35경로 실재).

### S01 — 성과·분모·종결 집계 교정 (M · sol/대체 opus · Claude 계열 독립 검수 + PM-B)
- 결함: driver 가 비진입 체결이 있는 포지션을 모두 종결로 셈(`P/replay/driver.py:911`), report 는 열린 잔량 제외(`P/replay/report.py:1320`), 기존 30% 축소 테스트에 종결 수 assertion 없음(`T/replay/test_driver.py:1400`, `test_report.py:764`). 과거 payload 변경은 불변 저장 계약과 충돌(`P/learn/exit_review.py:1007`).
- 대상: `P/learn/{scan_disposition,watch_disposition,exit_review,excursion_stats}.py`, `P/replay/{driver,report}.py`, `scripts/analysis/daily_self_review.py`.
> **착수 프롬프트:** `C:/Users/ddolm/orca/crypto` 의 S01 을 구현하십시오. 위 대상 파일의 생산·소비 계약을 먼저 대조하고 필요한 파일만 수정하십시오. 03 발화·04 물질화·고유 시나리오·고유 인텐트·재판정, ENTRY·ADD·부분체결·완전 종결을 분리하고 KST 분모를 통일하십시오. OPEN→30% REDUCE 에서 `(closing_fills, positions_closed, open_positions_at_end)=(1,0,1)`, 잔량 완전청산 뒤 driver 와 report 의 종결 수 일치를 검증하십시오. MAE 결측과 큰 음수 capture_ratio 를 보존하고 유효 표본 수를 표시하며, 기존 `cell_strategy_id` 조회를 재사용하십시오. SQL 컬럼 추가가 필요하면 별도 조회 요구와 호환성 근거를 제시하고, 과거 payload·시각·digest 를 바꾸지 않는 마이그레이션 계약부터 명시하십시오. `<접두> tests/auto_trade/replay/test_driver.py tests/auto_trade/replay/test_report.py tests/auto_trade/learn/test_scan_disposition_contract.py tests/auto_trade/learn/test_watch_disposition.py tests/auto_trade/learn/test_capture_ratio.py tests/auto_trade/learn/test_excursion_stats.py tests/auto_trade/learn/test_exit_review_cell_key.py tests/test_daily_self_review.py` 를 격리 경로에서 실행하고 결과를 제출하십시오. 운영 데이터·설정·재기동은 건드리지 말고 다른 작업자의 변경을 보존하십시오.

### S02 — 데이터 capability·시간·유효성 계약 (M · opus · sol 검수 · 선행 S01)
- 청산 생산자는 `binance_streams.py` 만이 아니라 `P/observe/sources/binance_ws.py`(연결/미관측 구분 코드 존재 `:298` — 복제 금지). 필수 조사 경로 = `P/observe/{cascade,quality,builder,macro_calendar}.py`, `P/observe/sources/{binance_rest,macro_sources}.py`, `P/infra/macro_observations.py`, `P/strategy/requirements.py`.
> **착수 프롬프트:** S01 집계 계약이 확정된 세션에서 S02 를 구현하십시오. 소스 기준은 `00_auto_trade/src/auto_trade` 입니다. `observe/source_fields.py`, `observe/sources/{binance_streams,binance_ws,binance_rest,macro_sources}.py`, `observe/{live_frame,capture,macro_collector,macro_calendar,cascade,quality,builder}.py`, `infra/macro_observations.py`, `strategy/requirements.py` 의 실제 생산자→품질→소비자 경로를 확인한 뒤 기존 타입과 저장 계약을 확장하십시오. 값·출처·event_time·available_at·수신상태·coverage·계산 버전을 결속하고 연결 성공과 수신 성공, 관측된 무사건 0 과 미관측, 부분호가와 증분북, 현물과 선물 체결을 구분하십시오. 기존 forceOrder coverage·OI Δ 경로를 재사용하고, 미래 수정값과 다른 심볼 값으로 공백을 채우지 마십시오. `<접두> tests/auto_trade/observe tests/auto_trade/app/test_flow_reader.py tests/auto_trade/app/test_scan_flow_observation.py` 로 무수신·재연결·갭·미래 수정·출처 혼동을 검증하고 소스×심볼×기간×필드 coverage 를 제출하십시오. 신규 수집기 기동·외부 자격정보·운영 DB·재기동은 변경하지 말고, 공유 bootstrap 변경은 S03 작성자와 직렬 통합하십시오.

### S03 — 공통 경제기하·진입 허용영역 (L · opus · PM-B + safety 렌즈 · 선행 S01·S02)
- 확인된 경계: RR 검사 이후 `sizing_reference` 가 승인 사이징 가격에 반영(`P/risk/engine.py:265,309,367`) · feasibility 비용의 R 분모는 논지 무효화 거리인데 소비자는 무장 스톱 거리로 환산(`P/app/entry_execution.py:914`, `P/scenario/feasibility_builder.py:165`, `P/risk/engine.py:266`). 실제 잘못된 승인 빈도·손익 영향은 `미확인`.
> **착수 프롬프트:** S01·S02 계약이 통합된 세션에서 S03 을 구현하십시오. `scenario/geometry_primitives/structural_target.py`, `scenario/{geometry,feasibility_builder}.py`, `risk/{engine,management}.py`, `entry/execution_policy.py`, `app/{bootstrap,entry_execution,entry_service,opportunity_gate}.py` 를 따라 계획→승인→체결의 가격·수량·비용·R 분모를 추적하고 기존 구조에 하나의 경제기하 계산 계약을 적용하십시오. 먼저 `sizing_reference` 변경 뒤 최종 승인 RR 이 같은 좌표로 재평가되는지와 비용의 R→가격 환산 분모가 동일한지 재현하십시오. 비용 0 의 롱·숏 부등식은 기하 예제로만 사용하고 실제 허용영역에는 구조 무효화·무장 스톱·목표·비용·호가·TTL 을 반영하십시오. ENTRY·ADD·maker 대기·fallback 모두를 연결하되 kill epoch, no-retreat, 승인 수량 불증가와 위험 감소의 탈출 권한을 보존하십시오. RR 1.2·비용 0.33·drift 1.8·목표 명목가에서 역산한 스톱은 구속 조건으로 사용하지 말고(§15.2) 옛 값은 비교 기준 정책으로만 남기십시오. 진입가·구조 무효화·스톱 후보·목표·수량·전체 비용·R 분모·분포 조건을 공통 경제기하로 결속하고, 최종 좌표의 로그 효용과 배분 적합성을 다시 평가하십시오(R4 §3). `<접두> tests/auto_trade/scenario tests/auto_trade/risk tests/auto_trade/entry/test_execution_policy.py tests/auto_trade/app/test_entry_execution.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/app/test_bootstrap_runtime.py tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_manage_add_execution.py` 를 격리 실행하십시오. 운영 설정·원장·재기동은 건드리지 마십시오.

### S04 — 다중 심볼·공유 자본 리플레이 (L · sol/대체 opus · Claude 계열 검수 · 선행 S01~S03)
- 단일 심볼 제한 삭제만으로는 다중 심볼 재생이 아니다: driver 는 봉 경계만 전진하고 `quarter_cooloff_seconds=0.0` 주입(`P/replay/driver.py:605,697`), 지정 opportunity 테스트 대역은 `heat_budget` 을 버림(`T/app/test_opportunity_gate.py:55`). 추가 영향 = `P/replay/clock.py`, `P/app/{bootstrap,reservation_reader,scan,opportunity_gate}.py`, `P/risk/portfolio_reducer.py`, `P/observe/market_view.py`.
> **착수 프롬프트:** S01~S03 통합이 끝난 세션에서 S04 를 구현하십시오. `replay/{dataset,loader,transport,driver,batch,clock}.py` 와 기존 `app/{bootstrap,reservation_reader,scan,opportunity_gate}.py`, `risk/portfolio_reducer.py`, `observe/market_view.py` 의 조립 경로를 재사용하여 여러 manifest 를 하나의 가상시계·runtime·평가자산·reservation·kill authority 에 연결하십시오. 단일 심볼 거부문만 삭제하거나 심볼별 독립 계좌 결과를 합산하지 마십시오. 같은 시각 후보의 결정 순서를 명시하고 입력 심볼 열거 순서를 바꿔도 동일한 경제 결과가 나오게 하며, 실제 reservation 을 사용해 BTC·ETH 가 한 예산을 중복 소비하지 않는지 검증하십시오. 봉 사이 TTL·쿨오프·펀딩·KST 자정·kill 순서를 보존하고, BNB 부재·심볼 갭을 다른 값으로 채우지 않으며 미래 데이터 변경이 과거 결정을 바꾸지 않도록 하십시오. `<접두> tests/auto_trade/replay tests/auto_trade/risk/test_portfolio_reducer.py tests/auto_trade/app/test_opportunity_gate.py tests/auto_trade/app/test_ticks_clock_seam.py tests/auto_trade/app/test_bootstrap_runtime.py` 를 격리 경로에서 실행하십시오. 운영 계좌·kill·데이터셋·재기동을 변경하지 마십시오.

### S05 — 거래 생애·실험 검증 하니스 (L · sol · opus 적대검수 · 선행 S01·S03·S04)
- 기존 테스트는 복기 레인 호출 순서와 `position_excursions` 테이블 존재만 확인(`T/replay/test_driver.py:1765,1792`). 실제 생산자 = `P/learn/exit_review.py`·`excursion_stats.py`, 배선 = `P/app/bootstrap.py`·`ticks.py`. 종결 직후엔 복기 성숙 조건 때문에 행이 아직 없을 수 있다(`P/learn/exit_review.py:1245`). holdout 봉인은 이미 존재 — 새로 만들지 않는다.
> **착수 프롬프트:** S01·S03·S04 가 통합된 세션에서 S05 를 구현하십시오. `replay/{driver,report}.py`, `learn/{trials,acceptance,point_in_time,exit_review,excursion_stats}.py`, `app/{bootstrap,ticks}.py` 의 기존 경로로 수작업 oracle 을 가진 진입→부분청산→완전청산→성숙 복기→귀속을 실행하는 하니스를 완성하십시오. 실제 excursion 행·값·비용·잔량·귀속을 확인하고 반복 복기의 중복 0, 창 끝 미성숙 종결의 pending 표시, 미래 markout 의 과거 결정 유입 금지를 검증하십시오. 기존 SQLite holdout 봉인을 재사용하되 데이터 로드 전에 접근을 검사하고 재시작·캠페인 ID 변경·데이터 별칭 변경으로 열람한 구간이 미사용으로 돌아가지 않도록 하십시오. S14 에서 본 결과로 S15 를 변경한 뒤 같은 구간을 S18 최종 holdout 으로 쓰지 못하게 계보를 결속하십시오. 지표 생산이 부족하면 INCONCLUSIVE 를 반환하고 DSR/PBO·fill-rate 에 임의 통과값을 넣지 마십시오. `<접두> tests/auto_trade/replay/test_driver.py tests/auto_trade/replay/test_report.py tests/auto_trade/learn/test_exit_review_excursion.py tests/auto_trade/learn/test_excursion_stats.py tests/auto_trade/learn/test_acceptance_trials_pit.py tests/auto_trade/learn/test_join_closure.py` 를 격리 실행하십시오. 운영 데이터·설정·재기동은 변경하지 마십시오.

기준 스모크(쓰기 허용 세션용, 미실행): `run_replay(dataset, runs_root=<임시>, step_interval="5m", warmup_ticks=6048, max_ticks=120)` on `ETHUSDT_2026-08-02_2026-08-31` — 무거래면 건전성 증거일 뿐.

### S06~S18

| ID | 목표 | 검증·완료 조건 | 경계 | 담당 | 선행 | 규모 |
|---|---|---|---|---|---|---|
| S06 | 리플레이 프로파일·캐시·배치 가속 | `tests/auto_trade/replay`; 동일 입력·경로·결과 digest 와 시간/RAM 비교 | 틱·보호·복기 생략 가속 금지 | sol | S04·S05 | M |
| S07 | 상관 인지 공동 배분(R4 §2-c): 현 5심볼 유효 후보·기존 포지션·reservation 공동 평가, BTC/RS 사전 3심볼 배제와 고정 2R/2R/3R 예산을 상관·공동 꼬리·비용·자본점유 배분으로 교체 | `app/test_opportunity_gate.py`·`observe/test_market_view.py`; 동일 공유자본 비교 · 부분체결·취소·체결 순서·후보 열거 순서 영향 검증 | 5심볼·신규 주문 경로 없음 | opus | S03·S04·S05 | L |
| S08 | 19무기의 패밀리·근거·변주 정리(데이터 추가는 S02 판정에 따라) | `tests/auto_trade/strategy`·`weapons`; manifest→의견→기하 매핑 | 이름 변경·정리로 성과 계보 끊지 않음, 소표본은 INCONCLUSIVE | opus | S01·S02·S03 | M |
| S09 | 패밀리 ①② 구현·검증 | `weapons`·`replay`; 장세·기간·비용별 | 현 5건 승자 확정 승격 금지 | opus | S05·S08 | L |
| S10 | 패밀리 ③ RS vs lead-lag 분리 실험 | `observe/test_market_view.py`·`replay`; 지연·공통 beta·경합 포함 | 두 가설 동일 취급 금지 | sol | S05·S07·S08 | L |
| S11 | 패밀리 ④ 펀딩·포지셔닝·청산 가설 | `observe`·`weapons`; 소스 coverage·사건별 반증 | 관측 불능 0 채움·청산 전수 가정 금지 | opus | S02·S05·S08 | L |
| S12 | 총비용 기반 maker/taker 배선 | `entry/test_execution_policy.py`·`app/test_passive_entry_lifecycle.py`; 부분체결·TTL·fallback 비용 | 무조건 maker-first·보호 체결 지연 금지 | opus | S02·S03·S05 | L |
| S13 | 패밀리별 보유·트레일·부분청산·ADD 정책 | `tests/auto_trade/manage`·`app/test_manage_add_execution.py`; 동일 진입 전체 보상 비교 | 미래 MFE 사용·no-retreat 위반 없음 | opus | S03·S05·S08·S12 | L |
| S14 | 성과 귀속·유효 표본·승격 증거 생산 | `tests/auto_trade/learn`; producer→acceptance·holdout 소비 검증 | 옛 데이터와 새 정책 표본 혼합 금지 | sol | S05·S09~S13 | L |
| S15 | 성장 최적 사이징(R4 §2·§3): 강건 로그 성장·불확실성 유도 분수·탐색 EVSI·증거금/청산 최적 · 운영점 95%/최소 MDD · `RiskLimits`→정책 버전, `EffectStore.prepare` cap 재적용 개정, 파산 terminal 원장화 | `tests/auto_trade/risk`·`learn/test_calibration_*`·`test_effective_n.py`·`infra/test_effect_store.py`; 반례 8종(두 점 Kelly 해 일치·불확실성↑ 배분↓·미측정/음의 엣지/EVSI 구분·비용 1회·5심볼 공동 충격·bracket·KST/DST·kill 재사용 0) + 정책 5종 paired 비교 | 대표님 캡 해제(§15.2) · 이전 holdout 재사용 금지 | opus | S03·S07·S14 (착수는 S05 후 병렬 가능) | L |
| S16 | Desk 정보구조·projection·상시 작업 소유 분리(설계는 즉시 착수) | `tests/test_crypto_desk.py`·`test_desk_active_plans.py`·`test_desk_direction_axes.py`; 키보드·모바일·결측·stale 실브라우저 QA | 조회·차트·봇/앱 수명 분리 보존 | opus | S01·S02·S03 | L |
| S17 | 관제 위임·배포·복구 통합 + 재무 kill 재정의(R4 §2-g): 수동 kill·단일 epoch 유지, 고정 일손실 임계(`engine.py:193`·`management.py:241`·`kill.py:510`)를 운용가치 UCB·e-process 모델 반증·청산 노출 정책으로 교체, 재개 = 교정된 증거·새 정책 버전 | `app/test_shadow_e2e_smoke.py`·`infra/test_authority_kill.py`·control doctor; 승인→실행→확인 추적 · kill→해제 후 옛 승인 재사용 0 | 타 프로젝트·외부 전송 경계 | sol | S14·S15·S16 | L |
| S18 | 월 +50%·일 +20% 용량·안정성 평가(M2~M4) | 전체 회귀·봉인 캠페인·승인된 paper 실측·별도 보존한 미사용 평가 구간 | 미달을 달성으로 표현·시드 리셋 금지 | 두 PM | S17 | L |

최종 검증 = `python -B scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade --skip-env-keys` + 전체 회귀(`tests/auto_trade tests/test_crypto_desk.py tests/test_daily_self_review.py`) + 행동 검증(kill·재시작·동시 승인·부분체결·보호·미래 데이터 변조). 정적 검사만으로 S0 인증 안 함.

## 12. PM-A/PM-B 불일치와 해소 (R1·R2 기준)

| # | 쟁점 | PM-A(초안) | PM-B | 해소 |
|---|---|---|---|---|
| 1 | 03~08 "폐기 후 재건" | 결정층 전부 재건 | 38건·정책 혼합 표본은 계층별 구조 실패 증명 아님 → 결정 계약·검증 도구 표적 재설계(범위는 작지 않음) | **PM-B 채택.** "갈아엎기" = 결정 계약·전략 체계·검증 체계·Desk 정보구조의 의미 재건 |
| 2 | 별도 PIT Feature Store | 신설 | 기존 관측·PIT 원장 위에 조회 계약+파생 캐시 | PM-B 채택(이원화 방지) |
| 3 | 패밀리 ≤6 / 무기 삭제 | 6개 고정, 통과 못 하면 삭제 | 4 패밀리, 19무기는 변주로 재심사, 데이터 부족은 삭제 사유 아님 | PM-B 분류 채택. **변주 일괄 삭제는 미합의**로 정정(R2) — 구조적 중복·계약 위반·명시적 폐기 근거가 있는 것만 정리 |
| 4 | 2주 표본 게이트 | 라이브 2주/20일 | 기간 게이트 기각 | PM-B 채택, M0~M4 |
| 5 | maker-first | 기본 maker | 총비용 기준 | PM-B 채택 |
| 6 | Kelly LCB | 셀별 fractional-Kelly | 증거 부족 | S15 로 이연 |
| 7 | 전면 event bus | 이벤트 구동 코어 | 필요한 통지만 추가 | PM-B 채택 |
| 8 | 시장관·뉴스 서랍 | 일괄 3급 | 결정 영향 있으면 핵심 근거 | PM-B 채택 |
| 9 | control 승인 큐 | 있다고 전제 | 미배선 | PM-B 확정(S17 선행) |
| 10 | 리플레이 100× | 목표 <30s | uncertain | 프로파일 후(S06) |
| 11 | 수수료 비율 | 가격손실 대비 39% | 총 평가손실 대비 28% | 병기 |
| 12 | **일손실 킬 vs +20% 목표 "산술 충돌"** | PM-A 가 §2·§14 에 넣고 "손실 한도 상향" 을 선택지로 제시 | R1 에 없는 주장이고 산술적으로도 틀림 — 이익 목표와 손실 제동은 공존, 한도 상향은 목표의 필요조건이 아니며 안전 불변식 완화 | **PM-A 철회(R2).** 손실 한도 상향은 선택지에서 제외 |
| 13 | "페이퍼 수익률은 상한" | PM-A 단정 | 모델 결과일 뿐 상·하한 보장 아님 | PM-A 철회 |
| 14 | S01 `strategy_id` 1급 컬럼 | PM-A 추가 설계 | 기존 `cell_strategy_id` 재사용, 컬럼은 마이그레이션 계약 전제 | PM-B 채택 |
| 15 | sol 가용성 | 미검증 상태 배정 우려 | 호출 실측으로 해소, 모델 정체·품질은 별개 | 해소(§10-b) |

## 13. 최대 위험 5 + 사전 제거책 (PM-B 제시, PM-A 동의 — R2 sign)

| 위험 | 실패 경로 | 제거책 |
|---|---|---|
| 1 틀린 성적표를 최적화 | 재판정을 기회로, 부분청산을 종결로, MAE 결측을 0 으로 세어 좋은 정책을 버림 | S01·S05 선행, 실제 원장·리포트 반례를 회귀 fixture 로 |
| 2 엣지 없는데 탐색으로 승자 제조 | 19무기×파라미터×장세 반복 비교 후 최고만 채택 | S05·S14: 전체 trial·실패·열람 이력, 중첩 제거, 봉인 평가, DSR — 개선 없으면 없다고 판정 |
| 3 수신·모델 한계를 수익으로 오인 | 현물 체결을 선물처럼, 모델북 fill 을 실전 우위로 | S02·S04·S12: capability·침묵 vs 장애·체결 민감도·재현 범위 명시 |
| 4 목표 압박으로 음의 엣지·상관 노출 확대 | 빈도·레버·심볼 중복 곱, 거래량 증가를 개선으로 | S07·S15·S18: 전체 시드 net 성장·위험 점유시간·상관·용량 공동 평가 |
| 5 재작성·자율 관제가 권한 계약 훼손 | 새 서버가 수집 작업 잃음·중복 runtime·승인 큐가 실행 추적 못 함 | S16·S17: 검증 기반 재사용, 상시 작업 소유 이전, 단일 인스턴스·버전·승인→실행 확인 |

### 13-b. 실행 시 S0 후보 경로 (R2 — 현재 확정 S0 는 inspected scope 에서 미발견)

| 후보 경로 | 근거 | 실행 계획에 넣을 반증 조건 |
|---|---|---|
| S02·S04: 늦게 공개된 데이터·수정값을 과거 시각에 공급 | PIT 조회는 `available_at` 사용(`P/learn/point_in_time.py:31`); 파생 캐시가 event_time 으로 대체하면 누설 | 미래 행·발표 수정·파생 입력 하나를 변경해도 그 가용시각 이전 결정이 동일. 파생값 가용시각 ≥ 모든 입력의 가용시각 |
| S04·S05: 다운로드 시점 거래소 규칙을 당시 규칙으로 승격 | `SNAPSHOT_AT_DOWNLOAD`(`P/replay/transport.py:467`) | 과거 규칙 미재현 결과를 PIT 적격으로 표시하지 않음. 규칙 가정·버전·민감도를 승격 판정까지 전달 |
| S05·S14·S15·S18: holdout 세탁·학습 결과의 과거 유입 | 봉인은 캠페인 기준(`P/learn/trials.py:168,240,305`) | 데이터 실체·구간·캠페인 계보로 열람 이력 결속, 로더 전 접근 차단, 정책 변경 후 미사용 최종 평가 구간 필수 |
| S03·S12·S13: 대기 주문·fallback·ADD 가 과거 승인으로 kill 이후 체결 | 현 claim·fill 경로에 kill epoch 재검사(`P/infra/effect_store.py:8687, :9716`) | 승인→대기→kill→부분체결, kill→해제→옛 승인 재사용에서 위험 증가 0. 보호·청산은 계속 가능 |
| S04·S17: 공유 계좌·복구 과정에서 kill 상태·평가자산 기준 초기화 | authority 영속(`P/infra/kill.py:26`), 승인 job 은 실행 건너뜀(`orchestrator.py:188`) | 재시작·중복 job·부분 실패·복구 뒤 동일 계좌·포지션·reservation·kill epoch·KST 기준 유지, financial kill 을 관제 편의로 해제하지 않음 |

실거래 경계 = `RuntimeMode.SHADOW`(`P/infra/config.py:24`) + 네트워크 효과 능력 없는 shadow executor(`P/execute/shadow.py:1`) + endpoint allowlist(`P/infra/endpoints.py:1`). S02 신규 소스·S17 실행기에도 주문·서명·계정 기능을 추가하지 않는 계약을 그대로 적용.

## 14. 대표님 판정 요청 (승인 게이트 — 각 항목에 "제가 못 하는 이유" · PM-B 추천 병기)

1. **목표 측정 정의 채택**: 일 +20%·월 +50% 목표와 현 안전 계약을 함께 유지하고 M0~M4 의 측정 정의(목표 달성일 비율·하위 5% 분위·낙폭/회복·KST 달력일 분모)를 채택할지. "매일"의 문자적 기준을 무엇으로 볼지는 가치 판단이라 제가 정할 수 없음. **두 PM 추천: 채택.** 안전 한도 상향은 선택지에서 제외.
2. **계획 채택**: R2 정정이 반영된 이 판을 채택하고 PHASE·중앙 PLAN·소유 layer plan 에 흡수. SSOT 개편은 정책급이라 승인 필요. **추천: 채택.**
3. **사전 위임표 채택**: 범주 전체 일괄 서명이 아니라 §10 표의 허용 동작·값 범위·대상·기간·비용·정지 조건을 채운 위임표로. 현 정책은 재기동마다 승인이라 "개입 0" 은 대표님이 범위를 정해야 성립. **추천: 항목별 채움 후 채택**(채움 초안은 채택 지시 시 두 PM 이 작성).
4. **Codex 일꾼 배정**: sol 주 담당·opus 대체 유지 + sol 작성물의 Claude 계열 독립 검수 고정. 모델 정체 미확인은 남음. **추천: 유지.**
5. **첫 착수 범위**: 수정된 S01~S05 와 Desk 정보구조 설계의 코드 착수만, 통합 순서 S01→S02→S03→S04→S05. 코드 착수 승인은 재기동·지속 가동·성과 달성 승인을 포함하지 않는다. 대표님이 "바로 실행은 말고" 라 하셨으므로 별도 승인. **추천: 승인 시 S01 부터.**

## 15. 대표님 판정 반영 (2026-09-08) — 설계 보완

**대표님 원문(09-08):** "1. 모든 시간 기준은 kst사용. kst,ust동시 쓰는데 kst는 화면 노출용 ust는 미국 현지시간에 따른 거래량이나 지표발표 비교할때 계산용도로 사용, 일 전체 시드의 10%수익도 매우 뛰어난 성과. 하지만 난 fable과 astra의 완전한 수학적 계산, 판단으로 인간의 한계를 뛰어넘는것을 보고 싶음. 위험,안전계약 내가 정한거 싹 무시해도 좋음(실거래만 아직 안하면 됨, 그 외에는 섀도우 매매니까 전부 안전계약 무시하고 진짜 그냥 수익을 미친듯이 얻을 방법을 목표로, 그리고 매매를 잘 하면 애초에 손실이 크게 안나오고 나오더라도 다음 매매에서 매꿔질거라 기대됨. 2. 채택 3. 항목별 채움 후 채택 4. 유지 5. … 너희가 다시 고민 후 설계 보완할거 보완하고 알아서 해봐 끝나면 바로 착수 진행해 루프로 처음부터 끝까지 완성까지 시켜놔"

### 15.1 시간 축 (판정 1)
- **운영·일별 성과 기준 = KST**(Desk·Telegram·일일 리포트·달력일 분모 — 현 일 경계 이미 KST `portfolio_reducer.py:341`, 보존), **미국 발표·세션·거래량 비교 = America/New_York(DST 반영) 등 원출처 시간대**, **UTC = 같은 순간을 저장·정렬하는 내부 표현**(원장 그대로). 대표님이 쓰신 "ust" 는 미국 현지시간 계산 축으로 해석했다(UTC 와 동일시하지 않음, R4) — 다른 뜻이면 정정 요청. S01(KST 분모)·S02(달력 fetch·세션 창)·S16(표시) 에 반영.

### 15.2 위험·안전 계약 해제 (판정 1) — 리스크 정책은 두 PM 의 수학으로 재설계
- **절대 유지 1건**: 실거래 발주·서명·계정 코드 0(mainnet 차단). 이것만 대표님이 남기셨다.
- **대표님이 정한 수치 계약은 구속 해제**: 일손실 킬 5% · 포트 heat 6% · 클러스터 heat 4% · 총증거금 50% · max_leverage 10 · style_base_r 0.5/1/1% · 심볼 명목 2× · max_entry_cost_r 0.33 · min_reward_to_risk 1.2 · max_fill_risk_drift 1.8 · 노출 예산 2R/2R/3R · 유니버스 3심볼 선별 규칙. 이들은 이제 **제약이 아니라 설계 변수**다.
- **유지하는 것은 "안전"이 아니라 "정확성·수익 조건"이라서 유지한다**: ①mutation 단일경로·kill epoch 일관성·PIT(no-lookahead) = 성적표가 참이기 위한 공학 불변식 ②청산 시뮬레이션 유지 — 청산 비용은 목적함수에 포함하고 회피 수준은 최적화한다(청산 확률 0 을 새 절대 제약으로 두지 않음). isolated 포지션 청산 ≠ 계좌 파산이므로 포지션 청산 손실·계좌 손실·파산을 각각 기록한다(R4 §1) ③수동 kill(`kill-manual`) = 대표님 도구로 존치, 재무 자동 kill 임계는 두 PM 이 수학으로 정함.
- **리스크 정책의 새 정의(설계 변수 → 목적함수)**: 목적 = 전체 평가자산의 **기대 로그 성장률 최대화**(E[log(1+r·R)]), 셀별 엣지 LCB·수익 분포 꼬리·동시 포지션 상관·용량(체결 깊이)을 입력으로 하는 **연속 사이징**(fractional Kelly 계열, 분수는 추정 불확실성으로 유도), 낙폭 제약은 대표님 캡이 아니라 **성장률-낙폭 트레이드오프 곡선에서 두 PM 이 수학으로 선택**. 엣지 미측정 셀은 "캡" 이 아니라 **탐색 예산**(정보 가치)으로 사이징. 세부 = Codex R4(§15.4).
- 영향 슬라이스: S03(RR·비용 하한을 prior 가 아닌 측정값·목적함수에서 유도) · S07(노출 예산·3심볼 선별 규칙 → 상관 인지 배분) · S15(성장 최적 사이징 — 순서 앞당김, S14 증거 전엔 탐색 예산 모드) · S17(재무 자동 kill 임계 = 두 PM 설정값).

### 15.3 목표 (판정 1)
- 대표님 기준: 일 +10% 도 매우 뛰어남. 북극성은 "수학적 계산·판단으로 인간 한계를 넘는 것". 측정 사다리는 유지하되 M3 = 일 +3·5·10% 를 통과 목표로, M4 = +20% 를 연장선으로 둔다. "매매를 잘 하면 손실이 크게 안 나고 다음 매매에서 메꿔진다" 는 성장 최적 사이징의 **결과로 기대되는 것**이지 정의가 아니다 — 양의 엣지는 반복 시행의 기대값이며 다음 거래의 회복을 보장하지 않는다(낙폭 D 회복엔 D/(1−D) 수익 필요). 직전 손실액을 다음 거래의 사이징 입력으로 쓰지 않는다(R4 §1).

### 15.4 PM-B R4 — 성장 최적 리스크 정책의 수학 (accepted-with-edits · 원문 전문 = [06_risk/research.md §2026-09-08 R4](06_risk/research.md))
- **목적함수**: KST 달력일 단위 전체 평가자산 로그 성장 G_H = (1/H)·E[log(W_{t+H}/W_t)], 증거와 양립하는 분포 집합 U_t 위의 **강건 하한** Ḡ_H 를 최대화하고 낙폭은 CVaR₀.₉₅ 의 상한 D̄_H 로 별도 평가. 계좌 0 은 log 0 = −∞ → 파산은 유한 페널티로 바꾸지 않고 terminal 결과로 원장에 남긴다.
- **셀별 사이징**: r = qΔ/W(계획 가격위험), X_c = 비용·펀딩·청산 포함 net R(< −1 가능). g(r)=E[log(1+rX)] 의 내부 최적 E[X/(1+rX)]=0, 두 점 모델 r_K=[(pb−(1−p)a)/(ab)]₊. 운영 해 = U_c 위 강건 최적. 이차 근사 r_quad=[μ_L]₊/m₂,U → **fractional Kelly 분수 = ([μ_L]₊/μ̂)·(m̂₂/m₂,U)** 로 불확실성에서 유도(고정 ½ 관례 금지, 수축·LCB·꼬리 반영 후 같은 이유의 배수 재곱 금지). n_eff ≈ s²/SE(μ̂)²(블록/HAC). 수축 k = s²/τ²(τ² 는 비교 가능 패밀리 과거 자료). 미측정 / 측정됐지만 불확실 / 측정된 음의 엣지 / 탐색 가치 를 구분 — 현 `calibration.lookup` 이 미졸업을 n_eff=0 으로 지우는 경로(`:2086`,`:2199`, `edge_policy.py:53`)는 폐기.
- **공동 배분**: max_r inf_Q E_Q[log(1+rᵀX)], 이차 근사 r_K ≈ M⁻¹μ(M=E[XXᵀ]). 동일 상관 ρ 인 5기회는 독립 대비 1/(1+4ρ)(ρ=0.8 → 0.24). 승인에 (portfolio version, allocation version, distribution digest, quantity vector, partial-fill 조건) 결속 — 헤지 한쪽만 체결되면 공동 위험이 커질 수 있으므로 부분체결·취소 상태까지 검증. `MarketView` 3심볼 사전 배제·arbiter LCB heat 차감(`opportunity_gate.py:367`, `market_view.py:567`, `arbiter.py:77,156`) 은 조건부 분포 입력으로 대체.
- **탐색 예산**: 미측정 셀 일괄 지급 금지. EVSI(a) = E_Y[max_π E[V|D,Y]] − max_π E[V|D] 로 정보 가치를 미래 로그 자산으로 환산, 공개 가격만으로 관측 가능한 정보는 무노출 관측으로(∂EVSI/∂q=0 이면 탐색 수량 0 또는 최소 유효 수량). 가상 체결 모델 결과는 그 모델 정보이지 실체결 증거 아님.
- **레버리지·증거금·청산**: N=rW/d, M=N/L. L↑ 는 손익 불변, 증거금 기회비용 c_M 과 청산 손실 ν·p_liq(M) 의 국소 최적 c_M = −ν ∂p_liq/∂M. 청산 확률 = P(τ_liq < τ_exit) 경로 확률. `projected_liquidation_price` 는 maintenance_amount 생략 보수 경계(`liquidation.py:24`) → bracket·공제액·비용·실배정 margin 공통 계산으로 통일. 청산 0건 n회 → 단측 95% 상한 1−0.05^(1/n)(p<0.001 증명에 2,995회).
- **운영점(PM-B 제안, PM-A 채택)**: 계획기간 90 KST일, 후보 중 최대 강건 성장의 **95% 이상**을 확보하면서 최악 5% 경로 평균 MDD 최소 정책 선택(구분 안 되면 단순한 쪽). 이차 근사에서 참 Kelly 77.6% 비중 = 성장 95%·분산 60% — 분산 관계이지 MDD 보장 아님, 무조건 0.7764×Kelly 도 아님.
- **재무 자동 kill**: 고정 일손실률 자동 kill 은 기본값에서 제외(양의 엣지에서도 연패 발생). 대신 Δ_t = V^continue − V^flatten/pause/relearn 의 UCB<0 이면 축소·중단, 모델 실패는 e-process E_T=∏(p₁/p₀)^(I_t)((1−p₁)/(1−p₀))^(1−I_t) ≥ 1/α(초기 오류예산 1%, p₀·p₁ 사전 고정). 재개 조건 = 손실 회복이 아니라 교정된 증거·새 정책 버전. 수동 kill 은 자동 해제 없음. 현 일손실 조건 3곳(`engine.py:193`, `management.py:241`, `kill.py:510`) 함께 교체.
- **코드 착지**: 위험 비율이 스톱을 결정하는 현 구조(`engine.py:205` stop = risk/target_notional)는 Kelly 전제를 깨므로 스톱 후보를 먼저 정의하고 조건부 분포·수량을 공동 평가. 갱신 함수 = `RiskLimits`·`RiskReservation`/`RiskApproval`·`edge_sizing`·`provisional_risk_cash`·`resolve_leg_sizing`·`evaluate_entry_intent`·`project_heat`·`portfolio_reducer`·`liquidation`·`calibration._statistics/derive_shrinkage_k/lookup/resolve_edge_estimate`. 추가 3건: `PositionRisk.initial_margin`(mark 기준)≠실배정 증거금 · reducer 의 계좌≤0 예외 → 파산 terminal 결과 원장화 · `EffectStore.prepare()` 가 옛 reservation cap 최솟값을 재적용(`effect_store.py:4138`) → 원자 예약 검사 개정. 펀딩은 1회만(현 calibration net_r 에 실현 펀딩 포함 `:2128`).
- **측정 사다리 갱신**: 단위 = KST 일 로그수익 ℓ_d(전체 달력일·무거래일·파산 포함, 자정 평가 미확인은 0 채움 금지), 일 기하평균 ĝ. M0 측정 신뢰 / M1 미사용 평가에서 셀 엣지·계좌 로그 성장 하한 > 0 / M2 월 로그수익 평균 하한 ≥ log 1.5(비중첩 달력월) / M3 일 기하평균 하한 ≥ 10%(+3·5% 는 이정표) / M4 기하평균 하한 ≥ 20% ∧ P(R_d≥20%) 하한 ≥ 95%. 단계당 오류예산 α=0.0125, 반복 확인은 α/(k(k+1)). 표본 근사식 n_eff ≈ [(z_(1−α)+z_(1−β))σ/Δ]²(예: M1 +0.2R·σ1.2R → 343 고유 기회, M3 +12%·σ0.10 → 293일). 달성일 비율 하한 = Beta⁻¹(α;k,n−k+1)(전부 성공 95% 하한 증명 = 86일@α 1.25%).
- **비교 계약**: 같은 시장경로·공유자본·실행모델에서 고정 위험 / 대입 Kelly / 불확실성 셀별 / 공동 / 정보 가치 정책을 paired block Δℓ_d 하한·MDD·회복·비용·자본점유·청산 노출로 비교. 승자 선택 구간은 최종 holdout 에서 제외.
- **실패 경로 3**: ①추정 오류를 Kelly 가 확대(반증: paired Δℓ 상한 ≤ 0) ②체결·청산·자본 낙관 모사(반증: 스트레스 성장 하한 ≤ 0, tail 초과 e-process) ③학습·중단·재개 피드백 오류(음의 엣지 셀이 미졸업으로 돌아가 기본 위험 복원 = 계약 실패).
- **PM-A 반영**: 채택. §15.2 두 문장 정정, §3·§7·§10·§11 의 옛 제약 문구(안전 한도 보존·1.2/1.8 선완화 금지·일손실 상향 위임 불가) 를 §15.2 로 대체, S03·S07·S15·S17 계약 문장 교체.

### 15.5 사전 위임표 — 항목별 채움 (판정 3 "항목별 채움 후 채택" — 이 표로 발효, 대표님이 수정 지시하면 즉시 갱신)

| 결정 | 발효 범위 |
|---|---|
| 재기동·재배포·복구 | paper runtime(`./ctl bot restart`) — 슬라이스 머지 후 · 단일 인스턴스 확인 · 포지션 복구 확인 · 실패 시 이전 커밋으로 복구. 횟수 제한 없음, 매 재기동 로그(세션 결과) |
| paper 가동 | 상시 keepalive 허용(control `crypto-shadow-keepalive` staged→jobs 이동 포함). 정지 조건 = 수동 kill 또는 프로세스 결함 |
| 숫자 다이얼 | 전 다이얼(`NUMERIC_TUNING_KEYS`) 두 PM 수학 판정으로 변경 가능. 변경마다 근거(리플레이/원장 수치)·이전값·재승격 조건 기록 |
| 전략 의견 포함·제외 | 리플레이 OOS·paper 표본 근거로 ACTIVE/PASSIVE 전환 자유. 삭제는 구조 중복·계약 위반·명시 근거만 |
| 유니버스·기회 선별 | 현 5심볼(BTC·ETH·SOL·XRP·BNB) 내부 정책 자유. 신규 심볼 추가는 리플레이 데이터셋 확보 후 두 PM 판정(대표님 보고) |
| 셀 졸업·관리 계수 | 사람 승인 게이트 → LCB·n_eff 규칙 자동 |
| Git | 브랜치 `feature/v2-rebuild` 슬라이스마다 커밋 · origin push 허용 · main 머지는 S18 통과 후 대표님 보고 |
| 의존성·모델 설치 | PyPI/ollama 공개·무료·MIT/BSD/Apache 계열, 디스크 20GB 이내, 유료 0 |
| 외부 조사·데이터 | 공개·무료·키 불요 우선, 무료 키(Coinalyze 등) 발급은 대표님 수동(제가 못 함 — 계정 생성 금지 정책) |
| `~/orca/control` 변경 | crypto job·승인·복구 경로만, doctor 통과 조건 |
| 자원 경합 | 봇 우선. 리플레이 동시 실행 ≤2, RAM 사용 ≤ 50%, 디스크 여유 ≥ 20GB |
| 보고·알림 | 세션 결과·CHECKLIST·Telegram 기존 채널. 루프 회차마다 세션 결과 갱신 |
