# manage/monitor — 안전 모니터 + ⑤ 포지션관리 계획 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #13 leaf 완료(2026-06-22). engine 미러 = `engine/manage/monitor/` (preset_safety.py 198 LOC).
> ⚠️ flat `flow/manage/monitor.md` → 폴더형 이전 완료(#13). 자료조사·러닝로그 = [research.md](research.md). ⑤ 설계 SSOT = `pipeline/improvements/POSITION_MANAGE_REDESIGN.md`.
> **상태: ✅ 감사완료 — preset_safety 실작동 불능(0 매칭) 복구 + S0/S1=0.**

---

## 1. 목적 (monitor pkg)

**전략-건강 안전 모니터(strategy-health monitor)** — 페이퍼/실거래 성과가 임계 이하로 악화되면 *STOP 권고*. `engine/manage/monitor/preset_safety.py` = IMP-034 SOL_CROWN 안전장치2: 30일 Sharpe < 1.0 OR 7일 누적손실 < -3% → STOP. **권고전용**(자동 .env 변경·주문·SL·kill 0 — 로그+텔레그램만, L3 운영변경은 인간).

> ⑤ 포지션관리 컴포넌트 *전체*(출구엔진)는 [../manage/plan.md](../manage/plan.md)(#12) + POSITION_MANAGE_REDESIGN.md. 본 문서는 monitor pkg(안전 모니터) + ⑤ 계획 인덱스(§5).

---

## 2. 구조·알고리즘 (preset_safety)

```
evaluate_preset_safety(symbol, now)
  → _get_closed_pairs(symbol, since_30d, now)   # 종료 진입-청산 쌍 (close_dt, pnl_pct)
      · id-map 매칭(opener.pair_id→closer.id 역참조 + 상호검증 + mode 동일) [#13 정정]
      · lookahead now-bound(close_dt ≤ now) [#13]
  → 30일 거래 < 10건 → INSUFFICIENT_DATA
  → 거래별 pnl 을 *달력일* 집계 → _compute_sharpe(daily_series, min 5일) [#13 정정 sqrt(252) 정합]
  → 규칙1: Sharpe < 1.0 → SHARPE_BELOW_FLOOR / 규칙2: 7일 누적 < -3% → CUMULATIVE_LOSS_FLOOR
  → triggered 있으면 STOP, 없으면 OK(sharpe None→"N/A" [#13 크래시 방어])
```
- `_compute_pair_pnl_pct`: long `(cp-op)·qty`·short `(op-cp)·qty`, fee 차감, notional>0 div0 가드.

---

## 3. ⭐ #13 보완 — preset_safety 실작동 불능 복구 (Codex 적발)

**감사 전 상태**: pair-matching 이 *같은 pair_id* 그룹핑(2건 기대)이었으나 실 trade_logger 규약은 상호 cross-ref(opener.pair_id=closer.id) → **실데이터서 매칭 0건 = 항상 INSUFFICIENT = silent no-op 안전장치**(테스트 fixture 가 은폐). Codex 실증: trade_log 647건 → 구 0 vs 신 313 매칭, 수정 후 STOP 판정 도달.

**수정(4건, dormant=행동안전)**: ①id-map 매칭+mode 하드닝 ②lookahead now-bound ③daily-agg Sharpe(sqrt 252 정합)+min 5일 ④None-format 크래시 방어. Codex 재검수 PASS·실데이터 작동 실증. pytest 10 PASS(회귀 3).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — equity-curve strategy-health monitor SOTA(#12 누적) → research.md.
- [x] ② 구조 — preset_safety 198 LOC(권고전용·CLI 전용·봇 미배선) 매핑.
- [x] ③ 정밀감사 — 리드 직접 read + **Codex MCP /codex-quant**(thread 019eec3a): S0/S1=0 + ⭐pair-matching broken(실작동 불능) 적발.
- [x] ⑤ 보완 — pair-matching id-map + mode 하드닝 + lookahead + daily-agg + crash 방어. test fixture 실규약 정정 + 회귀 3건.
- [x] ⑥ 재검수 — Codex MCP(019eec44) PASS·실데이터 313매칭/STOP 실증. pytest 10 PASS.
- [x] ⑦ 완료보고서(본 문서) + research.md + **flat monitor.md 폴더 이전** + MIRROR_SWEEP §3 #13.

---

## 5. ⑤ 포지션관리 컴포넌트 계획 (인덱스 — 상세 = POSITION_MANAGE_REDESIGN.md)

대표님 비전 = "진입 순간 시나리오 생성 → 그 시나리오 베이스로 동적 관리". ⑤ 출구머신 ~85-90% 빌드(SL/TP/트레일/타임스톱/BE/chandelier/triple-barrier/불타기 live). **진짜 갭 = 시나리오가 Position 도착해 죽음**(소비자측 MISSING) → A' = 출구 primitive 를 scenario_type/structural_* 로 라우팅(④ thesis_type 평행, 신규 출구수학 0).

**완료 슬라이스**(전부 Codex xhigh S0/S1=0): ⑤-S0a(scenario_type carry `f5cc16d`)·S1(무효화 predicate `87bcd60`)·S2(LLM 주입 `06d5323`)·S3(TP enforce, structural_exit_target→TP2 reanchor)·P1(무효화 reason archetype 세분).
**다음**(observe→enforce): P2 종가 사이드카 → P3 CVD manage-time → P4 좌표분리 carry → **S4 무효화청산·S5 구조SL = codex_required 최고위험(대표님+Codex)**. 임계=봇ON cohort 재캘리(design-first-data-last).

## 6. 감사보고서 요약

**S0=0·S1=0.** preset_safety = dormant 권고전용(매매 영향 0). ⭐보완: 실작동 불능(0 매칭) → 313 매칭 복구(Codex 실증). 백로그: preset_safety 봇 배선·multi-symbol 일반화(live_drawdown_monitor·daily-loss 중복정리 선행, design-first-data-last) — research.md chip 후보.
