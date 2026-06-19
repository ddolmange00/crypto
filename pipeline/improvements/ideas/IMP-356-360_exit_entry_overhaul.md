# IMP-356~360 — 익절 확보 + 큰 손절 회피 (진입·청산·라이프사이클 개편) 설계서

> 상태: **구현 준비 완료 (설계 확정, 미구현)**. 주인님 지시 "구현할 수 있게 준비만" (2026-06-05).
> 토론: Claude(메인) ↔ Codex(gpt-5.5, xhigh) 2라운드 + Claude 실코드 검증.
> 영역: signal/gate/sizing/exit/risk = **codex_required**. 단일 IMP = 단일 플래그. observe→enforce 2단.
> ⚠️ 모든 숫자 임계값은 **placeholder(데이터 결정)** — 0-A 추측 박기 금지. paper/mainnet-price 분포로 채운다.

---

## 0. 배경 — 왜 (데이터 근거)

메인넷-가격 PaperBroker(IMP-353) 전환 후 정직한 net-R 누적 중. **paper 청산 4건 전부 TIME_STOP**:

| 심볼 | style | engine | MFE(최대이익) | MAE | 최종 R | 청산 |
|---|---|---|---|---|---|---|
| BTC | scalp | Scalp1m | +0.29% | −0.83% | 0.05R | TIME_STOP |
| BTC | scalp | Scalp1mAlma | +0.20% | 0.0% | 0.06R | TIME_STOP |
| ETH | swing | Day15m | +0.41% | −0.57% | 0.14R | TIME_STOP |
| ETH | swing | Day15m | +0.57% | −1.06% | −0.39R | TIME_STOP |

- SL폭 ~1.7% → 최대 MFE(+0.57%)도 ≈0.33R. 동적 SL 트리거(Pre-TP trail +0.5R, BE +1.0R, Chandelier TP1~1R) **전부 미도달** → 동적 SL 발화 0건.
- scenario=`RANGE_LOW_VOL`. 저변동에서 ±0 근처 60분 TIME_STOP → 왕복 수수료(~0.08% notional, 5x면 마진대비 0.4%)만 까먹는 **fee-drag**.
- 동적 SL/proof-확장(IMP-289) 구조·게이트는 **정상** — 문제는 "발화 기회"가 안 오는 것 + "큰 손절은 그대로 노출".

### 핵심 진단 (Codex + Claude 실코드 검증 완료)

1. **저변동 진입을 막지 않음** — `engine/observe/analysis/volatility.py:49-52`: percentile<25 → `zone="quiet"`, sltp_mult=0.85, **`block=False`**. `engine/observe/analysis/confluence.py:126-127`: quiet → **`score += 3`**. 즉 저변동을 막기는커녕 점수 가산 + SL/TP 거리만 압축. **fee-drag 근본 = 진입 단계.** ✅ 실코드 확인.
2. **큰 손절 회피 장치가 "이익 난 후"에만 작동** — BE(1.0R)/pre-TP trail(0.5R)/Chandelier(TP1)는 MFE가 트리거에 닿아야 발화. MFE 0.33R이면 전부 대기 → 원래(먼) SL 또는 TIME_STOP까지 노출.
3. **익절 확보 계층(pre-TP)이 trend 전제** — 0.5R/1.0R 트리거는 추세장엔 맞지만 quiet/range엔 너무 늦음. "MFE 도달 후 되돌림 시 익절"(giveback capture) 부재.
4. **관측 데이터 갭** — `engine/learn/review/trade_logger.py:260` `if symbol not in MAJOR_ALT_QUALITY_SYMBOLS: return` → **BTC는 volatility_zone 미기록**. time-bucketed favorable_r 궤적(언제 +R 닿고 얼마 되돌렸나)도 없음. ✅ 실코드 확인.

> 결론: "진입 자체가 문제일 가능성이 가장 크다"(Codex). 청산만 손봐선 부족하고, **진입 게이트 + swing 리스크 단계화 + giveback 익절 + 저품질 조기컷**의 4갈래 + 선행 관측 인프라.

---

## 1. IMP 분해 (단일 플래그 단위, 우선순위 순)

