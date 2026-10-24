# 2026-10-22 전진 검증(P0)과 포트폴리오 감사

## 0. 결론

1. **2026 창의 +788 %는 전진 증거가 아니다.** 손대지 않은 `2025-04-01..2026-05-15`에서 현재 4-슬리브 후보를 재구성하면 `k=0.6`에서 **-60.5 %, 낙폭 86.6 %**다. `k=0.2`에서도 **+20.3 %, 낙폭 40.1 %**로, 같은 `k=0.2`의 OOS(+5,110 %, 26.3 %)와 전혀 다른 성과다.
2. **네 슬리브가 모두 gap에서 평균 R이 음수**다. A_TP3 -0.084R(272건), ASIG -0.055R(153건), H1SIG -0.084R(218건), SHU -0.051R(77건). 어느 한 슬리브의 문제가 아니라 추세 추종 전체가 안 먹힌 14개월이다.
3. **현재 헤드라인은 리스크 적층의 산물**이다. 최대 동시 개방 리스크(heat)가 **81 %**까지 간다. 10 % heat cap을 걸면 같은 `k=0.6`에서 +1,199 %/28.9 %로 줄고, 이는 그냥 `k`를 낮춘 것과 다르지 않다(무제한 `k=0.2` +5,110 %/26.3 %가 더 낫다). heat cap은 알파가 아니라 진단이다.
4. **용량(capacity)이 헤드라인을 무너뜨린다.** `k=0.6`, $1M 시작 기준 OOS 거래의 **47.8 %가 1 % ADV 초과**, 중앙값 0.865 %, 최대 812 %다. 1 % ADV 상한을 걸면 +25,727 %/536 %, 0.1 % 상한이면 +3,328 %/410 %다. `k=0.2`에서는 1 % ADV 기준 중앙 계좌 규모가 약 **$40M**로 올라간다.
5. **다음 우선순위는 새 추세 필터가 아니다.** ① gap 재구성의 정확도 보완(점수 z 누락) ② 리스크 예산·용량 상한 ③ 추세와 비상관인 carry/order-flow 데이터. 2026을 더 보며 규칙을 다듬는 것은 금지한다.

> 이 문서의 gap 결과는 **예비 재구성**이다. A_TP3는 OOS에서 동결한 모델을 썼지만, ASIG/H1SIG/SHU의 walk-forward z 점수 파일이 gap에 없어 `z=0`으로 두었다. 진입·청산 규칙, TIDE, 겹침 배분은 최종 후보와 같다. 정확한 z까지 채운 재구성은 P0로 남긴다.

---

## 1. 이번에 실제로 실행한 것

엔진·데스크·봇·리스크 게이트·킬스위치는 건드리지 않았다. 모두 오프라인 연구 저장소(`data/research_v3/edge_scan`)와 1분봉 lake를 읽기만 했다.

| 단계 | 명령(환경변수) | 산출물 |
|---|---|---|
| gap 4H 신호 | `trend_combo.py`, `EDGE_START=2025-04-01 EDGE_END=2026-05-15 EDGE_TAG=_gap` | `trend_combo_gap.parquet` |
| gap 피처 | `feature_scan.py`, 같은 창/태그 | `feature_scan_gap.parquet` |
| gap A_TP3 | `sleeves.py`, 같은 창/태그, A 모델은 OOS 동결 | `sleeves_gap.parquet` |
| gap 강한신호/숏 | `signal_mgmt.py`, `MGMT_IDS=<6 strong+3 short> MGMT_TP3_ONLY=1` | `signal_mgmt_gap.parquet` |
| gap 1H 패턴 | `pattern_lab.py`, `PL_TFS=1H` | `pattern_lab_1H_gap.parquet` |
| gap TIDE | `tide_panel.build_panels((2025-04-01,2026-05-15), "_gap")` | `mmx_tide_panel_gap.parquet` |
| gap 평가 | `gap_eval.py` | `gap_eval.csv` |
| 포트폴리오 감사 | `portfolio_audit.py heat/conc/cost/cap` | 표준출력(이 문서에 기록) |

