# Session 2026-06-29 — P1b alt_gate/scan directional-veto 제거 + §a Kelly scout 바닥 (진짜 G1 0-fill 근본)

브랜치: feat/entry-gate-score-ensemble. 봇: paper/testnet (실거래 차단 불변).

## 목표
대표님 P1b 착수 지시(alt_gate phase_2d entry_score_min = G1 directional veto 전환). 진행 중 **라이브 증거로 진단을 정직 교정** → 진짜 binding 0-fill = Kelly 死의 나선임을 발견하고 §a로 해소.

## 진단 여정 (정직 교정 포함)
1. **초기 가설(대표님 지목)**: alt_gate phase_2d `analysis_score < entry_score_min` 하드게이트가 fill 차단.
2. **검증 중 교정 (0-D)**: `bot_app/scan.py:721` enqueue(build_entry_decision→maybe_enqueue_scenario)가 게이트(764+)보다 **上流** → scan-time alt/micro/adx `SKIP[drop]`는 *초기 fill 무관*(이미 enqueue). 기존 주석 759-760도 명시. 내 첫 scan.py 주석("enqueue 前 사멸")은 사실과 반대 → 교정.
3. **P1a 효과 확인**: 봇 02:12 재시작(P1a 커밋 02:09 후) → fire-time "grade C **(block)**" 차단 소멸(P1a scout 작동).
4. **진짜 binding 0-fill 발견 (0-A 라이브)**: `[Kelly] ZoneScenario n=22 factor=0.00 risk_pct=0.0000 — non-positive edge (full_kelly=-0.8119) → no entry`. 시스템 음수 history(−18.5R) → ZoneScenario(통합 fire 엔진) full_k<0 → `compute_kelly_size` risk_pct=0 → kelly_factor=0 → combined_mult=0 → qty=0 → `executor.py:734` "Invalid position size" → **死의 나선**(음수→0진입→데이터없음→영구동결). P1a/P1b가 못 뚫은 binding.

## 구현
**커밋 cff703a (P1b, 도리#1 정합 cleanup):**
- `engine/decide/signal/alt_gate.py`: small_alt phase_2d `analysis_score<entry_score_min` veto + major_alt `btc_misalign+score` veto 제거(방향-편향 절대 cutoff). side-neutral 품질(rvol/quote_vol/spread/orderflow/liquidation) 유지.
- `bot_app/scan.py`: alt/micro/adx 하드드롭 `continue` → observe-only. legacy classify_alt_gate 제거. news_gate 유지.
- 효과: 초기 fill 무관(enqueue 上流)·하류 add-on 재활성·도리#1 정합. (정직: binding fill 차단 아님.)

**커밋 1ce4b11 (§a Kelly scout 바닥, 진짜 근본):**
- `engine/risk/risk/kelly_sizing.py`: edge-사유 risk_pct=0 3자리(음의edge·zero-win·sub-floor positive) → **eighth-Kelly scout 바닥** `scout=min(fb×CRYPTO_KELLY_SCOUT_FRACTION[0.125], cap)`. 대표님 결정 "항상 scout 바닥". Kelly≠-EV 하드플로어 → 차단은 RR<1(thesis D2)/coord/min_sl/risk_engine/kill 에만 위임.

## 검증
- **pytest 5695 passed** + 신규 계약 3(음의edge/zero-win/positive-sub-floor scout) + 갱신 4(P1b·§a 계약).
- **2-lens 적대검수(REFUTE), Codex 일몰 자급스택**:
  - P1b: safety-reviewer + logic-lens → **S0=0**. (S2: scan drop 제거가 add-on 재활성=설계확인 대상.)
  - §a: safety-reviewer + quant/learning-lens → **S0=0**. 확정: 불변[0,cap] 보존·lookahead 0(scout=상수변환)·death-spiral 해소(kelly_factor 0.125 floor, 다른 default factor 중 0 없음: ev≥1·grade-C 0.25·vol≥0.40·confl≥0.70·damper≥0.25·SEQ blocks-or-overwrites)·RR<1 hard-veto(thesis D2 eqs_poor) scenario fire 경로 잔존·min_notional 재차단 현 config refuted(BTC min 5.0, eq 5000 → scout notional ~66).
- **봇 재시작**: PID 76541, 03:48, paper/testnet, 10심볼, 0포지션. 재시작 후 "Invalid position size" 0건(이전 발생). 死의 나선 해소는 test+adversarial trace로 구조 증명. 라이브 end-to-end fire는 sparse(~8분당1)라 17분 내 미발생 — 모니터링 지속.

## ⭐ 라이브 검증 PASS (2026-06-29 09:46~10:23, PID 3651 재가동분)
死의 나선 해소가 **라이브 end-to-end fire로 결정적 확정**:
- **LINKUSDT long fill (09:51:22)**: `[scenario_fire] LINKUSDT long leg1 ZONE-AUX PENALTY @7.241 → -10.0(alt.grade_c)` → `filled` qty=40.73. grade-C가 하드차단이 아닌 **-10 페널티**로 합류(score-ensemble) 후 fire→fill.
- **scout 바닥 binding 확정(규모 수학)**: qty 40.73 × entry 7.244 = notional ~295 USDT, SL 7.180 → risk ~2.6 USDT = **equity의 ~0.05% = eighth-Kelly scout**(정상 half-Kelly 1~5% 대비 명백한 scout-tier). 음수 시스템 history(-18.5R)에서 fill 발생 자체 = 死의 나선(이전 qty=0 영구동결) 돌파 직접 증거.
- **"Invalid position size" 전 세션 0건**. 하드 차단 사유 0(tp_room/RR<1/eqs_poor/min_sl/ABORT/disjoint 전무).
- **P1b no-drop 라이브 확정**: grade-C alt_gate 206건 전부 `OBSERVE(no-drop)`, 실제 drop 0.
- **fire 파이프라인 생존 증명**: 10:22:56 LINK 2차 fire 시도 → `blocked(duplicate_position)` = duplicate_guard 정상 차단(死의 나선이면 fire 자체가 무산되는데 계속 시도+정상 dedup).
- **포지션 관리 생애주기 active**: would_manage_route 5초 주기 지속, SL 무손상, mark ~7.239(−0.07%, SL 위 건강). 청산 미발생(보유).
- **kill_switch**: 09:49:18 자동복구(binance latency 5487ms 잠깐 트립→3틱정상 해제), inactive. LINK fire 시점 이미 해제.
- **검증 종료 판단**: 핵심 P1 §a 청구(scout 바닥=死의 나선 돌파) **라이브 PASS**. 2번째 별도-심볼 fill(ETH/ADA armed, APPROACH_CONFIRM 가격대기)과 LINK 청산 거동은 시황 의존(BTC misaligned down·선별적)이라 open-ended → Stage-2 지속 모니터로 이관.

## 잔여 / 다음
- **§a 후속(magnitude 정밀화)**: confidence_frac(n→eighth/quarter)·James-Stein shrinkage(등급 edge→글로벌 prior). 이번=flat eighth floor(대표님 "항상 scout").
- **Stage-2 모니터**: scout 포지션 net bleed 누적 감시(음의-edge 엔진 진입 허용의 비용 추적).
- **P1b 잔존(같은 계열, 별도)**: scan micro/adx add-on 재활성 side-effect 설계확인. scan news_gate(재난안전) 유지.
- **다음 P**: P2 §b ladder 실발주 + leg_risk_budget Σ캡 + blended-RR 게이트.