### IMP-356 — MFE-path 관측 인프라 (★선행 필수)
- **목적**: enforce 임계(MFE_R 분포·도달률·giveback)를 데이터로 결정하기 위한 기록 보강. 차단/청산 행동 **없음** — 순수 관측.
- **플래그**: `CRYPTO_MFE_PATH_OBSERVER_ENABLED` (default ON — 관측은 무해).
- **보강 2가지**:
  1. **BTC volatility_zone 기록** — `trade_logger.py:250-261` `volatility_atr_pct`/`volatility_zone`를 `MAJOR_ALT_QUALITY_SYMBOLS` 게이트 **위로** 올려 전 심볼 저장(major-alt 전용 quality 필드는 그 아래 유지).
  2. **time-bucketed favorable_r 궤적** — `position_monitor.py:271-304` 근처(mark update + `_fav_r` 계산 직후) bucketed observer 기록. 필드: `symbol, signal_engine, trade_style, side, hold_minutes, max_hold, age_fraction, current_r, current_pnl_pct, mfe_pct, mae_pct, mfe_r, mae_r, tp1_hit, time_stop_due, volatility_zone, regime_cell`. 기록처: 신규 JSONL(`reports/mfe_path.jsonl`) 또는 trade_journal 확장.
- **분석 스크립트**: engine×style×regime×volatility_zone 별 `MFE_R` P25/P50, `+0.25/+0.33/+0.5/+1.0R` 도달률, roundtrip cost-R 대비 여유, giveback 분포 → 나머지 IMP 임계의 SSOT.
- **회귀 위험**: 낮음(기록만). 단 JSONL I/O 빈도 — 5초 monitor 매 틱 기록은 과다 → age bucket 전환 시 또는 N초 throttle.
- **OFF no-op**: observer 미호출.

### IMP-357 — Low-vol Entry Sufficiency Gate (★1순위 enforce 후보)
- **목적**: "이 구간이 거래비용 대비 충분히 움직일 것인가"를 진입 전단에서 직접 판정 → 저변동 fee-drag 차단.
- **플래그**: `CRYPTO_LOW_VOL_ENTRY_SUFFICIENCY_ENABLED` + `..._MODE=observe|enforce`.
- **삽입 위치**: `engine/execute/execution/executor.py` — structural_stop/stop_floor 산정 **이후**, fee_edge_gate **이전** (최종 SL/TP geometry 반영된 뒤). *(구현 착수 시 정밀 라인 재확인 — Codex 추정 ~558-586.)*
- **구조(지금 가능)**: snapshot volatility_zone + engine + style + regime + entry-SL risk + TP1_R + cost를 입력으로 `pass / block / size_down / observe_only` 결정 함수 골격.
- **임계(데이터)**: cell별 expected MFE_R(P50/P25) vs roundtrip cost-R 비교 기준, quiet/range action 매핑 → IMP-356 분포로 채움. 측정 전엔 observe.
- **회귀 위험**: 과도 block → 표본 감소·엔진 학습 저해. observe 선행 필수.
- **OFF no-op**: helper 미호출 또는 `PASS, size_mult=1.0` (combined_mult 무영향).

### IMP-358 — Swing Proof-Before-Risk Lifecycle (★큰 손절 회피 직접)
- **목적**: A/A+가 swing으로 resolve돼도 **입증(proof) 전에는 큰 swing 리스크를 전부 허용하지 않음** — day lifecycle + probe risk budget으로 시작, 입증 후 swing 확장.
- **플래그**: `CRYPTO_SWING_PROOF_LIFECYCLE_ENABLED` + `..._MODE=observe|enforce`.
- **삽입 위치**: 진입 risk = `executor.py` style resolve(`grade_resolves_to_style()`) 직후 size factor를 combined_mult에 곱함 *(Codex 추정 ~642-709, 착수 시 재확인)*. hold lifecycle은 **기존 `triple_barrier.py:177-203` proof 확장 경로 재사용**.
- **구조(지금 가능)**: proof 전 lifecycle=day(짧은 hold) + size factor<1 적용. proof 후 기존 swing 확장(이미 구현됨).
- **임계(데이터)**: proof 전 size factor, 대상 엔진, proof 기준(기존 `CRYPTO_TB_PROOF_R` 0.5R) → proof 후 continuation 확률(MFE_R/MAE_R after proof)로 결정.
- **회귀 위험**: Kelly/damper/grade sizing과 **중복 축소** → 과소 포지션. size factor 합성 순서 명시 필요.
- **OFF no-op**: `swing_proof_factor=1.0` + 기존 `CRYPTO_TB_EXTEND_ON_PROOF` 그대로.

