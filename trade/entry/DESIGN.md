---
type: design
status: active
updated: 2026-07-12
component: entry
campaign: trade-rebuild Wave 3
basis: [whitepaper/04_entry.md(+정오표), flow_V2/04_entry/research.md, flow_V2/04_entry/plan.md]
---

# trade/entry — 살아있는 설계 (living map)

> **이 폴더가 답하는 유일 질문:** "전략층이 낸 후보(TradeSignal)를 **어떻게 검증(EV)·등급화(감사)·사이징(단일 Kelly)해서 OrderRequest 하나로 조립해 리스크 게이트에 넘기나**?"
> 이론·문헌 = 백서 04(+말미 정오표) · 조사·판정 = flow_V2/04_entry/{research,plan}.md. 코드가 바뀌면 이 지도를 갱신한다.

## 데이터 흐름 (Wave 3 완료 기준)

```
TradeSignal (전략층 fire — trade/strategy/scenario/fire.py)
 → executor.execute_signal (trade/entry/executor.py — 심볼 진입락)
   → initial gates(regime_engine/side·reversal·sr·setup_quality) → gate_score → classify_grade
     · 등급 = **감사 라벨**(E5/E6 — 사이즈 tier 폐기, 전 등급 allow_entry=True)
     · scout 강제(G25): fire_mode=R 또는 scout_only 소유 → grade C + 사이즈 캡(아래)
   → dup/maker 가드 → 전략 max_concurrent → IMP-372 reprice → SEQ(4-mode, EV-margin)
   → structural_stop/stop_floor → low_vol/over_ext → fee_edge(EV 등가 재배선, E3)
   → resolve_trade_style / resolve_leverage(grade는 레버리지만 차등)
   → ⭐사이징 = _compute_size_mult (단일 Kelly, E6):
        f = (rr·p̂ − (1−p̂))/rr          b=계획 RR(compute_rr) · p̂=shrunk win_prior(원엔진×style)
        frac = 0.5 × min(1, damper, vol_target, style_regime, trend_phase, lves, seq)
               × consensus(0.7~1.5, 레버#2) × scout_mult(_SCOUT_SIZE_MULT 0.25 — 탐사 예산 계약)
        size_pct = clamp(frac·f, 0, 5%)   → 배수 = size_pct/EFF
   → _position_size: risk_budget = equity·min(size_pct, per-trade 1.5%)·sym_mult → qty
        (+notional·abs_notional·total-margin 캡·ROUND_FLOOR·sm≤0→0)
   → OrderRequest 조립(⭐유일 seam) → risk_engine.evaluate_order → broker.submit_order
```

## 구성 (12 모듈 — 전부 Wave 3 E1/E2 이주)

| 파일 | 소유 | 핵심 계약 |
|---|---|---|
| executor.py | 진입 오케스트레이션+사이징+seam | G1~G25 봉합(연구 §B-2) · _SCOUT_SIZE_MULT=0.25 |
| entry_quality_score.py | EV 축 SSOT | entry_ev(rr,p̂,cost_r) · cost_r=(2·fee+slippage+side_sign·funding·settle교차)/risk — **비용 반영 단일 지점**(R 좌표계는 SL-거리 불변) |
| win_prior.py | p̂ shrinkage | prior+(raw−prior)·n/(n+k) · 3점 배선(enqueue/D2/seq) · ⚠️un-gate(0.505/5000) 유지 중 |
| seq_quality.py | 진입 타이밍 4-mode | EV-margin 등가 · 코드버그 fail-CLOSED |
| kelly_sizing.py | 단일 Kelly 수식 | kelly_fraction_from_rr — floor=0(보장 조건: fee_edge ON ∧ p̂≥0.45) |
| grade.py / threshold_resolver.py | 등급(감사) | cutoff 셀 — 사이즈 미관여 |
| leverage_policy.py | (style,grade)→레버리지 | grade의 유일한 위험 채널 |
| trade_style_policy.py / gate_policy.py | style·3단 분류 | fee_edge 3단(EXECUTE/SHADOW/DROP) 등가 보존 |

## 정직 기록 (반증·미검증·구조 확정 — load-bearing 금지분)

- **E4: EV 게이트 un-gate 유지 확정(2026-07-12)** — Stage-2 추세 WR n=16(CI breakeven 관통)·net-R 악화 → 복귀조건 미충족. k̂(EPV/VHM) 미식별(0.7~33). 재측정 조건 = 추세 엔진별 n≥10~20. **"EV=유일 차단축" 서술 금지**(차단력 = p̂ 정책값 종속).
- **E5: calibrate 기각** — gate_score 영속 0%·proxy AUC 0.53. p̂=win_prior 단독. entry_score close-레코드 영속 개시(재측정 데이터, f7fb359). conviction AUC 0.61 = uncertain(n=114) — 대표본 재판별 전 사용 금지.
- **E6 구조 확정: per-trade cap(1.5%)이 상방 지배** — Kelly/consensus 상방은 cap에 흡수(86% 바인딩), 변별은 **하방(축소축·scout)만**. effective 중앙 1.2%→1.5%(+25%)는 p̂ un-gate 종속. Kelly cap 5%는 size_scale>1 구성 전용.
- **scout 0.25× = 품질 tier 아닌 탐사 예산 계약**(온보딩: 신설 엔진 R scout 자동 흡수) — E6에서 grade tier와 분리해 명시 상수화. E6 최초 구현이 이를 소실했다가 lead 검수로 복원(14c3215) — grade↔scout 결합의 §3-J 사례.
- **fee_edge = "삭제"가 아니라 재배치** — 0.45 ceiling 게이트 존치(gate_policy), 비용 소스만 cost_r 단일화. slippage(구 knob CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER) 포함이 parity 조건. funding 항 = 미주입(parity — swing 배선은 funding 스냅샷 확보 후).
- **백테 정합**: EV(cost_r)·사이징(단일 Kelly 미러) live 정합 완료 — 단 미러는 reducers/consensus 미모델(구 grade tier 근사와 동수준), p̂=setup_win_prior(디스크 미read, 재현성 계약).

## 잔여 게이트

| 항목 | 상태 | 해제 조건 |
|---|---|---|
| p̂ un-gate 복귀(0.40·k 자체정박) | 유지 | 추세 엔진별 n≥10~20 + Stage-2 WR 재측정 + keying 정합(Wave 4) |
| engine_health keying(signal="ZoneScenario" 붕괴 vs 원엔진 resolve) | S2 latent | Wave 4(07_learn) — G20 학습격리와의 설계 긴장 포함 |
| conviction 재판별 | 데이터 축적 | n≥250+ AUC 재측정(entry_decisions 로깅 보존) |
| calibrate 재측정 | 데이터 축적 | entry_score close-레코드 축적 후 |
| funding 항 배선(swing) | dormant | funding 스냅샷 소스 확보 + 검증 |
| seq step-3 단위 혼합·breakeven loss_r 하드코딩 | S3 | E4 이후 정리 |
| leg2 duplicate×blended-EV·ENTER_2 체결확정 게이트·flock 내 발주 | S2 defer | Wave 3 result.md defer 표(03 승계) — Wave 4/5 배치 |
| trade/entry→engine.execute.execution 역의존(gate 협력자) | S2 latent | Wave 5 소유권 통합 |