검증: `py_compile` 통과, `safety_invariant_check.py --paths <변경 파일>` **PASS**. 실거래·주문·서명 경로 없음.

---

## 2. P0 — 손대지 않은 2025-04..2026-05

### 2.1 현재 후보 재구성 결과

`k`는 `portfolio_eval.RISK_BASE`에 곱한 공통 배율이다. `k=0.6`이 보고서의 헤드라인과 같은 배율이다.

| k | TIDE+겹침 수익 | 낙폭 | 피크 증거금 | TIDE 없음 | 낙폭 |
|---:|---:|---:|---:|---:|---:|
| 0.05 | +9.0 % | 11.4 % | 0.15 | +1.3 % | 7.0 % |
| 0.10 | +15.6 % | 21.7 % | 0.31 | +2.0 % | 13.7 % |
| 0.15 | +19.3 % | 31.0 % | 0.46 | +2.1 % | 20.1 % |
| 0.20 | **+20.3 %** | **40.1 %** | 0.61 | +1.8 % | 26.1 % |
| 0.25 | +18.4 % | 48.5 % | 0.76 | +0.9 % | 31.8 % |
| 0.30 | +14.0 % | 56.1 % | 0.91 | -0.5 % | 37.2 % |
| 0.40 | +2.9 % | 69.0 % | 1.00 | -4.7 % | 47.1 % |
| 0.50 | -24.1 % | 78.9 % | 1.00 | -10.3 % | 55.7 % |
| **0.60** | **-60.5 %** | **86.6 %** | 1.00 | **-17.1 %** | 63.3 % |

- gap에서 수익이 정점인 `k`는 0.2다. 그 위로는 수익이 줄고 낙폭만 커진다.
- TIDE는 낮은 `k`에서는 도움이 되지만(0.2: +20.3 vs +1.8), 높은 `k`에서는 손실을 증폭한다(0.6: -60.5 vs -17.1). **TIDE는 regime-dependent leverage**이지, 안정적인 알파가 아니다.
- `k=0.6`의 피크 증거금이 1.00에 닿고 3 %가 잘린다. 즉 gap에서는 증거금 상한까지 가는 경로가 실제로 발생한다.

### 2.2 슬리브별 평균 R

| 슬리브 | 건수 | 평균 R | 승률 | 중앙 R |
|---|---:|---:|---:|---:|
| A_TP3 | 272 | -0.084 | 24.3 % | -1.042 |
| ASIG (SIG_CLEAR+REST) | 153 | -0.055 | 33.3 % | -1.026 |
| H1SIG | 218 | -0.084 | 26.1 % | -1.093 |
| SHU | 77 | -0.051 | 24.7 % | -1.035 |

전형적인 추세 추종의 나쁜 구간이다. 대부분 -1R로 끝나고, 승률 24~33 %의 작은 승리가 손실을 못 덮는다. **모든 슬리브가 음수**라는 점이 중요하다. 특정 슬리브를 빼는 것으로 해결되지 않는다.

### 2.3 코어 5신호 프록시

`score_wf`의 5신호(DON20/VOLBRK/SUPERTREND/MA/PISTOL) + 3R 청산을 같은 창에서 평가했다. 이건 A_TP3의 점수 모델과 완전히 같지는 않지만, 추세 코어의 방향을 보여준다.

| 구성 | OOS 2023-02..2025-03 | gap 2025-04..2026-05 |
|---|---:|---:|
| 동일 1 % 리스크 | +56.0 %, 낙폭 21 % | **-27.5 %, 낙폭 44 %** |
| A_TP3 동결 모델, k=0.6 | +238.4 %, 낙폭 21.1 % | **+18.9 %, 낙폭 41.5 %** |
| 4슬리브 전체, k=0.6 | +248,610 %, 낙폭 47.0 % | **-60.5 %, 낙폭 86.6 %** |

