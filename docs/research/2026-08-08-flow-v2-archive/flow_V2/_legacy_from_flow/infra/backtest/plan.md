# infra/backtest — 백테스트 인프라 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #22 leaf 완료(2026-06-22) — **22/22 캠페인 완주**. engine 미러 = `engine/infra/backtest/` (2956 LOC, 11 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — lookahead 코어 안전(검증). ⭐S0-class 1건(forming-bar, 양 렌즈 합의) 수정 + 낙관가정 정직 문서화. S1 다수 backlog.**

---

## 1. 목적

**전략·파라미터를 과거 데이터로 검증하는 lookahead-free event-loop.** review_priority(§6 학습루프 피드: param_optimizer→engine_params_store→live·shadow_preset_runtime·small_alt_promotion). 핵심:
1. **BacktestSimulator** — bar-by-bar event loop, 매 bar 의 *그 시점 확정 데이터*로 스냅샷 구성→엔진 평가→포지션 SL/TP intrabar 체결.
2. **data/enriched/us_indices loader** — Binance klines + OI/LSR/funding + US 지수를 point-in-time(at_or_before)으로 로드.
3. **param_optimizer** — grid × 70/30 walk-forward holdout 파라미터 교정.
4. **metrics/report** — PF/Sharpe/MDD/WR/R-multiple(net-R) 산출·보고.

**불변**: per-bar lookahead 0(닫힌-바·at_or_before·forming drop)·net-R(fee 양쪽)·OOS holdout. **caveat**: 낙관 모델링 가정(intrabar TP-first·exact fill·fee 0.04%·slippage 0) → 스윙/고TF *상대비교* 전용, 절대수익 신뢰 금지.

---

## 2. 구조도 (11 파일, 2956 LOC)

```
engine/infra/backtest/
├── simulator.py            (1160)  ★ 코어 event loop(zero lookahead) — 스냅샷 구성·intrabar SL/TP 체결·net-R
├── enriched_data_loader.py  (416)  OI/LSR/funding 히스토리 + EnrichedSeries.at_or_before(future 배제)
├── engine_presets.py        (344)  엔진 preset 메타(ops 와 공유 SSOT)
├── param_optimizer.py       (320)  grid × 70/30 walk-forward holdout → engine_params_store
├── data_loader.py           (233)  Binance klines JSONL 캐시 + _drop_forming_tail(#22 IMP-250 parity)
├── metrics.py               (151)  PF/Sharpe/MDD/WR/R-multiple(net, fee 양쪽)
├── report.py                (138)  stdout 보고서 포맷
├── fomc_schedule.py          (71)  FOMC stand-down 윈도우 재현
├── replay.py                 (62)  리플레이 헬퍼
├── us_indices_loader.py      (55)  US 일지수 point-in-time(21:00 UTC 종가 게이트)
└── __init__.py                (6)
```

---

## 3. 핵심 알고리즘

### 3.1 BacktestSimulator — lookahead-free event loop
`run(config)` → `for i in range(_WARMUP_BARS, total_bars)`: ① `_build_snapshot(i)` = primary `[:i+1]`(자신 close 까지) + HTF 닫힌-바(`open+tf_duration<=current_ts`) + enriched `at_or_before` ② 엔진 평가→신호 ③ risk gate→진입(신호가 체결) ④ open 포지션 intrabar SL/TP 체결(캔들 high/low). net-R = `(pnl − entry_fee − exit_fee)/initial_risk`.

### 3.2 forming-bar drop (#22 IMP-250 parity)
data_loader 가 `end_ms=now` 로 klines 수신 시 마지막 봉이 forming(미마감)일 수 있음 → `_drop_forming_tail`: `last_open+interval>now → drop`. cache-hit·download 양 경로 적용(저장 前 drop). 라이브 scanner(IMP-250)와 동일 거동 → 비확정 종가 lookahead·parity 위반 차단.

### 3.3 param_optimizer — walk-forward holdout
grid value 별 backtest → `_split_by_time` 70/30(시간순) → train_metric 으로 best 선택 → engine_params_store. (caveat: 고정 holdout 다중평가 = deflated-Sharpe/WFE 미적용, 과적합 보정 backlog.)

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa backtest lookahead/overfit/WFA SOTA(Nexural: deflated-Sharpe·WFE≥50%) → research.md.
- [x] ② 구조매핑 — 11파일 simulator/loader/optimizer/metrics 역할(본 §2).
- [x] ③ 정밀감사 — backtester 1렌즈(data/metrics/optimizer REFUTE) + 리드 read(simulator).
- [x] ④ 검수 — **Codex xhigh /codex-quant(simulator 2번째 렌즈)**: per-bar lookahead CONFIRM 안전·forming-bar REFUTE→S0·intrabar TP-first REFUTE→S1·진입 exact fill REFUTE→S1.
- [x] ⑤ 보완 2건 — forming-bar drop(IMP-250 parity) + simulator docstring 정직 caveat(낙관가정 공개).
- [x] ⑥ 재검수 — pytest 111(backtest 광역, forming-tail 회귀 포함) PASS + import OK.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #22.

---

## 5. 감사보고서 (S0~S3)

**결론: lookahead 코어 안전**(닫힌-바·at_or_before·US 21:00 게이트 = Codex+backtester 합의). ⭐**S0-class 1건(forming-bar) 수정** + S1 다수 문서화/backlog. fee/R = net-R(검증).

### ⭐ S0-class — forming-bar (양 렌즈 합의, 수정 완료)
backtester(S0-A)+Codex(S0) 독립 합의: data_loader 가 forming 마지막 봉을 확정봉처럼 소비(라이브 IMP-250 drop 누락=parity 위반). 1-bar magnitude 이나 lookahead class + 학습루프 피드라 수정(`_drop_forming_tail`, 라이브 parity).

### ⭐ 정직 caveat 문서화 (낙관 가정 공개)
intrabar TP-first·exact fill·fee 0.04%·slippage 0·Sharpe √252·multiple-testing = 낙관 편향. 핵심 모델 가정을 silent 변경(전 결과 변동)하지 않고 docstring 에 *공개* → 백테 수치를 ground-truth 오인 방지(SOTA "4.2 Sharpe→0.3 live").

### backlog (S1, defer — 신중)
- ⭐deflated-Sharpe/WFE 채택 게이트(param_optimizer 과적합, §6 Codex sign-off) · Sharpe TF-aware annualization · fee VIP 파라미터+slippage 모델 · intrabar 보수 SL-first 옵션.
- safety hook data_loader:26 klines warning = **false-positive**(공개 GET=§2 허용).

> **🏁 infra 7/7 — 미러 스윕 22/22 캠페인 완주(observe→decide→risk→execute→manage→learn→infra 6계층+infra).**
