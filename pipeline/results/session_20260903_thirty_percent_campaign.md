---
type: result
status: active
updated: 2026-09-03
tags: [crypto, v3, sizing, manage, entry, desk, campaign]
---

# 세션 결과 — "하루 시드 대비 +30%" 캠페인 1차 수술 (2026-09-03)

> 지시 원문(대표님): "ui라던가 대시보드디자인에서 부족한 부분 데이터 전달을 위한 위젯 디자인, 브리핑페이지
> ui디자인 그리고 차트 랜더링 최적화, 그리고 매매 방식 파이프라인이라던가, 전략-시나리오 다듬고,
> 포지션관리쪽에서 진짜 부족한부분 싹 매꿔줘 하루에 수익률 전체 시드대비 30퍼 이상 나오도록."
> 편성: lead(지휘·사이징 직접 수술·최종 검수) + opus 감사 4렌즈(성과 법의학·데스크 UI/차트·관리
> 파이프라인·사이징 티어) + opus 코더 7(데스크 렌더·데스크 API·데스크 위젯·관리 payoff·관리 ADD·
> 진입 레인·신호 공급). 봇 기동/정지 0회 — 모든 변경은 다음 승인 재기동에서 발효.

## 0. 착수 시점 실측 (runtime.sqlite3 read-only, 14:30 KST)

| 항목 | 값 |
|---|---|
| 시드 → equity | 10,000 → 9,765 (−2.35%) |
| 실현 gross / 수수료 / 펀딩 | −121.01 / −53.41 / +0.28 |
| 청산 라운드트립 | 13 · 승률 15.4% · 평균 win +0.65R · 평균 loss −0.64R · E[R] −0.44 |
| 진입 빈도 | 24.5/일 (14.7h 15진입) |
| 06 판정 | 132건 중 승인 18(13.6%) · deny 상위 = liquidation_buffer_unavailable 52 · symbol_position_exists 51 |
| manage 판정 | 3,582행 중 실제 액션 13(0.36%) |

**+30%/일 산술**: +3,000/일 = 트레이드당 리스크 1%(100 USDT)일 때 30R/일. 실측 27진입/일이면 평균
net_R +1.11 이 필요하고(현재 −0.44), 동시 포지션이 5~6개로 회복되고 E[R] +0.30 이 되어야 도달한다.
사이즈만 키우면(4.08%/트레이드) 2연패에 일일손실 킬(5%) 트립 — **오늘 13건이 풀사이즈였다면 −5.68% 로
킬 트립**이었다(증거금 병목이 우연히 계좌를 살렸다). 따라서 순서 = 마찰·기하·관리 발화 → 동시성 →
티어. 티어(R 2~5%·레버리지 20)와 `max_daily_loss_fraction` 재설정은 대표님 판정 사항으로 남긴다.

## 1. 확정된 병목 (실코드·원장 근거)

1. **레버리지 선택 규칙이 봇을 1포지션으로 봉쇄** — `risk/sizing.py` 가 남은 증거금 전액을 basis 로
   `ceil(notional/basis)` = 맞는 최저 레버리지를 골라 첫 진입이 예산의 50~100% 를 삼킴(실측 XRP
   $2,666 → BTC $3,035 → ETH $44 먼지 → deny 52건). `max_leverage=10` 은 no-op. 청산버퍼는 41x 까지
   허용하고 있었으므로 52건의 `liquidation_buffer_unavailable` 라벨은 오분류.
2. **먼지 레그** — 승인 18건 중 7건이 의도 리스크의 0.04~4.4%(최악 명목가 $8.77) 로 체결돼 수수료·원장
   오염·심볼 점유만 남김.
3. **진입 사이징 좌표** — 06 이 밴드 reference 로 사이징하는데 체결은 밴드 안 다른 곳 → `fill_risk_drift`
   중앙 1.09·최대 1.37. 5건의 >1R 스톱아웃 초과분이 전부 이 성분(ETH 숏 −148 USDT = drift 1.372).
   보호주문 체결 자체는 충실(슬리피지 1bps).