A_TP3 단독은 gap에서 간신히 플러스지만, 전체 북은 TIDE·겹침·다른 슬리브가 겹치며 크게 마이너스가 된다. **OOS의 폭발적 복리는 gap에서 재현되지 않는다.**

### 2.4 2026 창과의 경계

gap의 마지막 분기(2026-03-27..2026-05-15)는 평균 **-0.493R**로 가장 나빴다. 그 직후 `2026-05-15..2026-10-19`가 +788 %다. 이는 전진 검증이 아니라 **급반등 구간**일 수 있다. 2026 창은 이미 여러 번 선택에 쓰였으므로 독립 확인이 아니다. 이 경계를 근거로 "후보가 살아났다"고 말하면 안 된다.

### 2.5 P0 판정

현재 결과는 **예비 FAIL**이다. 다음의 정확한 재구성에도 같은 기준을 적용한다(이 기준은 exact P0에 대한 사전 등록이며, 위 예비 결과를 본 뒤 규칙을 추가하지 않는다).

- **1차(리스크 예산 k=0.2):** 순로그수익 > 0, 최대낙폭 ≤ 30 %, profit factor ≥ 1.1, 거래 ≥ 80.
- **2차(현재 크기 k=0.6):** 최대낙폭 ≤ 60 %, 증거금 잘림 ≤ 1 %, 한 슬리브에 순손실 집중 없음.
- **통과 조건:** 1·2차를 모두 만족하고, 4슬리브 중 최소 2개가 평균 R > 0.
- **실패 시:** gap에서 필터·파라미터를 고치지 않는다. 후보를 동결하고 carry/비상관 연구로 이동한다.

정확한 P0에 필요한 누락:
- `terdien_a_gap`: A의 새 데이터(김프·선물·매크로) z.
- `sig_score_gap`: ASIG 6신호의 walk-forward z.
- `sleeve_score_gap`: H1SIG/SHU의 z.
- `new_data_scan_gap`: 위 점수들의 입력. 이게 없으면 현재처럼 `z=0` 근사다.

---

## 3. 포트폴리오 감사 — 숫자가 말하는 위험

### 3.1 동시 개방 리스크(heat)

`heat = 열린 포지션들의 초기 R 합 / 자기자본`. 최종 후보 `k=0.6`의 최대 heat는 **81 %**다.

| heat cap | OOS 수익 | OOS 낙폭 | 최대 heat | 잘림 | 2026 수익 | 2026 낙폭 |
|---:|---:|---:|---:|---:|---:|---:|
| 없음 | 248,610 % | 47.0 % | 81.0 % | 3 % | 788 % | 58.5 % |
| 3 % | 93 % | 25.7 % | 3.0 % | 78 % | 27 % | 12.4 % |
| 5 % | 288 % | 20.4 % | 5.0 % | 68 % | 48 % | 20.8 % |
| 8 % | 700 % | 24.8 % | 8.0 % | 56 % | 77 % | 34.2 % |
| 10 % | 1,199 % | 28.9 % | 10.0 % | 49 % | 102 % | 33.0 % |

같은 낙폭대에서 **heat cap 10 %/k=0.6(+1,199 %, 28.9 %)**보다 **무제한 k=0.2(+5,110 %, 26.3 %)**가 낫다. heat cap은 "리를 얼마나 싣고 있었나"를 보여주는 진단이지, 새 알파가 아니다. **해법은 cap을 추가하는 것이 아니라 k(리스크 예산)를 낮추는 것**이다.

### 3.2 집중도

OOS 1,019건, 순로그 7.82, 총양수 로그 18.48.

