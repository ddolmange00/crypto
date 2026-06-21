# manage/manage — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #12 leaf. engine 미러 = `engine/manage/manage/` (5,611 LOC, 20+ 파일). ★review_priority — liquidation/SL/청산 = 프로젝트 최고위험.
> 권위: 진행/규칙 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/manage/manage/plan.md` / ⑤ 설계 SSOT = `pipeline/improvements/POSITION_MANAGE_REDESIGN.md`.
> 검수 = 자급 3렌즈 + 리드 직접 read + **Codex MCP**(thread 019eec15 감사·019eec1e fix검증).

---

## 2026-06-22 — ① 자료조사 (position management SOTA, exa)
- **R-multiple scale-out**: SL 거리(R) 배수로 부분익절(1R/2R/3R). 각 leg 별 stop 타이트닝.
- **breakeven-after-partial**: 1st/2nd/3rd 부분익절 후 SL→BE. ⚠️ BE 후 R-multiple 부분익절 정지(stop 거리=0). pips 기반은 계속.
- **trailing**: 거리(pips/ATR) + step 기반. ⚠️ 트레일 중 R-multiple 부분익절 미실행.
- ⭐**constant-maximum-loss**: tranche 추가마다 stop 타이트닝 → 총위험 budget 이하(= 프로젝트 `leg_risk_budget` Σrisk=budget 와 동일).
- "let winners run" ↔ 부분익절/타임스톱 긴장([[feedback_early_exit_opportunity_cost]]): TIME_STOP/트레일이 추세 MFE 버림.
- **CRYPTO 현황**: 출구머신(`position_monitor.check_and_act` 엄격우선순위)에 MAX_LOSS_R·triple-barrier·adaptive time-stop·BE-R·Chandelier·TP1 partial(SL→BE atomic)·pre-TP trail/giveback 전부 빌드. SOTA 대비 부족점 = R-multiple 사다리 부분익절(현 binary TP1+TP2)·RUNNER/EXHAUSTION SSOT 분산(아이디어).

---

## 2026-06-22 — ③④⑤⑥ 정밀 감사 + 보완 (자급 3렌즈 + Codex MCP)

### 결론: **S0 = 0 · S1 = 0**. ⭐**보완 1건 = tp_downward TP-vs-SL geometry 가드**(Codex 적발 S2, 수정·Codex 검증·pytest PASS).

### 안전 invariant (코드증명)
- ⭐**SL no-retreat (최고위험 S1)**: 모든 SL write 가 `Position.set_stop_loss`(base.py:300-330, long ns>cf·short ns<cf 만)/`update_position_sl_ratchet` 경유. `allow_retreat=True` 호출자 0. promote_to_swing ×1.5 넓힘도 set_stop_loss 가 **거부**(style_manager.py:294-300). `sl_mutation_lock_enabled` default ON. → **SL 넓히는 도달가능 경로 0**(lock OFF 시만 legacy 직접write, default ON 이라 무해). Group A/B + Codex 검수2 HOLDS.
- **carve-out SL-배타성**: protective_sl=True = max_loss_r(:342)·ALL_BLOCK SL-breach(:360) 2곳만. risk_engine ALL_BLOCK 면제는 protective_sl_exit 만(risk_engine.py:223). end-to-end 재확인.
- **disaster/MAX_LOSS_R backstop**: should_block_exit() *위*(:333-366), 넓은 구조 SL 이 파산 R-cap 무력화 불가.
- **kill 우회 0**: 전 청산/부분청산/추매가 submit_order_with_risk_gate 경유(:1350,:1645,:1768). 직접 broker 0.
- **reduce_only**: full/partial close reduce_only=True. 추매(add-on)만 False(증액=정상).
- **lookahead 0**: 출구 판정 = 현 mark·closed-bar. `_freeze`(divergent testnet tick) 시 SL ratchet·false-TP·tp_downward 전부 skip.
- **pyramiding Σrisk 안전**: heat 캡(risk_engine.py:417)이 add-on leg 포함 Σrisk 차단(라이브 0.15). 손실 물타기(R<0) 차단(양수 R 트리거).
- **adopter 무방비 window 0**: bare Position(SL=None) → scan+WS 양 경로 fail-closed 신규진입 차단.

### ⭐ 보완 — tp_downward TP-vs-current-SL geometry 가드 (Codex 적발 S2)
- **결함(Codex thread 019eec15)**: `evaluate_tp_downward` 가 long candidate `>mark` 만 검증, `>stop_loss` 미검증. SL 이 BE/트레일로 mark 위(롱)로 **ratchet** 된 뒤 mark 가 그 아래로 되돌아온 1-cycle window(LLM exit sanity 가 SL-hit 1cycle defer, position_monitor.py:90/922)에서 enforce 시 **TP 를 현재 SL 너머 손실측으로 하향** 가능. Codex repro: `mark=109·SL=110·fav=1.8 → new_tp1=109.5<SL`. enforce-gated S2(observe default 라 라이브 무해, 그러나 correct-by-construction 아님).
- ⭐**정직 기록**: 리드(Claude) 자급 disproof 가 **틀림** — "initial SL 기준 mark≫SL 라 inversion 불가" 로 판정했으나, SL 이 *ratchet*(BE+)되어 current SL 이 mark 위로 올라갈 수 있음을 놓침. **Codex(독립 2차모델)가 concrete repro 로 reachable 입증** = 대표님 "독립성이 가치" 재실증(self-stack 맹점 공유).
- **수정**: `evaluate_tp_downward` 에 `stop_loss: Optional[float]=None` 추가 + candidate 가드 `_sl_ok`(long candidate>SL·short candidate<SL, None 시 skip=하위호환). 라이브 호출부(position_monitor.py:634) `stop_loss=position.stop_loss` 전달. pure function correct-by-construction. test 3건(long/short reject + None 하위호환). **Codex 검수(019eec1e) 5/5 PASS·과차단 없음·하위호환·완전. pytest 14 PASS.**

### Codex 판정 — S1-uncertain 해소 (non-issue)
- **ghost-drop 회계 = S1 아님**: userTrades SSOT + detected_ms 이후 체결 bounded exclusion(:1469,:1519), userTrades 불가 시 risk 보수적 ≤0 + trade_log `EXTERNAL_CLOSE_ESTIMATE` 격리(:1541,:1579), 학습 cohort estimate 격리(position_reconstructor.py:536). lookahead/survivorship 없음.
- **adopter stale positionRisk = manage S1 아님, 상류(#11 binance_virtual reconcile)**: adopter 는 SL/TP/persona 만 붙이고 trade_log 추정 안 함. SSOT 정확성은 상류 reconcile 책임.

### 기타 (S2/S3 backlog)
| sev | finding | 처리 |
|---|---|---|
| S2 | pyramiding 정책 이원화: style_manager.check_pyramid(%-기반·tick-gated) vs pyramiding_engine.evaluate_addon(R-기반·signal-gated). 총위험 동일(heat 캡) but 트리거 의미론 불일치 | backlog(단일 AddonDecision 통합, order-path+cohort+Codex) |
| S2 | TIME_STOP/adaptive 가 D6 panic 시 live runner 절단([[feedback_early_exit_opportunity_cost]]) | observe-gated 의도, cohort 검증 |
| S1-uncert | lock OFF 시 legacy 직접write retreat 재노출(default ON 무해) | lock ON 유지 + lock-OFF 회귀테스트 권장 |
| S3 | `ReverseExitDecision.is_full_close` dead property(getattr fallback) · reverse_exit execution shim | defer(무해) |

### 생성 아이디어
1. **R-multiple 사다리 부분익절**(SOTA): 현 binary TP1+TP2 full → 0.25@1R·0.25@2R·runner trail. TIME_STOP 이 버리는 MFE 분포 포착. order-path codex_required.
2. **RUNNER/EXHAUSTION SSOT 통합**: adaptive_time_stop·pre_tp_trail_defer·pre_tp_giveback 각자 runner 분류 → `classify_runner_state` 단일 SSOT(이미 observe 기록 :667). same-tick RUNNER∧EXHAUSTION 모순·임계 drift 제거.
3. **evaluate_tp_downward 패턴을 TP2 mutate 전반에 확대**: SL 은 set_stop_loss SSOT 통합됐으나 TP2(reanchor/tp_downward/promote 3경로) 직접 write → `set_take_profit_2(ratchet_only_outward)` SSOT.

### 백로그 / ⑤ A→A' 다음 단계
- ⑤ A→A'(시나리오 기반 동적관리, POSITION_MANAGE_REDESIGN §1-4): 소비자측 MISSING(시나리오가 Position 도착해 죽음). **⑤-S0a(scenario_type producer carry, executor.py:939 + Position/OrderRequest field) = observe-safe 자율-ready 선결**(단 order-path dataclass = born_pct S0 인접, byte-identical+Codex confirmatory 별도 슬라이스).
- pyramiding 단일화 · R-multiple 사다리 · RUNNER SSOT 통합(전부 order-path codex_required).