4. **관리 격자 사실상 사망** — TP1·BE·타임스톱 영구 미발화, trail 은 proof 0.5R 문턱에 61% 사망,
   `TARGET_ZONE_REACHED` 가 P4 HOLD 라 구조 청산 좌표가 액션을 못 냄, ADD 는 7개 AND 관문의 곱으로
   4,352 신호 → 12 조립 → 1 체결.
5. **신호 공급** — 스캔 셀 13.0%(1,312)가 `required_candles_stale` 로 의견 자체를 못 냄. 원인 = 봉 경계
   직후 프레임 조립 지연(15m p50 2.5s) 동안 "허용 age = 봉 길이 1개" 계약이 충족 불가(시계 혼용).
   워터마크 역행 ValueError 15회가 틱 전체 intent 를 fail-closed 폐기(watch 레인이 reducer 가드 밖에서
   시계를 읽는 순서 결함).
6. **데스크** — 포지션별 R/MFE/MAE/SL·TP 거리, 수수료·펀딩, deny 전기간 census, 깔때기가 reader 에
   생산되고도 API projection 화이트리스트에서 잘려 화면 0(§3-O①). 관찰탭은 부팅 15초 내 진입 시
   TypeError 로 폴링이 죽고, 성과 차트 4개는 15초마다 파괴·재생성, 관찰 서브트리 17곳은 매 틱 재파싱.

## 2. 수정 내용

### 2-1. 사이징 (lead 직접 — review_priority: position_sizing)
- `RiskLimits.per_leg_margin_fraction`(None = 종전 basis, byte-identical — quant 검산: `heat.initial_margin_cash`
  가 전 포지션 합이라 basis=min(remaining, E·f)=remaining) — `resolve_leg_sizing` 의 margin basis 를 **레그당**
  발자국으로(LEG1·래더 LEG2·ADD 유닛 각각 ≤ 1 발자국, 포지션은 발자국 단위로 성장). 처음엔 포지션당(같은 심볼
  netting)으로 짰으나 quant REFUTE S3-3 "첫 레그가 발자국을 다 써 후속 레그 basis 0" 로 재정의. 명목가·리스크·
  청산버퍼·총 증거금 상한 판정 불변, 레버리지 선택만 바뀜. 다이얼 `risk.per_leg_margin_fraction` (0, max_total].
- `margin_capacity_exhausted` 사유 정직화(증거금 예산 0 을 청산버퍼로 오분류하던 경로) + 트레이스에 margin 후보
  0 기록(safety S3-1). 라이브 ADD 거부 7건·진입 deny 52건이 전부 이 오라벨이었음(A-6 검증으로 재확인).
- `RiskLimits.min_size_fraction_of_intent`(기본 0.25 — ADD-1 Turtle 유닛 계보 차용 prior, forward-reweight 대상 =
  09 dust census) — 캡에 깎여 의도 리스크의 25% 미만이면 `size_below_economic_floor`. **06 deny 는 레그를 죽이므로**
  (quant S2-1) 진입 레인이 이 사유 단독일 때 비소비 `BUDGET_HELD` 로 보류하고 band-drift 와 같은 streak 캡으로
  은퇴시킨다. 다이얼 (0,1].
- `max_fill_risk_drift=1.8` 근거 주석 정직화: 근본해(adverse 좌표 사이징)가 오늘 들어갔으므로 1.8 은 재측정 전
  미측정 carry-over(현금 상한 1.8R 은 불변).
- 테스트: `tests/auto_trade/risk/test_engine.py` +8, `test_units_models.py` +2, `app/test_risk_limits_tuning.py` +2.
  risk 스위트 250 passed · app/manage/entry/scenario 회귀 통과(1건 `test_executor_quiescence` 부하성 flake —
  단독 재실행 통과, ticks.py 미수정).