| 항목 | OOS | 2026 |
|---|---:|---:|
| 상위 1건 / 순로그 | 3.7 % | 17.4 % |
| 상위 5건 / 순로그 | 17.6 % | **72.5 %** |
| 상위 10건 / 순로그 | 33.7 % | **112.1 %** |
| 상위 1건 제거 | 226,085 % | 470 % |
| 상위 5건 제거 | 106,202 % | **126 %** |
| 상위 10건 제거 | 28,091 % | **15 %** |

OOS는 상위 10건을 빼도 28,091 %가 남는다. 반면 2026은 상위 5건을 빼면 788 %→126 %, 10건을 빼면 15 %다. **2026 성과는 소수 거래에 의존**한다. gap에서는 이미 전체가 음수라 이 표만으로 "살아남는다"고 말할 수 없다.

### 3.3 비용 스트레스

현재 비용 위에 편도 추가 bp를 더한 뒤 R로 환산했다.

| 추가 bp/편도 | OOS 수익 | OOS 낙폭 | 2026 수익 | 2026 낙폭 |
|---:|---:|---:|---:|---:|
| 0 | 248,610 % | 47.0 % | 788 % | 58.5 % |
| 5 | 165,361 % | 48.6 % | 667 % | 61.7 % |
| 10 | 109,786 % | 50.1 % | 562 % | 64.7 % |
| 20 | 48,101 % | 58.4 % | 393 % | 70.0 % |

비용은 치명적이지 않다. 20 bp/편도에서도 OOS가 +48,101 %다. **문제는 비용이 아니라 방향성·용량·리스크 적층**이다.

### 3.4 용량(capacity)

$1M 시작, 20일 평균 quote volume 대비 거래 notional.

| 항목 | OOS (k=0.6) | 2026 (k=0.6) |
|---|---:|---:|
| 중앙 참여율 | 0.865 % | 0.076 % |
| p90 | 13.87 % | 0.57 % |
| p99 | 117.22 % | 4.21 % |
| 최대 | 812 % | 5.3 % |
| 1 % ADV 초과 거래 | **47.8 %** | 5.8 % |
| 1 % ADV 기준 계좌(중앙) | **$1.15M** | $13.19M |
| 1 % ADV 기준 계좌(p10) | $72k | $1.75M |
| 1 % ADV 첫 발생 | 2023-06-04 | 2026-06-14 |

`k=0.6`은 $1M에서도 절반 가까운 거래가 1 % ADV를 넘는다. 후반 복리로 커진 포지션이 알트 유동성을 압도한다. **248,610 %는 이 유동성 가정 없이는 실행 불가능**하다.

용량 상한을 걸면:

| 시작자본 | 참여 상한 | OOS 수익 | OOS 낙폭 | 2026 수익 | 2026 낙폭 |
|---:|---:|---:|---:|---:|---:|
| $1M | 0.1 % ADV | 3,328 % | 47.2 % | 410 % | 38.7 % |
| $1M | 1 % ADV | 25,727 % | 48.6 % | 536 % | 54.4 % |
| $10M | 0.1 % ADV | 398 % | 27.6 % | 134 % | 15.1 % |
| $10M | 1 % ADV | 3,328 % | 47.2 % | 410 % | 38.7 % |

`k=0.2`에서는 훨씬 낫다.

| k | 중앙 참여율($1M) | p90 | 1 % ADV 초과 | 1 % ADV 기준 계좌 중앙 |
|---:|---:|---:|---:|---:|
| 0.2 | 0.025 % | 0.17 % | 2.3 % | **$40.2M** |
| 0.3 | 0.087 % | 0.83 % | 8.2 % | $11.5M |
| 0.6 | 0.865 % | 13.87 % | 47.8 % | $1.15M |

**운용 자본이 $10M 이상이면 k=0.6은 비현실적**이다. k=0.2가 최소한의 용량 여유를 준다.

### 3.5 부트스트랩

OOS 분기 블록 8개, 1,000회.

| p10 | p50 | p90 |
|---:|---:|---:|
| 4,882 % | **39,646 %** | 238,890 % |

