# 2026-10-22 거래량 급감 + 매물대 롱 진입 검증

## 목표
정민님 지시: "거래량과 매물대 해서 거래량 크게 하락때 끝에서 롱진입" 같은 조건을 넣어보고 최고 조합을 찾아봐.

기존 `vp_pullback`(추세 방향 매물대 지지 pullback)은 이미 전 구간 음수였다. 이번에는 메커니즘을 분리해 새로 검증했다.

- 하락 끝에서 **매도 거래량이 급감**(dry-up)한 뒤 1H 반전 확인이 나오면 롱.
- 가격이 30일 **매물대 POC**(최대 거래량 가격) 부근일 때만 진입.
- 거래량 급감만 / POC만 / 둘 다 / 거래량 climax 후 dry-up을 각각 분리해 비교.

## 사전 고정 규칙
- 데이터: BTC·ETH·SOL·XRP, 1H 신호, 1m 체결. 2022-08-01~2026-05-15.
- 하락: 직전 24개 1H 종가 최고 대비 현재 종가 하락폭 ≥ 1.0 또는 2.0 ATR1H, 그리고 최근 3개 1H 봉 안에 24h 신저가.
- 거래량 dry-up: 신호 직전 3개 1H 봉 거래량 합 / 직전 14일 동일 시간대 중앙값 ≤ 0.50.
- 거래량 climax: 직전 24h 최대 1H 거래량 ≥ 직전 14일 중앙값 × 2.0. 그 뒤 dry-up이 오는 조합도 별도 셀.
- 매물대: 30일 1H 종가를 0.25×ATR1D bin으로 묶어 POC 산출. POC와 종가 거리 ≤ 0.75 ATR1H이면 "POC 부근".
- 확인: 약(종가>직전 종가), 강(종가>직전 고가), 강+EMA20(1H) 세 종류.
- 진입: 신호 1H 종가 다음 1m 시가. 수수료 taker 0.02% + 슬리피지 0.05%, 목표 maker, 손절 taker+0.05%. 펀딩 포함.
- 손절: 최근 24개 1H 최저가 - 0.5 ATR1H. 손절폭 0.3~3.0 ATR만 허용. 목표 3R 고정, 최대 3일. 2R/4R은 민감도.
- 한 종목당 동시 1포지션. 2026 구간은 선택에 쓰지 않음.
- OOS: 2023-02-01~2025-03-26. Gap: 2025-04-01~2026-05-15.

## 결과

### 1) 사용자 조건 그대로: 하락 + dry-up + POC + 강한 반전
| 셀 | OOS n | OOS 평균 | OOS t | Gap n | Gap 평균 | Gap t |
|---|---:|---:|---:|---:|---:|---:|
| D1.0 dry POC strong | 6 | -0.482R | -0.73 | 5 | +0.443R | 0.44 |
| D1.0 dry POC strong+EMA | 1 | -1.121R | — | 2 | 음수(1건 대형 손실) | — |
| D1.0 dry POC weak | 11 | -0.789R | -2.18 | 11 | -0.852R | -0.85 |
| D2.0 dry POC strong | 3 | -1.131R | -45.4 | 4 | +0.710R | 0.71 |

POC 조건을 넣으면 표본이 1~11건으로 줄고, OOS가 일관되게 크게 음수다. Gap의 양수는 3~5건에 불과해 신뢰할 수 없다.

### 2) POC 없이 dry-up만
| 셀 | OOS n | OOS 평균 | Gap n | Gap 평균 |
|---|---:|---:|---:|---:|
| D1.0 dry none strong | 53 | -0.021R | 35 | -1.240R |
| D0.0 dry none strong (하락 조건 없음) | 402 | -0.265R | 229 | -0.195R |
| D1.0 none none strong (dry-up 없음) | 1,092 | -0.223R | 645 | -0.134R |

dry-up 단독, 하락+반전 단독 모두 음수다. 거래량 dry-up이 반전의 원인이라는 증거가 없다.

### 3) 거래량 climax 후 dry-up (유일하게 양수인 가지)
| 셀 | OOS n | OOS 평균 | OOS t | Gap n | Gap 평균 | Gap t |
|---|---:|---:|---:|---:|---:|---:|
| D2.0 dry+climax none strong 3R | 14 | +0.183R | 0.38 | 9 | +0.201R | 0.30 |
| D1.0 dry+climax none strong 3R | 19 | +0.026R | 0.06 | 13 | +0.260R | 0.49 |
| D1.0 dry+climax none strong, D1 상승 | 16 | +0.247R | 0.53 | 3 | +0.133R | 0.10 |

