# Session 2026-06-29 — 진입 체결 0건 + 동시포지션 근본원인 정밀 진단 (read-only)

브랜치: feat/entry-gate-score-ensemble. 봇: paper(메인넷-가격 섀도우), PID 47363(22:25 재기동). 실거래 차단 불변.
대표님 지시: "거래량 활발한 prime-time에 단타도 스윙도 좋은 시간대인데 체결 0건 + 동시포지션 1개만은 문제" → 미친듯이 꼼꼼하게 분석.
방법: root-cause-trace(데이터흐름 역추적) + safe-probe(라이브 상태 미오염) + 3-lens(funnel/probe 리드 + watcher 에이전트 + execution/concurrent 에이전트).

## 결론 (한 줄)
체결 0건은 **단일 원인이 아니라 다층**이며, binding 지점은 **enqueue 단계(build_zone_scenario)**다:
- **단타(scalp) = 100% 차단**: scalp TF(1m/5m/15m) S/R 밴드가 mark 주변에서 **겹침(gap 음수)** → `select_style_sr` squeeze-reject → 시나리오 생성 0.
- **스윙(swing) = ~75% 차단**: zone 기하 RR<1.0 → enqueue RR 게이트 거부. 호의적 구조(4/16)만 통과.
- 통과분도 **큐 throughput 붕괴**(dedup/cooldown→큐 ≤1) + 좌표 미터치 + **간헐 kill_switch all_block**(네트워크)로 fill 0.
- **동시포지션**: 하드캡=1 아님. 실효=max_open 2 + max_same_direction 1 + correlation_guard. **0-fill 원인 아님**(현 0포지션, risk 차단 로그 0).

## 증거 funnel (post-restart 22:25, funnel_events.jsonl + safe-probe)
1. 신호 생성 ✅ (MTF grade, cross_engine_confluence ADA/FIL grade=B)
2. 게이트(alt_gate/adx/micro) = **observe-only(no-drop)** ✅ (P1b, scan.py:772-830) — 차단 아님
3. 파라미터 적용 ✅ (persona→AINC-ENTRY→ENTRY-FLOOR)
4. **enqueue 단계 = 85% block** ❌: funnel_events.jsonl `gate=enqueue outcome=block` **2535** vs `pass` **452**.
   build_zone_scenario(zone_scenario.py:58→_build_meanreversion)가 None 반환.

## RC1 — 단타 100% 차단 = squeeze-reject(무공간/overlap)  [최대 단일 원인]
safe-probe(probe_zone_block_reasons.py, 8심볼×2side×2style=32, real 함수와 100% 일치): **scalp 16/16 전부 차단**.
- `select_style_sr`(sr_levels.py:357-368): nearest_support=max(by hi), nearest_resistance=min(by lo) 산출 후
  `gap = nr.lo − ns.hi ≤ _squeeze_tol(mark)`(fee floor=2×taker_fee×k=0.160%)이면 **양쪽 None 반환**.
- 라이브 실측(scalp 1m/5m/15m, 밴드는 3~5개씩 **존재**, 캔들 120/120/100):
  · ADA: ns.hi=0.1444 > nr.lo=0.1443 → **gap=−0.069%**(squeeze_tol 0.160%) → REJECT
  · XRP: gap=**−0.200%** / DOGE: gap=**−0.262%** — **전부 음수 gap**.
- 음수 gap = nearest_support.hi > nearest_resistance.lo = **두 밴드가 mark 주변에서 겹침/교차**(fine TF 혼잡).
  → scalp S/R 은 현재가 주변이 항상 congested → squeeze 항상 발화 → **단타 시나리오 구조적 0**.
- 정직: squeeze-reject 는 *경제적으론 정당*(겹침=무공간=fee 후 -EV). 하지만 **fine-TF S/R 선택 방식이 scalp에선
  항상 겹침 산출** = 단타가 현 기하로 불가능. ([[project_tf_style_sr_redesign]] "scalp 재정의" 테마와 직결.)

## RC2 — 스윙 ~75% 차단 = RR<1.0
safe-probe swing 12/16 = `rr_poor`(RR 0.21~0.97). enqueue RR 게이트(zone_scenario.py:330 compute_rr→grade poor=RR<1).
- swing TF(4h/1d/1w) 밴드는 넓어 squeeze 통과하나, 기하(enter1=지지hi / SL=floor.lo−buf / tp=enter1 위 최근접 구조)
  가 RR<1 산출. 통과 4건=NEAR short(2.36)·LINK long(1.81)·LINK short(1.25)·ETH long(3.53)=호의적 구조만.
- 정직: RR<1=수학적 -EV 거부(정당) 측면 + TP 앵커(최근접 overhead)가 너무 가까워 RR 압축되는 측면 혼재(center-routing 잔재).