헤드라인 248,610 %는 분포의 상단(p90 근처)이다. 중앙값만 봐도 39,646 %로 충분히 크지만, 분포 폭이 50배다. **한 점 추정으로 자본을 배분하면 안 된다.**

---

## 4. 외부 근거 — 무엇이 이 후보를 지지하고, 무엇이 반박하는가

등급: P1 = 상위 학술지·복수 표본·직접 증거, P2 = 분야 학술지/신뢰할 만한 워킹페이퍼·단일 시장, P3 = 실무/장기 역사이나 동료심사 아님. 인용은 대표 주장만.

| 출처 | 등급 | 주장 | 이 후보에 대한 의미 | 한계/충돌 |
|---|---|---|---|---|
| Liu, Tsyvinski & Wu (2022), *Common Risk Factors in Cryptocurrency*, JF 77(2) | P1 | 시장·규모·모멘텀 3요인이 암호화폐 횡단면을 설명, 모멘텀 견고 | 추세/모멘텀 코어의 학술적 근거 | 비용·유동성·극단 꼬리 미반영 |
| Liu & Tsyvinski (2021), *Risks and Returns of Cryptocurrency*, RFS 34(6) | P1 | 네트워크 요인이 생산·매크로 요인보다 중요 | 온체인/네트워크 데이터의 우선순위 | 데이터 품질·시차 |
| Borgards (2021), *Dynamic time series momentum of cryptocurrencies*, NAJEF 57 | P2 | 20개 코인에서 모멘텀 구간이 길고 크며 위험조정 수익 우위 | TSMOM 코어 지지 | 단일 표본·기간 |
| ACFR working paper (2023/24), *Time-Series and Cross-Sectional Momentum in the Cryptocurrency Market* | P2 | winners의 TSMOM은 강하지만, 현실적 비용 후 XSMOM은 약함 | 롱온리 추세 쪽이 낫다는 선택과 일치 | 워킹페이퍼, 비용 가정 의존 |
| Huang, Li, Wang & Zhou (2020), *Time series momentum: Is it there?*, JFE 135(3) | P1 | TSMOM의 통계적 증거는 약하고, 수익성은 역사적 평균과 유사 | **추세 코어의 취약성**을 경고 | 자산군·표본 차이 |
| Barroso & Santa-Clara (2015), *Momentum has its moments*, JFE 116(1) | P1 | 위험관리 모멘텀 Sharpe 0.53→0.97, crash risk 축소 | 변동성/리스크 정규화의 근거 | 주식 모멘텀, 암호화폐 아님 |
| Moreira & Muir (2017), *Volatility-Managed Portfolios*, JF 72(4) | P1 | 변동성 관리 포트폴리오가 큰 알파·Sharpe 개선 | 포트폴리오 vol target 가설 | vol 예측 오차·레버리지 비용 |
| Harvey et al. (2018), *The Impact of Volatility Targeting*, JPM 45(1) | P1/P2 | 위험자산(주식·크레딧)에는 Sharpe 개선, 채권·FX·원자재에는 약함 | 암호화폐는 위험자산이므로 vol target 후보 | 암호화폐 고유 crash·유동성 |
| Yang (2025), *Risk-managed momentum in cryptocurrency markets*, FRL 85 | P2 | 주간 수익 3.18→3.47 %, Sharpe 1.12→1.42, 장기 crash 없음 | 암호화폐 risk-managed momentum 지지 | 단일 표본·기간 |
| Grobys et al. (2025), *Cryptocurrency momentum has (not) its moments*, FMPM 39(4) | P2 | 암호화폐 모멘텀은 심한 crash에 노출, 한 코인만으로도 유의성 상실; vol management가 완화 | **꼬리위험**과 vol management의 필요성 | Yang과 결론 일부 충돌 |
| Sadaqat & Butt (2023), *Stop-loss rules and momentum payoffs in cryptocurrencies*, JBEF 39 | P2 | 147개 코인 2015-2022, stop-loss 모멘텀이 수익·Sharpe·알파 모두 우위 | 구조적 손절 유지의 근거 | 손절 폭·체결 가정 |
| Han, Zhou & Zhu (2014), *Taming Momentum Crashes*, SSRN 2407199 | P2 | 10 % stop이 최대 월손실 -49.79→-11.36 %, Sharpe 2배 이상 | 손절이 crash를 줄인다 | 주식 모멘텀, 10 % 고정 |
| Kaminski & Lo (2014), *When do stop-loss rules stop losses?*, JFM 18 | P1 | stop은 모멘텀/양의 자기상관에서 가치, random walk에서는 기대수익 감소 | 추세 코어에는 stop이 정합적 | 조건부 효과, 파라미터 민감 |
| BIS Working Paper 1087 (2025), *Crypto carry* | P1/P2 | 암호화폐 carry는 연 10 % 이상, 때로 60 %; 높은 carry는 crash를 예고, cash-and-carry도 margin/liquidation 위험 | **추세와 비상관인 새 수익원** | 차입·청산·거래소 리스크 |
| Anastasopoulos et al. (2026), *Order flow and cryptocurrency returns*, JFM 79 | P1 | world order flow가 암호화폐 수익을 설명·예측, OOS에서 펀더멘털을 압도 | order-flow 데이터 우선순위 | 로컬 이력이 짧음 |
| Harvey, Liu & Zhu (2016), *…and the Cross-Section of Expected Returns*, RFS 29(1) | P1 | 새 팩터는 t > 3.0 필요 | 220+ 시험 그리드의 과최적화 경고 | 팩터 연구 기준, 전략 전체 아님 |
| Bailey & López de Prado (2014), *The Deflated Sharpe Ratio*, SSRN 2460551 | P2 | 다중시험·비정규성을 보정한 DSR | 헤드라인 Sharpe/수익의 할인 | 시험 수·시험 간 분산 추정 필요 |
| AQR (2017), *A Century of Evidence on Trend-Following Investing* | P3 | 1880-1990 추세추종이 일관되게 수익, 최근 crowding | 장기 추세 프리미엄 | 최근 구간은 약화 |

