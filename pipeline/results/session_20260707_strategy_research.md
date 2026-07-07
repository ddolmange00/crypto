# 전략 보완/추가 — 이중트랙 조사 + 실측 성과 진단 (2026-07-07)

> 방식: 외부 이론(GitHub·논문·리포트) 4트랙 + 내부 코드 지형 1트랙 병렬 조사 → 코드 대조 → **실제 섀도우 로그 실측**으로 레버 확정.
> 핵심 결론: **문헌 Tier-1(exit 캘리브레이션)은 실측서 오답 — 진짜 레버는 진입 선별성/−EV 엔진 억제.**

---

## ⭐ 실측 성과 진단 (문헌보다 우선하는 근거 — cohort_performance_report.py, reconstructor net-R SSOT)

전략층은 **이미 플러그인이고 41개 엔진이 섀도우 라이브**(31 plugin 중 26 ON + 코어 ~15, OFF 5개는 의도적 folklore). MFE/MAE 관측기도 이미 ON. 데이터 803 trade + 10.9k shadow + 7.3k MFE점 축적. → "전략 추가/측정기 구축"은 이미 완료. **성과 레버 먼저**(대표님 2026-07-07, S1 자동발견 skip).

**실측 (clean 377건, net-R SSOT):**
- **시스템 전반 −EV** — 거의 전 엔진 net-R 음수.
- **CI 0 제외(통계 확신) −EV 엔진:** Scalp1m(n20 WR35% meanR **−0.825** sumR−16.5) · Scalp3m(n36 **WR14%** sumR−12.2) · ZoneScenario(n96 WR40% sumR **−24.7**) · FearGreedExtreme(n20 sumR−6.6) · TrendPullback(n10) · DonchianVolumeBreakout.
- **최대 누수 cohort:** `?/none`(n62 **WR13%** meanR−0.63 sumR **−39.1**) — sl_basis=none·style 미상 → 라벨링/위생 조사 필요.
- **exit 지배 = TIME_STOP**(Breakdown 22/48, LSR 19/34, Scalp1m 12/20). **TP2 거의 0, TP1도 저조**(Scalp3m 3/22).

**→ 레버 재판정:**
1. **exit 캘리브레이션(문헌 1순위)은 현 데이터서 오답** — 트레이드가 TP1조차 못 감 → 버릴 MFE 자체가 안 생김. 조기청산 아닌 **진입 미추종**이 문제.
2. **진짜 레버 = 진입 선별성 / −EV 엔진 억제.** TIME_STOP 지배 + 저 TP1도달 = chop 진입(WR36% 진단 일치). via-negativa: 확신 −EV 스캘핑 엔진 **억제/삭제**가 최속 EV 개선 — 기존 observe-only `engine_eligibility` enforce 승격(일부 cohort n≥30 충족).
3. `?/none −39.1` 위생 클러스터 별도 조사.

*주의(margin-of-safety):* CI 0 포함 cohort는 근거 불충분 — 억제는 CI 0 제외 + n 충분 엔진만.

---

## 외부 조사 후보 (참고 — 실측이 우선하나 진입 선별성 개선에 재사용)

**저TF 신호(진입 선별성 — 실측 레버와 정합):**
- chop 필터 앙상블(Hurst+ADX+Kaufman ER 연속 scaler) — 키스톤 확장, peer-reviewed(MDPI Hurst). **진입 미추종 억제에 직결.**
- fee-aware adverse-selection 가드(arXiv 2502.18625) — "limit로 fee 절약"의 역효과 차단.
- OFI/taker(arXiv 2602.00776) — horizon 3초 HFT, 1m+ 감쇠 → skip.

**레짐(진입 게이팅):**
- Statistical Jump Model(arXiv 2402.05272, A-, lookahead 구조배제) — 현 provider 피처 흡수, pip. observe 병행 후보.
- Meta-labeling+triple-barrier(Lopez de Prado) — eligibility와 동형, 필터/사이징만.

**청산(실측상 우선순위 하락):**
- MFE/MAE 캘리브레이션 — 인프라 이미 존재하나 현 데이터선 MFE 미생성이라 후순위.
- 추세-생존 exit(Clare 2013, peer-reviewed) — TP1 도달 개선 후 의미.

**Skip(hype/불일치):** OFI 마이크로트리거, ICT-SMC 스윕, 온체인 넷플로우, ETH/BTC 도미넌스, Chandelier 특정배수.

**정직화:** 문헌 수치 대부분 주식(JM·Clare) — 크립토 미검증, 원리만. 채택분은 섀도우 실측 재검. fee floor는 실측+문헌 양쪽 확증(진짜 벽).

---

## 위생/구조 (내부 researcher 발굴)
- multi_tf 엔진(Scalp1m/3m/Alma/Day5m/15m) RR `rr_target` env 하드코딩 = tier/regime 무감(trend_pullback은 resolver SSOT). 저-WR 저TF −EV 구조 위험 → resolver SSOT 통일 후보.
- Breakdown 숏 funding 게이트 doctrine 역방향(`breakdown_signal.py:56-60`).

## 남은 작업(대표님 결정 반영)
- **다음:** 성과 레버 = 진입 선별성/−EV 엔진 억제 착수(포크: 엔진 억제 vs 진입필터 vs `?/none` 위생).
- **보류:** S1 자동발견(편의성, 무edge). S3 binance_virtual 제거→paper 단일(유효, 성과 뒤).

## 출처
JM: arXiv 2402.05272 · Meta-labeling: Lopez de Prado AFML, hudson-and-thames · Exit: Clare et al. 2013 (openaccess.city.ac.uk/17842) · MFE/MAE: quantifiedstrategies · fee: arXiv 2502.18625 · OFI: arXiv 2602.00776 · Hurst: MDPI 2227-7390/12/18/2911