## RC3~5 — 통과분이 fill 안 되는 하류 (watcher 에이전트)
- RC3 **throughput 붕괴**: dedup margin(scenario_queue.py:168-198)+zone cooldown → 큐 사실상 ≤1. 좌표 1개 빗나가면 fill 기회 0.
- RC4 **큐의 LINK 미발화**: enter1=7.242, 라이브 최저 7.243(현재 7.264, +0.30%) → 0.001 차이로 미터치 = 정상 대기.
  fire 경로 자체는 작동 증명됨(오늘 00:51 LINK 동일경로 `filled`).
- RC5 **간헐 kill_switch all_block**: 22:05 DNS/latency 단절→binance_outage 5연속→all_block→STAND_DOWN(전면차단).
  22:17 자동해제. ([[project_entry_gate_andchain_diagnosis]] "kill_switch 네트워크 과민" 재현.)

## 동시포지션 (대표님 두 번째 지적) — execution 에이전트
- **하드캡=1 코드 없음**. 실효 천장: `max_open_positions=2`(settings.py:82, risk_engine.py:523/590) +
  `max_same_direction_positions=1`(settings.py:83, risk_engine.py:284) + correlation_guard(BTC/ETH ρ0.85 2번째 동방향 차단).
- **0-fill 원인 아님**: 현 0포지션 → 모든 동시/중복/상관 캡 구조적 비활성, risk 차단 로그 0건.
- "1개만" 정황 = (a) max_same_direction=1+max_open=2 타이트 캡 + (b) throughput 붕괴(2개 동시 fire 드묾)의 표면.
  ⚠️ 대표님 "여러 포지션 동시" 비전엔 max_open=2 가 타이트 — 별도 검토 가치(설계 결정).

## Severity
S0=0(실거래누수/kill우회/lookahead 없음). 전부 S1/S2 전략-binding 제약. squeeze-reject·kill_switch 과민은
"의도대로 작동하나 너무 공격적". 코드 가드 위반 아님.

## 권장 수정 (order-path → 대표님 확인 후 별도 구현)
1. **[최우선] RC1 단타 squeeze**: 음수 gap=밴드 선택(max-hi sup / min-lo res)이 fine TF서 겹침 산출이 근본.
   택: (a) 비겹침 nearest pair 선택 로직 / (b) scalp maker-fee floor(낮은 임계) / (c) scalp S/R 앵커 TF 상향 /
   (d) scalp 기하 재정의([[project_tf_style_sr_redesign]]). → "단타 부활"의 핵심.
2. **RC2 스윙 RR<1**: TP 앵커(최근접 overhead) 검토 — 정당 -EV vs TP 과압축 분리.
3. **RC3 throughput**: dedup margin/zone cooldown 완화 → 동시 시나리오 수 확대.
4. **RC5 kill_switch**: binance_outage 5연속 임계가 자국 DNS 순단에 과트립 → 디바운스.
5. **동시포지션**: max_open=2 가 대표님 비전(여러 포지션)에 맞는지 설계 결정.

## 구현 (대표님 "전체 순차 RC1→RC2→RC3", 2026-06-29)

### RC1 구현 — 단타 squeeze 부활 (sr_levels.py select_style_sr)
nearest 선택을 **비교차**로: support 후보=hi<mark, resistance 후보=lo>mark (mark 관통 straddle 제외).
구 max-hi sup/min-lo res 가 straddle 쌍 교차(gap<0) → scalp 100% squeeze-reject 하던 근본 제거.
- same-snapshot OLD vs NEW: 27 None→None, 5 SCN→SCN, **회귀 0**(swing PASS 4→2 는 시세이동 confound).
- 테스트: straddle 테스트 "전체 reject"→"straddle skip+deeper band 사용"(정당), straddle-only→여전히 None.

### RC2 구현 — 2-leg blended-avg RR enqueue 게이트 (zone_scenario.py)
2-leg(enter2 존재) 시 enqueue RR 을 leg1→deep-SL 대신 **blended-avg(정적 0.6/0.4)** 기준 평가
(structural_sl 이 leg2 아래라 leg1 RR 과소평가 → P2 blended_avg_rr_gate 와 불일치 교정). 단일-leg 불변.
- probe: 정당 laddered FIL scalp 0.35→1.06·BTC swing 0.63→1.24·ETH short swing 0.71→1.01 flip /
  진짜 -EV XRP scalp 0.15→0.15·NEAR short 0.04→0.15 거부 유지. **enqueue PASS 4→9/32(2배), -EV 무누수.**
- 테스트: RR 거부 테스트 단일-leg 으로 분리 + 신규 2-leg blended PASS/REJECT 테스트.

### 검수 (order-path 2-lens REFUTE + indie)
- **safety-reviewer: S0=0·S1=0·S2=0, apply now.** leg1-only -EV 우려 **반증**(C 완화): blended=coarse 사전필터,
  실발주는 fire D2(thesis_builder.py:223 `compute_rr(mark, deep_SL, tp)`)가 단일점 보수 재게이팅=backstop.
  RC1 과차단·SL no-retreat·Σrisk 불변·lookahead 0 전부 clean.