**종합:** 외부 근거는 (a) 추세/모멘텀 코어, (b) 손절, (c) 위험 정규화의 **메커니즘**을 지지한다. 그러나 (d) 최근 암호화폐 모멘텀의 crash, (e) TSMOM의 통계적 취약성, (f) 다중시험 할인을 함께 말한다. 이 후보의 2026 +788 %를 "검증됨"으로 만드는 근거는 없다.

주요 링크(수집 2026-10-22):

- Liu/Tsyvinski/Wu: https://doi.org/10.1111/jofi.13119
- Liu/Tsyvinski: https://academic.oup.com/rfs/article-abstract/34/6/2689/5912024
- Barroso/Santa-Clara: https://doi.org/10.1016/j.jfineco.2014.11.010
- Moreira/Muir: https://doi.org/10.1111/jofi.12513
- Harvey et al. vol targeting: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3175538
- Yang 2025: https://doi.org/10.1016/j.frl.2025.107879
- Grobys et al. 2025: https://doi.org/10.1007/s11408-025-00474-9
- Sadaqat/Butt 2023: https://doi.org/10.1016/j.jbef.2023.100833
- Kaminski/Lo 2014: https://doi.org/10.1016/j.finmar.2013.07.001
- Han/Zhou/Zhu: https://doi.org/10.2139/ssrn.2407199
- BIS crypto carry: https://www.bis.org/publications/working-paper-1087-crypto-carry
- Order flow: https://www.sciencedirect.com/science/article/pii/S1386418126000029
- Harvey/Liu/Zhu: https://doi.org/10.1093/rfs/hhv059
- DSR: https://doi.org/10.2139/ssrn.2460551
- AQR trend: https://www.aqr.com/Insights/Research/Journal-Article/A-Century-of-Evidence-on-Trend-Following-Investing
- ACFR momentum: https://acfr.aut.ac.nz/__data/assets/pdf_file/0009/918729/Time_Series_and_Cross_Sectional_Momentum_in_the_Cryptocurrency_Market_with_IA.pdf