### IMP-359 — Pre-TP MFE Giveback Capture (★익절 확보 직접)
- **목적**: TP1 도달 전이라도 MFE가 일정 R 도달 후 **되돌림** 시 SL을 fee-aware micro-profit/축소리스크 위치로 ratchet → "익절을 확실히 챙김".
- **★주인님 지적 케이스 (2026-06-05, [[feedback_promote_preserve_scalp_profit]])**: aggressive 모드에서 **scalp→swing 승격**이 (a) `style_manager.py:139` 가 가까운 스캘핑 TP1 을 SWING TP1(1.5R)로 **재계산해 삭제** + (b) BE-R(`CRYPTO_BREAKEVEN_R_ENABLED=1`, 1.0R)이 SL 을 본절로 당김 → 반등(역행) 시 스캘핑이었다면 TP1 에서 먹었을 확실 이익을 못 먹고 본절(+버퍼)로 빠짐. XRP 실증(승격됨·tp1_hit=false·SL +0.35%·TP1 −3%). **해결**: 승격 시 (옵션 A) SL 을 본절 아닌 스캘핑 TP1 기반 확보이익 위치로, 또는 (옵션 B, 권장) 원래 스캘핑 TP1 **보존**해 그 지점 부분익절 후 잔량 스윙. → giveback capture 의 promote 변형. 임계=mfe_path giveback 분포(추측 금지).
- **플래그**: `CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED` + `..._MODE=observe|enforce`.
- **삽입 위치**: `position_monitor.py` — 기존 `pre_tp_profit_trail` **이후**, SL 체크 **직전** (ratchet-only면 최소 침습) *(Codex 추정 ~413-432, 착수 시 재확인)*. partial/full close까지 허용하면 SL 블록 이후로.
- **구조(지금 가능)**: MFE_R 추적(IMP-356 observer 재사용) + giveback 발생 시 `set_stop_loss` no-retreat ratchet (기존 `base.py:223-280` lock 활용).
- **임계(데이터)**: trigger MFE_R, giveback_R/fraction, min net-profit-after-fee → engine×regime giveback 분포로 결정. quiet/range는 trend보다 낮은 trigger 필요(별도 layer).
- **회귀 위험**: 너무 낮은 trigger → 수수료 증가 + winner 조기 절단. observer 후 observe→enforce.
- **OFF no-op**: 기존 `CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED`만 작동, 신규 helper no-op.

### IMP-360 — Adverse Progress / Time-Decay Cut (★보수적, 마지막)
- **목적**: 일정 시간 경과 + favorable progress 없음 + MAE 확대 시 원래 SL/TIME_STOP까지 안 기다리고 조기 축소/청산 → 큰 손절·fee-drag 단축.
- **플래그**: `CRYPTO_ADVERSE_TIME_DECAY_CUT_ENABLED` + `..._MODE=observe|enforce`.
- **삽입 위치**: `position_monitor.py:432-491` 구간 — 기존 **SL 블록 처리 후**(SL attribution 보존), TP2 reanchor 전. *(착수 시 재확인.)*
- **구조(지금 가능)**: `hold_minutes/time_stop_max_hold/current_r/MFE/MAE/engine/style/regime` 입력 → "회복 가능성 낮은 지연 손실" 관측/차단 함수.
- **임계(데이터)**: age bucket(25/50/75%)별 current_R·MAE_R·이후 회복률·net_R → enforce는 회복률 낮은 cell부터.
- **회귀 위험**: 느리게 출발하는 정상 swing 조기 절단 — **가장 위험**. 반드시 observe 충분 후.
- **OFF no-op**: helper `NO_ACTION`, SL/TP/TIME_STOP 순서 불변.

---

## 2. 의존성 · 순서

```
IMP-356 (관측 인프라, default ON)
   │  paper/mainnet-price 표본 누적 (per-engine n≥30~50, Phase board 기준)
   ▼
분석 스크립트: engine×style×regime×vol_zone 별 MFE_R 분포·도달률·giveback·회복률
   │  ← 이게 357~360 임계의 SSOT
   ├─► IMP-357 (low-vol gate)      observe → enforce
   ├─► IMP-358 (swing proof)       observe → enforce
   ├─► IMP-359 (giveback capture)  observe → enforce
   └─► IMP-360 (time-decay cut)    observe → enforce  (가장 마지막·보수적)
```