- **quant(general) REFUTE: S0=0·S1=0, S2 2건.** (A)공식·부호 정합 (B)정적 0.6/0.4 가중은 오히려 *보수적*
  (실 qty-가중 평단은 더 깊어 실 RR≥추정). **S2(C)** leg2 미체결 시 bounded -EV(방향구조+축소사이즈로 bounded).
  **S2(D) keystone** = enqueue(blended)↔**fire D2(mark→deep-SL) 미정렬** → 2-leg 가 shallow fire 시 D2 재veto
  → RC2 fill 효과 미완(병목 enqueue→fire 이동). enqueue≡fire SSOT 미러 깨짐.
- **indie(deepseek-r1, 모델독립):** RC1 정합 검증. RC2 정적가중 한계 지적(=B, 완화확인). 무근거 "S0 yes"
  =템플릿 artifact 기각(real-money/kill/lookahead 경로 0, 순수 planner).

### ⚠️ RC2 완결 미흡 — (D) fire-D2 정렬 = 안전↔효능 tradeoff (대표님 결정 포인트)
fire D2 가 mark→deep-SL 로 재게이팅 = (안전)leg1-only -EV backstop **이자** (효능)2-leg 래더 발화 차단.
둘은 동전양면. 2-leg 래더가 실제 fire 하려면 fire-D2 도 2-leg blended 기준 정렬 필요하나, 그러면 leg1-only
-EV backstop 약화. 해결 택: ⓐ 2-leg fire-D2 를 leg1-적정 SL(deep 아님, target zone floor)로 → leg1 정직 RR
+ 깊은 SL 은 leg2 후 적용 / ⓑ fire-D2 blended(래래 본질 수용, 미체결 -EV bounding) / ⓒ 현행 유지(2-leg 보수,
단일-leg 위주 fill). = RC2 의 fill 완결은 이 결정 후.

### RC2-(D) 구현 — fire-D2 2-leg blended 정렬 (대표님 결정 ⓐ, 2026-06-29)
대표님 ⓐ(leg1-적정 SL)의 "별도 tight leg1-SL"은 기하상 불가(leg1-floor=target.lo−buf > enter2 → leg2 前
stop·no-retreat 위반) → **의도(leg1 정직 RR 발화)를 feasible 실현**: fire-D2(thesis_builder.py:223)가 2-leg
시 계획 blended-avg(실 leg1 fill=mark + 계획 enter2, 0.6/0.4) RR 로 평가(enqueue RC2 와 동일 SSOT 정렬).
- 안전(실코드 검증): leg1-only -EV 는 ① leg2 resting 이 leg1 fill 시 실제 발주됨(executor.py:1164,1304) →
  deep SL 도달엔 enter2 선통과(=leg2 체결, 평단개선) 필요 → 순수 leg1-only=gap-down 통과(드묾) ② leg1 손실
  leg_risk_budget Σrisk(=예산) bound(leg_risk_budget.py:6). 단일-leg=mark 불변(selectivity 보존).
- 테스트: 2-leg blended 통과 + 단일-leg 여전히 eqs_poor(test_thesis_builder.py 신규 2). thesis/scenario green.

### RC3 구현 — count 캡 → risk-기반 heat 캡 전환 (대표님 "중간-공격", 2026-06-30)
**throughput(dedup/cooldown) 정직 발견: 완화 안 함.** dedup 키=(symbol,side,trade_style)+scan 심볼별 →
큐는 이미 심볼당 1개(최대~15) 지원, 억제는 *같은 키 churn* 만 막지 cross-symbol diversity 아님. 완화=3234
churn 재발 위험. 큐는 RC1/RC2 로 자연충전(재가동 1→3 확인). → throughput 은 RC1/RC2 가 이미 해결.
**진짜 "여러 포지션" lever = 포지션 캡** (config/settings.py, dataclass default + env-read fallback 양쪽):
- max_open_positions 2→5 · max_same_direction_positions 1→4(BTC롱+ETH롱 등 동시 롱) · max_portfolio_heat_pct
  0(OFF)→0.06(ON).
- **설계: count 캡 → risk-기반 heat 캡 전환.** 개수는 늘리되 총 실현위험 ≤6%(=4×per-trade 1.5%) bound
  → heat 가 count 前 binds(full-risk 4개서). "어그레시브+파산선 사수" + 등급-차등 다중진입 정합.
- 유지 안전장치: correlation_guard(ρ0.80)·single_symbol 0.30·abs_notional 0.50·Kelly·daily_loss 3%·
  max_consecutive 3. heat enforce=risk_engine.py:366-399(fail-closed, 기존 테스트 보유).
- 테스트: risk_engine/settings/portfolio/correlation/duplicate ~290 PASS. heat-disabled 테스트=명시 0.0 으로 갱신.

## 잔여/다음
- ✅ RC1+RC2(441e32e) + RC2-(D)(4054fe6) + RC3 커밋예정. safe-probe=scratchpad/probe_zone_block_reasons.py.
- **봇 재기동 시 RC1~RC3 전부 활성** — 단일-leg+2-leg 래더 fire + 동시 최대 5포지션(총위험 6% bound).
- forward 관측(Stage-2): 실 fill·동시포지션 수·heat 도달·(C) leg2 미체결 -EV 빈도.