- 2R/4R로 바꿔도 유의하지 않다: D1 climax 2R OOS -0.115R/Gap +0.021R, 4R +0.013R/+0.269R.
- 절제(ablation): climax만 있고 dry-up 없음 OOS -0.237R/Gap -0.105R. dry-up만 있고 climax 없음 OOS -0.021R/Gap -0.342R. 즉 두 조건의 **상호작용만** 양수인데, 14~19건의 작은 표본이고 t < 0.5다.
- 종목별: OOS discovery는 BTC·ETH·SOL·XRP 모두 음수. Gap 양수는 ETH 1건, SOL 3건, XRP 5건에 의존. BTC Gap은 -0.188R(4건). 광범위한 일관성 없음.

### 4) 표본 30건 이상 + 두 구간 모두 양수인 셀
없음. n≥30인 셀 중 최선도 OOS -0.126R / Gap -0.135R(`D1.0 none none strong+EMA`, 157/99건)였다. 즉 "돈을 걸 수 있는 조합"은 이번 격자에서 나오지 않았다.

### 5) 매물대 정의 민감도
- POC 0.75 ATR: 표본 1~11건, 평균 -0.4~-1.1R.
- 좁은 HVN(top 5% bin) 0.5 ATR: OOS +0.204R(12건) / Gap -0.019R(7건)로 불일치.
- POC 조건은 표본을 태우고 성과를 개선하지 못했다. "매물대 지지" 가설은 이번에도 지지되지 않는다.

## 판정
**기각.** 거래량 급감 + 매물대 POC + 하락 끝 롱 진입은 OOS와 Gap에서 재현되는 양의 기대값이 없다. 유일한 양수 가지(거래량 climax → dry-up → 강한 1H 반전)는 14~19건, t<0.5로 통계적으로 0과 구분되지 않고, POC를 넣으면 사라진다. 기존 고정 3R 북에 추가할 근거가 없다.

이 결과는 "나쁜 자리 진입을 거래량/매물대로 고친다"는 가설을 지지하지 않는다. 진입 필터를 더 쌓기보다, 이미 검증된 추세 진입·사이징·청산 규율을 유지하는 편이 낫다.

## 변경 파일
- `scripts/research/volume_dryup_lab.py` (신규, 연구 전용)
- `data/research_v3/edge_scan/volume_dryup_events.parquet`
- `data/research_v3/edge_scan/volume_dryup.parquet`
- `data/research_v3/edge_scan/volume_dryup_sens.parquet`
- `data/research_v3/edge_scan/volume_dryup_cells.csv`
- `data/research_v3/edge_scan/volume_dryup_sensitivity.csv`
- `data/research_v3/edge_scan/volume_dryup_sens.txt`
- 이 문서

## 실행한 검증
- `py -3.12 -m py_compile scripts/research/volume_dryup_lab.py` 통과.
- `python scripts/diagnostics/safety_invariant_check.py --paths scripts/research/volume_dryup_lab.py` → PASS.
- 엔진·데스크·봇·리스크 게이트·킬스위치 변경 없음. 라이브/메인넷 주문 없음.

## 남은 위험
- 1H 이벤트 연구이며, 최종 후보의 TIDE·겹침·사이징을 포함한 전체 포트폴리오 백테스트는 아니다.
- 42개 셀을 본 뒤의 민감도 분석이므로 다중검정 편향이 있다. 양수 가지를 채택하면 안 된다.
- POC는 0.25×ATR bin, 30일 창, 1H 종가 기준이다. bin 폭을 바꾸면 값은 달라질 수 있으나, POC 조건이 표본을 1~11건으로 줄이는 구조적 문제는 남는다.
- Gap 구간은 2025-04~2026-05이며, 2026-05-15 이후는 선택에 쓰지 않았다.

## 다음
1. 이 가지는 종결. 같은 아이디어를 임계값만 바꿔 재시도하지 않는다.
2. P0 Gap 정확 재구성(누락 z 입력)과 P1 용량/리스크 예산 설계로 복귀.
3. 새 진입 아이디어는 사전 등록 + n≥30 + OOS/Gap 동시 양수 + t≥2를 통과할 때만 후보로 올린다.