### 2-2. 관리 payoff/우선순위 격자 (opus 코더)
- `PayoffConfig.trail_proof_r` 0.2R 신설(다이얼 `manage.trail_proof_r` (0,0.5]) — trail 만 분리, pyramid·
  signal scale-out 은 0.5R 유지(리스크-증가 문턱 불변).
- `TARGET_ZONE_REACHED` → P3 PARTIAL_EXIT(conviction 시 TIGHTEN_STOP). `MANAGE_POLICY_VERSION` v4.
- `TP1_REACHED` P4 는 의도된 강등(2026-07-27)이라 유지 — Goal.md §3 표를 코드에 맞게 정정.
- `INVALIDATION_ZONE_APPROACHED` 부분청산 승격은 **기각**(premature_stop 7/8 이 이미 그 경계 안쪽에서
  발생 · 07-23~25 슬라이스가 wick 플래튼을 막으려 만든 것 · P3 는 P2 차단 게이트를 안 타서 같은 틱에
  팔고 사는 모순 repro). 대신 리스크-증가 차단 집합 편입은 ADD 레인 슬라이스로.
- 손실 −1R 초과 분해: 진입 drift 성분(1.09~1.37)이 전부, 수수료는 1% 스톱에서 정확히 0.100R 기계적 성분.
  "수수료 = 손실의 44%" 는 재현 안 됨(전 청산 26건 기준 21.7%, 스톱아웃 한정 6.8~8.2%).

### 2-3. 신호 공급 (opus 코더)
- `observe/models.candle_admission_bound` SSOT + `SymbolSnapshot.klines_received_times` — 확정봉 age 를
  캡처 시계가 아니라 admission bound 기준으로. 죽은 피드는 여전히 stale(bound 가 봉과 함께 전진).
  증명된 하한: stale 셀 1,318 중 652(49.5%)가 워터마크만으로 해제(나머지는 미기록 수신시각 의존 — 미확인).
- `risk/portfolio_reducer._absorbed_checkpoint` — 같은 리스크일 내 역행은 WARN(크기 명시)+단조 체크포인트,
  리스크일 교차 역행은 여전히 raise(`daily_start_equity` 재시드 축).
- `scenario/arbiter.py` — `heat_budget_unavailable:<producer reason>` 사유 보존(19건의 원인은 경계에서
  파괴돼 복구 불가 — 미확인, 앞으로는 자가진단).
- 격리 트리(HEAD+본 패치) 전체 스위트 **6,012 passed, 1 skipped**.

### 2-4. 데스크 (opus 코더 3)
- 렌더: 관찰탭 예열 TypeError 봉합(+예외 격리) · `clearPageTimers` · `whenVisible`(7s/1s/12s 타이머
  hidden 가드 + 복귀 즉시 갱신) · 성과 차트 호스트 재사용(재생성 0·줌 보존, 기간 전환만 재적합) ·
  `setIfChanged` 17곳 · priceLine Map diff · `fitCanvasDpr`. 정적 계약 64→77 green · 차트 하니스 44/44 ·
  vm 프로브 17/17 + 뮤테이션으로 실효 확인.
- API: `/api/trade` 포지션 `current_r/mfe_r/mae_r/sl_distance_*/tp1_distance_*`, `risk.all_time`·sizing
  키, `funnel`(오늘/전기간·단계별 unit), `/api/overview·briefing` `costs{fees_paid,funding_pnl,…}`,
  `/api/roster` `avg_net_r/payoff/expectancy_r`. None 은 항상 `*_reason` 동반. 계약 테스트 +12.
  발견: `conformance_trough` 는 MAE 가 아니라 outlook 정합도([-1,1]) — MAE 는 저널 favorable_r 최소값.

