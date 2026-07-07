# 손익 비대칭("수익 쥐꼬리·손실 극대화") 4-렌즈 병렬 해부 — 종합 (2026-07-07)

> Fable 지휘 + opus 4 서브에이전트 병렬(스코프 비중복: FearGreed 부검 / 데이터 포렌식 / 관리층 코드 / SL-TP 기하). 성과 수치 전부 reconstructor `r_multiple_net` SSOT. 유효 read = paper venue·7월(post-fix) — 5~6월=pre-fix, binance_virtual 166건=가짜SL 오염.

## 손익 방정식 (실측 n=379)

- WR 33%(7월 45.8%) × 평균익 **+0.45R** vs 평균손 −0.60R(7월 **−0.79R**) → payoff **0.76**(7월 0.56) → EV −0.25R/건
- 7월 역설: WR은 올랐는데(L1 HTF게이트 효과 추정) payoff 악화 — 승률 개선분을 손실 tail이 상쇄
- disposition 기각: 손실이 승리보다 *짧게* 보유(0.71×). "TP<SL 명목 기하"도 기각(RR1<1 cell 0개)

## 손실 극대화 = HARD_SL 단일 채널

- 전체 순손실 −95.3R 중 **HARD_SL 혼자 −97.9R**(109건, meanR −0.898) — 나머지 exit 합산 ≈ 본전
- **스톱 1회 실현비용: paper 중앙값 −1.124R, 71%가 −1R 초과** — 체계적 ~12% 초과(수수료+슬리피지). 역행 자체는 −1R 안 넘음(39중 1) → 초과는 체결/회계 단계
- 손실측 관리 장치 **0개**: BE/트레일/giveback/tp_downward 전부 `favorable_r>0` 게이트 — 패자는 full SL까지 무개입 (L1, S1)
- MAX_LOSS_R 백스톱 2.5R vs 실현 승리 ~0.5R (L2, S2)

## 수익 쥐꼬리 = 3겹 합작

| 층 | 기전 | file:line |
|---|---|---|
| 기하 | scalp 6셀 RR1=1.08~1.39(fee 후 ≈BE), panic 조합 1.016. 주력(TrendPullback·MomentumBurst)이 최악 cell 소비, multi_tf는 1.5 하드코딩(이원화 아이러니) | tier_thresholds.yaml·threshold_resolver.py:80-85 (F1·F2) |
| 관리-시간 | scalp `extend_cap_min=0` → RUNNER 연장 dead code(Breakdown 60min·Scalp1m 2min 강제컷) + TIME_STOP 전량청산이 TP1 체크보다 先 | trade_style_policy.py:52·adaptive_time_stop.py:131-138 (W1)·position_monitor.py:1081 vs 1097 (W2) |
| 관리-SL조임 | scalp +0.4R 본절이동 + SL 조임 3종이 SL체크 앞 매 틱 → 트레일 청산 meanR +0.139(본전컷) → TP2≈0 | exit_profile.py·position_monitor.py:784-951 (W3) |

- **승자 MFE capture 50%**: peak 0.917R → 실현 0.486R. MFE>1R 후 loss = 0건(반납은 부차적) — 지배 패턴은 "애초에 얕게 끝남"
- **패자는 초반부터 식별 가능**: peak favorable 중앙값 0.11R(녹색을 못 밟음) → 손실 조기컷 룰의 데이터 근거

## FearGreedExtreme 부검 (OFF 적용됨 — lifecycle DISABLED_MAINTENANCE + .env)

- 사인 = HARD_SL 22건 −18.54R 단일 채널(WR 0%, 중앙 38min). 100% LONG(극단공포 knife-catching). F&G 8~12로 임계는 진짜 극단 — 극단공포=하락지속장이라 최악 타이밍
- 구조 모순: swing 논지(TP2 3.5R) × SL 1.5ATR(38min 컷) × scalp 60min 강등 → 논지 발현 불가
- **판정: 영구폐기 방향**(down_trend pocket +0.155는 n8 CI 0걸침 — 부활근거 불가). capitulation 반등은 기존 reversal 엔진에 흡수가 정합

## 수술 우선순위 → 2차 웨이브 (opus 3 병렬 착수 2026-07-07)

