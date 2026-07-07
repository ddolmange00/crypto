# 자동매매 시스템 전체 점검 — 보완·최적화 우선순위 (2026-07-07)

> 근거: PROGRESS 보드(07-07) + 이 세션 실측(cohort net-R 377건·leg2 0.5% 진단·플러그인 41엔진 확인) + 5트랙 조사 + 2-lens 검수 결과. 추측 없음 — 전부 file:line/실측 근거.

## A. 뼈대 상태 — 사실상 완성

10-spine 전 컴포넌트 ✅/🔶(S0=0, P2→P6 완주 07-07 종결). 전략층 = 플러그인 41엔진 라이브. 학습 venue 오염(가짜SL) 해소. 청산버퍼·재무장·DD-taper·S5 rollup 완료. **뼈대에 더 지을 게 없다 — 지금 병목은 코드가 아니라 "수정 이후(post-fix) 데이터"다.**

핵심 증거: 보드의 대기 항목 전부가 "표본 축적 후"에 게이트됨(Stage-2 WR·risk budget·leg2 검증·eligibility enforce). 5~6월 데이터는 pre-fix 오염이라 판단 근거로 못 씀. 7월 표본 57건 = 부족.

## B. 돈이 새는 곳 (실측, clean 377건 net-R SSOT)

| 증상 | 실측 | 뿌리 |
|---|---|---|
| 시스템 전반 −EV | 거의 전 엔진 음수 (단, 대부분 pre-fix 5~6월) | L1 HTF게이트(07-06) 이전 chop 진입 |
| 확신 −EV 엔진 | **FearGreedExtreme**(n20, CI 0제외, 7월도 −3.66) | fade가 국면 안 가리고 발화 |
| exit 지배 = TIME_STOP·TP1 미달 | Scalp3m TP1 3/22 등 | 진입 미추종(조기청산 아님 — exit 튜닝은 후순위) |
| 2차진입 사실상 0 (0.5%) | leg2 4/803 | ✅ **수술 완료(07-07)**: 자격 style 기준 + fixed fallback ON |

## C. 보완 우선순위

### P0 — 지금 (전부 저비용·가역)
1. **봇 섀도우 ON = 만사의 게이트.** Stage-2 WR·leg2 배치/체결율·by_strategy 성적표·day 언더사이징 — 전부 이 표본에 걸려 있음. 관측 지표: `ladder_leg2_submitted` reason 분포 / leg2 fill율(day vs swing) / 엔진별 WR.
2. **FearGreedExtreme 억제** (`CRYPTO_FEAR_GREED_ENABLED=0`) — 유일한 통계 확신 −EV + taxonomy상 backtest_only인데 라이브 ON(성격 불일치 이중 명분). 가역.
3. **반대신호 flip 승격 [대표님 지시 미구현]** — reverse_exit(score≥70)가 청산할 만큼 강한 반대 신호를 zone 큐 대기 없이 진입 승격. 단 추세국면 확인 조건부(chop flip-flop 방지). 설계→2-lens 필요.

### P1 — 코드 위생 (데이터 불필요, 이번 주)
4. **multi_tf 엔진 RR 이원화 봉합** — Scalp1m/3m/Alma/Day5m/15m이 `rr_target` env 하드코딩(tier/regime/vol 무감). trend_pullback은 L2로 resolver SSOT 전환됨. 거동보존 슬라이스.
5. **Breakdown 숏 funding 게이트 방향 판정** — 코드 자인 doctrine 역방향(`breakdown_signal.py:56-60`). `doc_intent` 모드 A/B로 default 판정.
6. **binance_virtual 제거 → paper 섀도우 단일화 [대표님 지시 잔여]** — main.py 모드·broker registry·tests. broker=review_priority → 검수 동반.
7. **source_engine 구조화 귀속 마무리**(b5a4ba9 진행 중) — 7월 데이터가 전부 ZoneScenario로 뭉침, `orig=` 문자열 파싱 의존 제거해야 엔진별 성적 측정이 깨끗해짐.

### P2 — 표본 축적 후 (봇 런 1~2주 뒤)
8. **Stage-2 WR 실측 → EV 문헌값 복귀** — 현 PRIOR_TREND=0.505 임시 un-gate. WR 확인 후 0.40 복귀(차단 재도입).
9. **engine_eligibility observe→enforce** — n≥30 + CI 0제외 cohort만. 국면×엔진 매핑이 "저점 롱 아무 때나" 문제의 구조적 해법.
10. **전략 risk budget**(by_strategy 성적표 — 07-07 배선, 축적 중).
11. **TrendPhase phase_bias 소비 완성**(S2 — dip-long 억제/flip 승격).
12. **day leg2 판정** — 체결율 낮으면 day 전용 TTL 단축 or leg2 거리 축소(검수 S2).

### P3 — 연구 트랙 (선택, 조사 완료분)
- **JM 레짐층**(arXiv 2402.05272, pip) observe 병행 → 현 라벨과 forward 변별 대조.
- **fee-aware adverse-selection 가드**(arXiv 2502.18625) — fee_edge 게이트 보강.
- **추세-생존 exit 승격**(Clare 2013) — TP1 도달 개선 *후에* 의미.
- **극단 펀딩 역추세** — 신규 아님, 기존 `FundingContrarian` 엔진 percentile 트리거 보강.
- **OI-가격 다이버전스** — confluence 보조축(신규 데이터 폴러).

## D. 하지 말 것 (판정 완료)
- S1 `@register_engine` 자동발견(편의성, 무edge — 대표님 skip 판정) · OFI 마이크로트리거(3초 HFT) · ICT-SMC 스윕(hype) · 온체인 넷플로우(유료·방향근거 없음) · ETH/BTC 도미넌스(edge 감쇠) · folklore 차트패턴 5종 재활성(Lo 2000) · exit 파라미터 튜닝(TP1 미달인데 exit부터 만지는 것 = 순서 역행).

## E. 권장 실행 순서
**오늘:** P0-1 봇 ON + P0-2 FearGreed OFF → **이번 주:** P0-3 flip 설계·P1-4~7 위생 → **표본 차면:** P2 순차. 
원칙: 모든 정책 변경은 post-fix 표본으로만 판정(pre-fix 5~6월 데이터로 튜닝 금지).

관련: [session_20260707_strategy_research.md](session_20260707_strategy_research.md) · 보드 = pipeline/board/phase/PROGRESS.md