**구조 코드(observe 포함)는 356 직후 357~360 순서로 먼저 넣을 수 있다** — 차단/청산은 안 하고 would-action만 기록. enforce 승격은 cell별 N건 관측 후.

---

## 3. observe → enforce 2단

- 플래그 패턴: `CRYPTO_<IMP>_ENABLED=1` + `CRYPTO_<IMP>_MODE=observe|enforce`.
- **observe**: 차단/청산/사이징 변경 **없이** would-action만 기록.
  - 진입 IMP(357/358): `journal.append_event()` would_action + 기존 `_log_blocked_shadow_opportunity()`(executor) 경로 재사용.
  - 청산 IMP(359/360): `_record_response(... executed=False)` (이미 `executed` 인자 존재, position_monitor).
- **enforce**: cell별 N건(per-engine n≥30~50) 관측 + 분포가 "이 행동이 net-R 개선"을 보일 때만 승격.

---

## 4. "진입마다 다르게" 차등 매트릭스 (행동만 확정, 숫자=데이터)

regime = 학습 regime(trend/range) + volatility quiet overlay. 셀=현재 코드로 표현 가능한 행동.

| Engine | Trend | Range | Quiet |
|---|---|---|---|
| **Scalp1m** (2분, volume gate 有) | execute, size normal | observe→size_down; MFE_R P50<cost면 shadow | block/shadow; volume expansion cohort MFE_R 상위만 허용 |
| **Scalp3m** (BB mean-rev, volume gate 無) | size_down/shadow (추세 추종 아님) | execute; band→mid expected move > cost일 때 | block/tiny size_down |
| **Day5m** (Supertrend flip+vol 1.2x) | lifecycle=day, proof 전 native hold | shadow/size_down | block/shadow (TIME_STOP fee-drag 후보) |
| **Day15m** (1h trend+15m pullback) | lifecycle=day→proof 후 swing | shadow/size_down, **swing 금지** | **block/shadow 1순위** (이번 fee-drag 핵심) |
| **TrendPullback/Breakdown** | high confluence면 swing(proof 전 risk 제한) | block/shadow | compression breakout 증거 없으면 block |
| **MTF Swing** (4h/1h 정렬) | execute 후보 | shadow | compression breakout observe만 |

임계 결정 방식: block/shadow=cell별 MFE_R P50/P25 vs roundtrip cost-R · size_down=r_multiple_net 기대값+MAE_R 상위손실분위 · lifecycle=proof 전후 continuation · trail/giveback=MFE_R peak 후 giveback_R 분포 + net_R 개선.

---

## 5. 우선순위 (Codex 추천 + Claude 동의)

1. **IMP-356 관측 인프라** — 모든 임계의 선행. default ON, 무해. **가장 먼저.**
2. **IMP-357 low-vol entry gate** — fee-drag 근본(진입). 구현 리스크 낮음(observe 무영향, enforce도 신규 진입만). **첫 enforce 후보.**
3. **IMP-358 swing proof-before-risk** — 큰 손절 달러 리스크 직접 감축. 기존 proof 구조 재사용.
4. **IMP-359 giveback capture** — "익절 확보" 직접. winner 절단 위험 → observer 후.
5. **IMP-360 time-decay cut** — 유효하나 정상 swing 조기절단 위험 최대 → 마지막, 회복률 낮은 cell부터.

---

## 6. 검증 방법 (공통)

- `python3 -m pytest tests/ -q` 전체 PASS + 각 IMP observe/enforce ON/OFF 단위 테스트.
- codex_required → 구현 완료 전 `/codex-review`|`/codex-quant`|`/codex-safety` 1회, **S0/S1=0 게이트**.
- 임계 확정 전 enforce 금지(observe 표본 게이트). 백테는 스윙/고TF만, 분/스캘프는 paper 관측([[feedback_backtest_vs_testnet]]).
- 실거래 차단 정책(§2) 불가침.

---

## 부록 — 검증된 file:line (착수 시 재확인 대상은 *표기)