---

## 5. 우선순위 — P0부터 P5

### P0. exact gap 재구성 (최우선, 새 알파 아님)

- 누락된 `terdien_a_gap`, `sig_score_gap`, `sleeve_score_gap`, `new_data_scan_gap`을 만든다.
- `best_rows("_gap")`을 정확한 z로 다시 조립하고, `gap_eval.py`를 그대로 재실행한다.
- 위 2.5 기준으로 통과/실패를 기록한다.
- **현재 예비 결과가 -60.5 %/86.6 %이므로, exact가 이를 뒤집을 가능성은 낮다.** 그래도 자본 배분 전에 반드시 닫는다.

### P1. 리스크 예산과 용량 (alpha 아님, 생존 조건)

- `k`를 0.1/0.15/0.2 중에서 **낙폭·용량·자본 규모**로 고른다. 2026은 선택에 쓰지 않는다.
- 참여 상한 0.1 % ADV를 기본으로 하고, `k=0.2`에서 용량 여유를 확인한다.
- $10M 이상이면 `k=0.6`은 금지. $1M에서도 0.1 % 상한이면 +3,328 %/47.2 %(OOS), +410 %/38.7 %(2026)다.
- 다음 단계로 square-root impact, 부분체결, 큐 위치를 evaluator에 추가한다.

### P2. 포트폴리오 변동성/레짐 (조건부)

- **진입 필터를 더하지 않는다.** 이미 S/R·EMA·RES·패턴·중립/회귀가 실패했다.
- 사전 등록: 30일 공분산으로 포트폴리오 실현 변동성을 예측해 신규 진입 규모를 `target/forecast`로 조절(0.5~1.5 cap). target 20/30 %, 4칸 이하.
- 통과 기준: 같은 낙폭에서 `k=0.2`보다 로그수익이 높을 때만 채택. gap에서 모든 슬리브가 음수인 상황에서 vol target이 알파를 만들지는 못한다. **기대효과는 낮음.**

### P3. carry/베이시스 슬리브 (새 수익원, 가장 유망)

- BIS: carry 연 10 % 이상, 높은 carry는 crash 예고. 추세와 상관이 낮을 수 있다.
- 현물+무기한 선물의 delta-neutral paper index를 만든다. 펀딩·베이시스·마진·청산·거래소 리스크를 포함한다.
- 필요 데이터: spot/perp 1m, funding, mark, open interest. 현 lake에 spot이 없으면 **오프라인 연구용**으로 Binance public spot 데이터를 별도 수집해야 한다(승인 필요).
- 통과 기준: Sharpe > 0.8, MDD < 15 %, 추세 북과 상관 < 0.3, 2025-2026 스트레스에서 플러스. **12개월 paper-shadow 전에는 자본 배분 없음.**

### P4. order flow / 옵션 skew / 온체인 (데이터 먼저)

- Order flow: JFM 2026은 강한 예측력을 보고하지만, 로컬 tape는 2026-08 이후만 있다. 최소 12개월 축적 후 t > 3.0 기준으로 시험한다. 지금 backtest하면 과최적화다.
- 옵션 skew/term structure: DVOL만으로는 부족. 체인 데이터가 확보되면 레짐 필터로만 시험한다.
- 온체인/네트워크: Liu & Tsyvinski 지지. 데이터 벤더·시차·결측이 커서 P3보다 뒤.

### P5. 실행/용량