### 2-5. 진입 레인 05/06 (opus 코더)
- **E-1/E-4 사이징 좌표**: `evaluate_entry_intent` 의 geometry 진입가 = 밴드 far-edge(LONG max(ref, band.high) /
  SHORT min(ref, band.low)) ∨ 승인 시점 adverse top-of-book(`sizing_reference`, 단조 fail-closed 결합 — 어느 쪽도
  종전보다 완화 불가). 보호 스톱·수수료 바닥 게이트는 reference 기준 유지(adverse 좌표는 stop_fraction 이 더
  커 게이트를 완화시키지 않음 — quant 검산). `sizing_reference_unusable` deny. 실측 정정: 드리프트 지배 성분은
  "밴드 안 어디서 체결"이 아니라 reclaim 확장 영역(`confirmed_beyond_band` → stop ∓ 1.8×예산까지 허용)이
  허용한 시장 변위였고, 숏 기하에선 `reference == band.low` 라 E-1 은 no-op — E-4(호가 사이징)가 실효.
- **E-2 band_drift**: N회(다이얼 `entry.band_drift_max_holds` 기본 3 — 실측 hold streak 177·174·169틱이 TTL 전량
  점유, 3틱 캡이면 점유 틱 96.8% 해소) 연속 hold 후 EXPIRED 은퇴(터미널 — 셋업은 04 재materialize 로 살아남,
  "ARMED 로 되돌림" 표현은 REFUTE 로 정정). `opportunity_gate` 는 선언 영역 밖 READY intent 의 심볼 점유를
  해제(pending 후보 심볼만 조회). 06 `symbol_position_exists` 가 LEG1 backstop.
- **E-5/E-6 관측**: outbox 점유 기각 로그(상태 변화 시만) · fill 행에 `book_best_bid/ask` additive 컬럼(digest
  불변, 라이브 사본 마이그레이션 리허설 무손실) — `benchmark_price`(밴드 ref) → `reference_price`(사이징 좌표) →
  book top → 체결가 4점으로 슬리피지 성분 분해 가능.
- 37bps 판정: 시뮬 슬리피지(호가 walk + 1bp)가 아니라 영역 정의가 허용한 시장 변위 — 07 이슈 아님.

### 2-6. ADD 레인 08 (opus 코더 2 + A-6 검증)
- `_ladder_dip_hold_resume(candles, window)`: 봉 1개 AND → 윈도 OR(어느 봉이든 dip + 마지막 봉 방향 마감), 역방향
  이탈 마감 1개면 윈도 전체 무효. 다이얼 `manage.add_confirm_window_bars`(기본 3).
- secondary: pyramid 의 전방 활주로 `barrier_room_ok` 대신 `pullback_room_ok`(후방 지지/저항 존재) + REFUTE 반영
  근접 핀 `manage.secondary_max_chase_band_widths`(기본 1.0 — SECONDARY 는 rung 체결이 아니라 시장가라 dip 후
  달아난 가격 추격을 막는 장치).
- `INVALIDATION_ZONE_APPROACHED` 를 `_PYRAMID_BLOCK_SITUATIONS` 에 편입(ladder 는 rung 좌표 고정이라 통과).
- `add_lane_deferred_42i` 사유를 5개로 분리(cell_key None / 권한 None / side mismatch / add_band None / 수량 0).
- PYR-1 쿠션 캡을 pyramid proof(0.5R)·trail bar(0.2R) 두 bound 의 min 으로 — trail 이 무장된 순간부터 ADD 가 peak
  를 trail bar 아래로 못 내림(safety REFUTE S2-1).
- **A-6(블렌디드 스톱 R-재투영) 은 구현 후 전량 되돌림**: 라이브 ADD 거부 7건은 자기잠금이 아니라 증거금 소진
  오라벨(2-1 에서 봉합)이었고, 재투영은 물타기(버퍼 엄격)와 불타기(스톱 조임) 조건이 상호배타라 해석적 no-op
  (8,328 도달가능 조합 sweep: 버퍼 거부 ∧ 재투영 발화 = 0). 남은 진짜 결함 = 고레버리지 물타기에서 이진 거부
  대신 수량 상한으로 강등할 수 있다는 것 — 하드 안전선을 사이징 캡으로 바꾸는 정책급이라 대표님 판정.