- `volatility.py:49-52` quiet block=False + sltp 0.85 ✅
- `confluence.py:126-127` quiet score +3 ✅
- `trade_logger.py:260` `if symbol not in MAJOR_ALT_QUALITY_SYMBOLS: return` (BTC volatility_zone 누락) ✅
- `triple_barrier.py:177-203` proof 확장 경로 (IMP-358 재사용) ✅
- `base.py:223-280` set_stop_loss no-retreat lock (IMP-359 활용) ✅
- executor.py 진입 전단(357)·sizing(358) 삽입 라인 *Codex 추정, 착수 시 정밀 확인*
- position_monitor.py 413-432(359)·432-491(360) 삽입 라인 *착수 시 재확인*

관련 메모리: [[feedback_high_return]] [[feedback_steady_returns]] [[feedback_trading_as_math]] [[feedback_backtest_vs_testnet]] [[project_open_path_trade_style_scalp]]

---

## 7. 후속 — post-exit drift 재현 인프라 (2026-06-06, IMP-360 enforce 근거)

### 완료 (이번 세션)
- **post-exit drift fetch 25h 캡 결함 수정** — `scripts/analyze_early_exit.py` `_postexit_drift` 가
  `get_candles(limit=1500)`(최근 25h)만 받아 25h 이전 청산 **158/175건(90%) join=0** 누락이던 것을,
  청산별 `[ts, ts+120min]` historical 1m kline 윈도우 fetch 로 교정. **join 17→175(전건)**.
  - 신규 `engine/observe/scanner/binance_live_client.get_klines_range(sym, interval, start_time, end_time, limit)`
    — startTime/endTime(epoch ms) 기반. **None=네트워크/HTTP 실패, []=빈 range** 구분(조용한 skip 제거).
  - `_compute_drift`(pure fn) 분리 + fetch_stats 버킷 명시 출력(fetch_failed/empty_range/no_post_window/
    incomplete_recent/incomplete_horizon_drops/skipped_parse).
  - **Codex high 적대검증**: 방향/부호·None/[] 계약·limit=125·실거래무변경 = rejected(버그0).
    accepted S1(최근 청산 partial-window 편향) → **now 게이팅으로 미경과 horizon 제외**(해소).
    S2(1m 경계 해상도)·S3(drift=gross·fee미차감) → docstring/출력 공시 후 defer.
  - 신규 단위 테스트 4 + 전체 회귀 exit0.
- **대시보드 표본 누적 추적** — `engine/infra/ops/crypto_dashboard_state.py` REVIEW_TRIGGERS(IMP-372)에
  `postexit_drift_enforce` 트리거 추가(metric=`exit_reason_closed`, TIME_STOP n≥30).
  `_exit_reason_counts`(네트워크 불필요, hot path 안전) 배선. **현재 TIME_STOP=55 → ready=True(100%)**.
  → 대시보드 '검토 대기열'에서 enforce 결정 타이밍을 표본 누적으로 자동 알림.

### 측정값 (전 venue 풀, 실 Binance 메인넷 1m 캔들 — venue 무관 유효)
| exit_reason | n | 15m | 30m | 60m | 120m | (gross favorable drift% p50) |
|---|---|---|---|---|---|---|
| TIME_STOP | 55 | +0.28 | +0.38 | +0.60 | +0.83 | RUNNER 연장 핵심 |
| TRAILING_SL_HIT | 41 | +0.28 | +0.36 | +0.53 | +0.88 | 트레일 조기절단 |
| HARD_SL_HIT | 51 | +0.14 | +0.17 | +0.26 | +0.39 | — |

### 후속 phase (대기 — enforce 결정)
1. **IMP-360 시간제한 연장(RUNNER) enforce 판정** — TIME_STOP drift 120m=+0.83% gross >
   왕복 수수료 0.08% notional(§0 line 22) → **gross 여유는 충분**. ⚠️ 단 drift 는 "더 들었으면 best
   favorable" **상한**이지 실현 보장 아님 — 실제 캡처는 trailing/TP 도달 여부에 의존. 따라서 enforce 전
   **IMP-359/360 observe 표본(실제 capture_ratio)** 으로 "연장 시 net 이익 증가"를 교차 검증해야 함
   (drift 단독으로 enforce 금지). 추측 박기 금지(0-A).
2. **(선택) post-exit drift 주기 캐시** — 현재 분석은 175×kline fetch(~35s) on-demand. 대시보드는
   경량 카운트(표본 n)만 노출. drift 수치 자체를 대시보드/주기 캐시로 통합할지는 필요 시 별도 IMP.