- 참여율·impact·부분체결·펀딩 스트레스·큐 위치를 shadow에서 측정한다.
- capacity-aware backtest는 이미 간단히 했다(0.1 %/1 % ADV). 다음은 impact model과 주문 분할이다.
- 실거래 전환은 없다. mainnet 주문·서명 경로는 영구 금지.

---

## 6. 다시 하지 말 것

- S/R room 필터(`room<1R/2R/3R`, `clear_pivot`) — 전부 악화.
- `2R + 1R break-even` — OOS 248,610→36,102 %, 2026 788→207 %.
- 2R/6R, trailing/chandelier, partial, EMA/RES, predictive exit — 3R 고정보다 나쁨.
- ATR2/ATR3/BASE stop 재시험 — 이미 그리드 완료.
- drawdown throttle, same-direction cap — 악화.
- alt 확장(ADA/AVAX/DOGE/LINK/BNB), WAVE-9 — 기록 북을 못 이김.
- 중립/회귀/패턴 추가 — 마이너스.
- cross-venue 축 — OOS 악화, 2026만 좋아짐.
- 2026을 보고 새 규칙 선택 — 금지.
- heat cap을 알파로 포장 — 금지(진단임).
- k를 0.6으로 올려 헤드라인 추격 — gap -60.5 %, 용량 1 % ADV 47.8 % 초과.

---

## 7. 한계

1. **gap 재구성은 exact가 아니다.** ASIG/H1SIG/SHU z=0, A는 OOS 동결 모델, A의 새 데이터 팩터(`terdien_a`) 누락. 진입·청산·TIDE·겹침은 최종 후보와 같다.
2. gap은 14개월 한 regime이다. 추세 추종의 긴 flat period일 수 있다. "전략이 죽었다"가 아니라 "2026 +788 %를 전진 증거로 쓸 수 없다"이다.
3. 2026은 독립 창이 아니다. 이미 수백 칸 선택에 쓰였다.
4. 비용은 maker/taker+funding 포함이나, market impact·queue·partial fill은 없다. capacity는 20일 ADV와 참여 상한만 본 상한이다.
5. 외부 문헌은 메커니즘 근거이지, 이 후보의 직접 검증이 아니다. 표본·비용·시장이 다르다.
6. 부트스트랩은 OOS 분기 8블록이라 2025-02..03을 완전히 덮지 않는다.

---

## 8. 산출물

- `scripts/research/gap_eval.py` — gap 재구성·k 스윕·슬리브 평균 R. `gap_eval.csv`.
- `scripts/research/portfolio_audit.py` — heat/집중도/비용/용량 감사.
- `scripts/research/score_wf.py` — `WF_QUARTERS` 환경변수로 gap 분기 확장.
- `scripts/research/sleeves.py` — `feature_scan{E.TAG}`로 gap A_TP3 생성.
- `scripts/research/signal_mgmt.py` — `MGMT_IDS`/`MGMT_TP3_ONLY`로 gap 강한신호/숏만 생성.
- `scripts/research/combo_lab.py` — `strong(tag)`가 `signal_mgmt{tag}`를 읽도록.
- `scripts/research/exit_overlap_lab.py` — `load_bars("gap")`.
- 데이터 산출물은 `data/research_v3/edge_scan/`(gitignore).

**검증:** `py_compile` 통과, `safety_invariant_check.py` PASS. 엔진·데스크·봇·킬스위치 변경 0, 실거래 경로 0.

---

## 9. 다음 세션의 첫 명령

```powershell
# 1) exact P0 입력 보완 (new_data_scan_gap, terdien_a_gap, sig_score_gap, sleeve_score_gap)
# 2) exact gap_eval
py -3.12 scripts/research/gap_eval.py

# 3) P1 용량/리스크 예산
py -3.12 scripts/research/portfolio_audit.py cap
```

**판정 규칙:** exact P0가 2.5 기준을 통과하지 못하면, 이 후보는 "연구 후보"로 동결하고 P3(carry)로 이동한다. gap에서 필터를 추가해 통과시키려 하지 않는다.