| # | 수술 | 방식 | 상태 |
|---|---|---|---|
| A | **W1+W2 승자 러너 구조**: scalp RUNNER 연장 복원(+env 플래그) + 이익중 TIME_STOP→부분+트레일 전환(손실중 전량컷 유지) | 구현(최소 diff, 기존 primitive 재사용) → 2-lens 후속 | 진행중 |
| B | **스톱 −1.12R 초과 분해**: fee 회계 vs 슬리피지 vs 5초 틱 지연 — fill_vs_trigger_bps 실데이터로 성분별 정량 | read-only 진단 | 진행중 |
| C | **BE 0.4R 검증 + 손실컷 룰 캘리브레이션**: mfe_path 시계열로 (BE trigger, 손실컷 N분/X R) 데이터 임계 산출 | read-only 분석+설계 | 진행중 |
| — | F1/F2 기하 상향(scalp TP1 mult) | Stage-2 WR 실측 후 shrinkage로 값 확정(0-A — 직관 상향 금지) | 대기 |
| — | L2 백스톱 2.5R 하향·L3 SL defer 차단 | C 결과와 함께 판정 | 대기 |

## 2차 웨이브 결과 (B·C 완료 2026-07-07 심야)

### B — 스톱 −1.12R 초과 분해 (수수께끼 해소)
- **초과 12.4%(중앙값) = 수수료 11.3%(~91%) + 슬리피지모델 2.8% + 틱지연 ~0%.** 미설명 잔여 없음(per-position 항등식 정확).
- 메커니즘: 설계 −1R은 **fee 미포함 가격-R**(reconstructor risk 분모에 fee 없음) + 왕복 taker 8bp ÷ **중앙 스톱거리 0.70%**(타이트 scalp 스톱이 증폭기) = fee_R 11.4%.
- 판정: **회계적 필연** — 슬리피지/지연 쫓지 말 것. 구조 레버 = 스톱거리 확대 or maker 라우팅 or R 정의를 fee-inclusive로. (F1 기하 트랙과 합류 — Stage-2 후)
- S2 latent(doc-lock): `position_monitor.py:1774`가 `trigger_price=mark` 기록 → `fill_vs_trigger_bps`는 "스톱 관통"이 아니라 broker-slip-vs-mark. 학습 소비자 오독 주의.

### C — BE/손실컷 데이터 캘리브레이션 (mfe_path 73포지션 join)
- **W3 BE@0.4R은 역효과 확정**: 0.4R 도달 후 0R 되눌림 9건 중 **최종 승자 7 vs 패자 2(3.5:1)** — BE가 러너를 죽이고 패자는 애초에 0.4R을 못 밟음(peak 중앙 0.12R). 권고: **scalp BE 0.4→0.8R 상향**(exit_profile.py:45-59), BE 역할 = 승자 이익잠금으로 축소. 신뢰도 방향성(scalp n=4 — prior는 문헌 확정 필요).
- **L1 조기 손실컷 = 데이터 확신**: **N=10분 & peak<0.1R → 컷** 순EV **+0.243R/트리거**(n=24: 패자 20 salvage ~0.5R/건 > 승자 4 오컷 0.71R/건). X≥0.2R은 음수 — 채택 금지. observe→enforce 2단 권장. 배선 = `early_loss_cut.py` 신규 순수 predicate + position_monitor BE블록 직전(TP1 미체결 한정).
- 조율 계약: W3·L1 구현은 **A(W1/W2) 완료 후** 같은 파일에 순서 배선(중복 발화 방지).

### 3차 웨이브 완료 (2026-07-08 — 수술 전체 마감)
- **W1/W2 구현 + 2-lens REFUTE 통과**: safety·quant 둘 다 **S0=0·S1=0·apply now**. REFUTE 표적 11개 중 9 반증(손실 누수·초단타 연장 누수·SL 후퇴·킬스위치·lookahead 전부 없음).
- **2-lens 수렴 보완 F1·F2 반영(lead 직접)**:
  - F1: `time_stop_partial_done` → Position 정식 필드 + broker save/load 영속(paper/binance_virtual, `max_favorable_r` 선례) + **monitor가 mutation 직후 best-effort 재영속**(fill-time persist가 flag=False로 스냅되는 순서 갭 봉합). 재시작 재-partial churn 차단, roundtrip 테스트.
  - F2: 부분전환 게이트 하한 = **BE buffer SSOT**(`breakeven_r.be_buffer_r()` 신설, `CRYPTO_BREAKEVEN_BUFFER_R` 0.2R). sub-buffer(0<fav≤0.2R) 이익은 기존 전량 TIME_STOP(정직 라벨) — BE SL이 현재가 넘어 즉발 스톱아웃되며 SL로 오염 기록되는 것 차단.