### 2-7. 데스크 위젯·브리핑 (opus 코더)
- 포지션 표 16열(현재 R·MFE/MAE·SL/TP 거리·판정 수·먼지 배지) · 비용 축 4셀(자동매매·성과·브리핑) · 06 deny
  오늘/전기간 토글 + 사이징 결과 열 · 깔때기 카드(오늘/전기간, 단계별 unit 명시) · 전략 성적표 14열(승·패·평균
  net_R·손익비·기대값) · 브리핑 재배치(스트립 6슬롯 hero 1, 좌열 crypto-first, 우열 깔때기→봇 오늘 딥링크→성적
  →7일→비용→뉴스→접힌 달력, `<details>` 상태 보존). 실측 결함 봉합: 16열 표가 우측 열을 덮음 → `.xscroll`.
  정적 계약 80 green · 433/844/1360px 오버플로 0 · 스크린샷 `pipeline/results/desk_widgets_20260903_*.png`.

## 3. 검증 결과

| 채널 | 결과 |
|---|---|
| risk 스위트(lead 사이징) | 250 passed |
| 신호 공급 격리 트리(HEAD+패치) 전체 | 6,012 passed, 1 skipped |
| 진입 레인 risk+entry+app | 1,219 passed · execute 93 passed |
| 관리 manage+config | 1,803 passed · app 928 passed |
| REFUTE 반영 후 manage+entry+gate+tuning 표적 | 전부 green(exit 0) |
| 데스크·최상위 `tests/` (.venv-win) | 전부 green(1 skip) · 정적 계약 80 · 차트 하니스 44/44 |
| safety-auditor REFUTE | S0 0 · S1 0 · S2 accepted 2(쿠션 캡·secondary 근접 핀 — 반영) · S3 6(반영) |
| quant-reviewer REFUTE | S0 0 · S1 0 · S2 accepted 5(deny=레그 사망 전제·per-position netting·drift 상한 근거·EXPIRED 문구·워터마크 5번째 mutator — 앞 4개 반영, 5번째 이월) · 수식/부호/div0 결함 0 |
| 로컬 deepseek-r1 14b(모델-독립) | 구체 findings 0(일반론만) |
| `/deep-review order-path` 하니스 | **미실행** — 2회 시도 모두 8 에이전트 전부 API 529 Overloaded(결과 0, 뮤테이션 0, 트리 무변경 확인). 재기동 승인 전 재실행 권고 |
| 전체 `tests/auto_trade` 회귀 | 1차: 실패 1건(`infra/test_shadow_account_ledger` drift 계측 — E-1 로 approval 좌표가 밴드 far-edge 가 되어 픽스처 하드코딩 100.0 이 낡음 → 좌표를 approval 에서 유도하도록 테스트 정정) → 2차: §3-b |
| prompt_drift_audit | PASS |

### 3-b. 최종 회귀 (전 코더 병합 + REFUTE 반영 후)
```
$ PYTHONPATH=00_auto_trade/src python -m pytest tests/auto_trade -p no:cacheprovider -o addopts="" -q
6092 passed, 1 skipped in 453.27s (0:07:33)
```
워킹트리 = 코어 28파일 + 데스크 4파일 + 테스트/문서 등 69파일(+5,644/−524), 미추적 = 세션 결과 1 + 스크린샷 3.
봇 기동/정지/재기동 0회 · DB 쓰기 0 · 실주문 코드 0. 커밋은 대표님 판정 후.


## 4. 남은 위험 · 대표님 판정 사항
1. **모든 변경은 재기동 전까지 무효** — 재기동 = runtime 시작 = 대표님 승인.
2. **공격 티어 다이얼**(`style_base_r` 0.02~0.05 · `max_total_margin_fraction` 1.0 · `max_leverage` 20 ·
   `target_notional_fraction` 2.0) 과 **`max_daily_loss_fraction`**(현 5% = R 5% 티어에서 1연패 트립) 은
   자본 소유자 결정 — 제안값은 사이징 감사 티어 A/B/C 표 참조. 내가 못 정하는 이유 = 손실 허용도.
3. venue bracket 이 플랫 MMR 1단(≈50k USDT 초과 시 과소평가) — 총 명목가 10x 이상으로 가기 전 per-tier
   bracket 배선 필요(S1 선행).
4. watch 레인의 reducer 가드 밖 시계 읽기(`app/ticks.py`·`opportunity_gate.py`) — 증상은 흡수했으나 순서
   결함 자체는 미수정.
5. 셀 졸업 n_eff≥100 이 현 속도로 셀당 ≈7개월 — coarse 셀 재정의 + 빈도 회복 병행 필요(미착수).
6. maker/passive 실행(전 무기 AGGRESSIVE_REQUIRED, 진입 슬리피지 평균 10.5bps vs 모델 1bps)·depth-aware
   분할 — 07/05 슬라이스 미착수.

## 5. 2차 슬라이스 (09-04 00:5x KST~) — 대표님 지적 "밤(미장)에 활발한데 왜 낮에만 매매하나" 법의학

재기동 후 뉴욕 세션(00:07~00:38 KST) 스캔 42회 전부 `cand=1 abstain=227` 을 "한밤이라 조용" 이라 오독한 것을
대표님이 교정 → 세션 공급 법의학(opus, read-only, 24h 8,813 스냅샷·6심볼).

| 사실 | 실측 |
|---|---|
| regime | `transition` **8,813/8,813(100%)** — Hurst 밴드 [0.4241,0.5759](i.i.d. 귀무 ±1.645σ)가 실측 1h Hurst 0.472~0.544 를 전부 덮어 항상 중립, 합의 규칙 "불일치→transition" 이 ADX 판정(65.2%)을 전량 폐기 |
| 사망 무기 | TREND 전용 A_pullback·BM1·C2 + RANGE 전용 L4·RF1 = 5종 24h `regime_not_allowed`(=로그의 60 = 5×6×2) |
| +4.1% 램프(20~01 KST) | 진입 1건(균일 기대 5.99). 시나리오 5건 전부 B_breakout_day LONG(방향 5/5 정답), 전부 `breakout_retest` 대기 미발화 — 트리거가 "15m 봉 저가가 밴드 상단 되돌림" 하나뿐 |
| `missing_required_evidence` | 데이터 부재 아님 = 탐지기 미발화(no_usable_detection 과 항상 동반). 15m stale 952건은 17무기×56 균등 = 프레임 사건이 evaluator all-or-nothing 으로 무기고 전체에 증폭 |
| 세션 인지 | 코드에 없음(`observe/us_session.py` 소비자 0). 낮/밤 편중은 세션 무지가 아니라 위 두 결함의 그림자. n=22 라 낮/밤 차이 자체는 통계 미확립 |
| 관측 공백 | 01:27~06:47 KST(뉴욕 오후) 봇 정지 — 새 코드로 맞는 첫 온전한 미국 세션 = 09-04 밤 |

착수 = 코더 3(regime 합의·Hurst 실측 밴드 + 백필 측정 / 돌파 무기 종가-수용 진입 경로 + 리테스트 전용 클래스 전수 /
기권 계측 정직화·요구조건 실패 증폭 봉합·시계 스큐). OpenCode 무료 모델(nemotron-3-ultra·big-pickle) 검수 병행 —
nemotron 1차: S1 2건은 의도된 기본값 변경(rejected), S2 1건 accepted(`sizing_reference_unusable` 주석 정정).