- **W3+L1 구현 완료**(D): scalp/역추세 8엔진 BE 0.4/0.5→**0.8R** + `early_loss_cut.py` 신규(10min & peak<0.1R & TP1미체결 & 손실중 & not SL-hit & not freeze → EARLY_LOSS_CUT 전량, journal 관측 병행). D 자체검증서 correctness 결함 1건(실SL 재라벨) 발견·근본수정.
- **검증**: 전체 pytest **exit=0**(2회 — D 완료 후 + F1/F2 반영 후). rollback env: SCALP_RUNNER_EXTEND / TIMESTOP_PROFIT_PARTIAL / EARLY_LOSS_CUT_* / EXIT_PROFILE.
- FearGreedExtreme 영구 OFF = taxonomy spec `default_enabled=False`(governance 정합 — .env override는 governance 테스트가 차단, 초기 .env 방식은 철회). 러닝 봇은 lifecycle hot-reload로 이미 제외(23:56 실증). 래퍼 키공간 버그fix 포함.

### W3/L1 2-lens REFUTE 완료 (opus, 2026-07-08) — S0=0 / S1=0, apply now
- **safety**: 이익/SL/freeze 발동 누수·be_buffer 값 divergence·buffer=0 회귀·직렬화 하위호환·스레드 경합·lookahead 전부 반증. **S2 latent(accepted)**: early_loss_cut peak-feed 가 `triple_barrier ON`(기본 ON)에 silently 의존 — early_loss_cut.py docstring 에 명시(§3-J, giveback/W2 도 공유하는 기존 커플링).
- **quant**: 부호·대칭·영속·임계 단조성(0.1<0.2<0.5<0.8, 데드존 없음)·lookahead 클린. **S2-1(accepted, 수정완료)**: F2 게이트 하한이 `be_buffer_r()`(r_offset 0.2R)만 커버 → fee_offset 지배 타이트스톱(<0.5%)에서 잔량 즉시 스톱아웃·SL 오라벨 잔존. **fix**: `breakeven_r.be_offset_r(position)`(=max(fee_offset,r_offset)/risk_dist) 신설, F2 하한을 이 값으로 → 타이트 0.4% 스톱 하한 0.2→0.25R 상향(표준스톱 0.2 유지), pytest 검증.
- **자가 캐치(테스트 오염)**: `early_loss_cut.jsonl` 31행 합성 오염(D pytest 가 실 observe 경로 write) — 근본원인 = conftest 로그격리 목록에 `_EARLY_LOSS_CUT_JOURNAL` 누락(IMP-373 픽스처 유형). conftest 격리 추가 + 실파일 truncate(백업 /tmp/early_loss_cut_testpollution_backup.jsonl).
- **검증**: 전체 pytest exit=0(F2 보완 후). **봇 재기동 01:26(nohup — screen 불안정 폴백) = 검수-최종 로직 라이브**(FearGreed 제외·에러0·29엔진).

### 남은 실행 큐 (전부 데이터 대기·비차단)
1. **섀도우 forward 실측** — 새 exit 라벨(TIME_STOP_PARTIAL·EARLY_LOSS_CUT) 쌓인 뒤 `cohort_performance_report.py`로 payoff(0.76→?)·HARD_SL 비중·leg2 배치/체결율 재측정.
2. **L1 enforce 강도(quant S2-2)**: +0.243R/n=24 는 in-sample fit(홀드아웃 0) — 섀도우 enforce 가 곧 검증(=paper, 무손실). forward EV 음수면 env rollback. (프로젝트 도리: 섀도우 녹임 = 검증경로)
3. **재현 스크립트(quant S2-4)**: +0.243R·BE 되눌림표(7:2) 커밋 스크립트 부재 — 0-A 재현성 위해 1개 추가(defer).
4. 스톱 fee_R 구조 레버(스톱거리·maker)는 F1 기하와 함께 Stage-2 후.
5. quant/safety 공통 권고: `/deep-review order-path`+`/indie-review` 모델-독립 가산(선택).

관련: [session_20260707_system_audit_priorities.md](session_20260707_system_audit_priorities.md) · [session_20260707_strategy_research.md](session_20260707_strategy_research.md)