### 5-a. OpenCode 무료 모델 검수 결과(모델-독립 채널, 대표님 지시)
| 런 | 결과 |
|---|---|
| nemotron-3-ultra-free × risk/entry diff (2회) | S1 2건 = "기본값 byte-identical" 불변식을 검수 프롬프트에 과하게 적은 탓 — 먼지 하한 0.25·band_drift 3 은 의도된 기본 거동 변경(rejected) · **accepted**: `sizing_reference_unusable` 주석 오류(정정) · `band_drift_max_holds` 가 bool True 를 1 로 통과(정정) · rejected: READY 이탈 후 복귀 streak 우회(outbox 터미널), crossing_price 불일치(Optional·의도), drift 1.8R 현금 상한 변경 주장(수량 재유도로 불변 — quant 증명), RESTING 이 streak 리셋(maker 체결 대기는 정당 점유) · **latent 기록**: 게이트(mid)·진입 레인(crossing_price) 영역 판정 비대칭으로 같은 심볼 READY intent 2건 가능 — 06 예약 dedup 이 backstop(safety S2-3 과 동일 축) |
| big-pickle × manage diff | S1 2건 = 같은 불변식 오해(rejected) · **accepted**: 쿠션 캡 주석 "두 bound 의 min" → 실코드는 governing bar 1개 선택(기능 동치, 문구 정정) · could_not_break: 스톱 후퇴·킬 우회·NaN/0폭 밴드·윈도 off-by-one·시그니처 호출부 전수 |

### 5-b. 2차 슬라이스 수술 결과 (09-04 새벽, 코더 3 — 보고 전 중단됐으나 편집·표적 테스트는 완료, lead 가 diff 직접 검수)
- **regime 합의 교정**(`observe/conditions.py`): 축 판정을 trend/range(결정적)·neutral(밴드 안)·abstain(계산불가) 4상태로 분리, **중립·기권 축은 반대표가 아니라 기권** — 결정적 축 1개면 그 라벨, 둘 결정적·불일치면 transition, 둘 다 계산불가면 UNKNOWN. Hurst 롤링 분위수 밴드는 **측정 후 의도적 미채택**(실측 24h 9,335행 Hurst 0.469~0.544, 심볼 분산 0.008~0.013 = 추정 오차 0.046 의 1/3.5~1/6 → 어떤 밴드도 신호/노이즈 분리 불가; 분위수 밴드의 ADX 일치율이 창 길이에 따라 43.9%↔59.3% 로 뒤집힘 = 피팅 아티팩트). 진짜 결함은 "침묵 축을 반대표로 셈" 하나. evidence 라인에 `adx_axis=`/`hurst_axis=` 추가(감사 가능).
- **B_breakout_day 수용(acceptance) 진입**(`weapons/B_breakout_day/*`): 마지막 확정 15m 봉 종가가 레벨 너머이고 진입→무효화 거리 ≤ 1.5 ATR(기존 A6 `atr_sl_mult` 재사용 — 구조적 결격, 점수 아님)이면 밴드 = [레벨, 종가+0.25 ATR], 트리거 = mark-inside(대기 900s = 15m 1봉, 다음 봉이 닫히면 새 종가로 재-materialize). 아니면 종전 리테스트 경로(byte-identical). 두 레그 대안은 06 `symbol_position_exists`/LEG2 규칙과 충돌해 기각 — 근단이 레벨인 단일 밴드로 "먼저 닿는 쪽" 표현. 리테스트는 탐지 단계에서 이미 요구돼 05 에서 이중 계수였음을 실코드로 확정.
- **기권 계측 정직화**(`learn/scan_disposition.py` v2·`app/scan.py`·`strategy/confluence.py`·`evaluator.py`): 대표 사유 = 알파벳 → 인과 순위(consequence 코드 `missing_required_evidence`/`no_usable_detection` 은 항상 후순위; 24h 349,638 셀관측 중 26% 가 regime 차단인데 전부 "no evidence" 로 오라벨돼 있었음), 요구조건 실패 시 `evidence_gathered=False` 로 정직 기록(탐지기 미실행을 "증거 없음" 으로 꾸미지 않음), `reason_hours()` 시간대 뷰(기존 행의 pro-rata 읽기 — 새 테이블·writer 0). evaluator all-or-nothing 은 탐지기 입력 의존 선언이 없어 fail-closed 유지(보고).
- REFUTE 반영: `sizing_reference_unusable` 주석 · `band_drift_max_holds` bool 거부(+테스트) · 쿠션 캡 주석.
- **전체 회귀: 6,122 passed, 1 skipped (494.95s)**. 재기동 전 무효 — 승인 대기.
