# infra/state — 상태 영속·정합 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #17 leaf 완료(2026-06-22). engine 미러 = `engine/infra/state/` (620 LOC, 7 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0=0. S1×2: ①singleton TOCTOU(chip task_18fce6db) ②비원자 write(보완 적용=atomic_io 전환).**

---

## 1. 목적

**봇 런타임 상태의 영속·정합 SSOT**(프로세스 단일성 + 포지션/레짐/노출/쿨다운/세션 상태). 핵심:
1. **singleton_guard** — 봇 다중 가동 차단(2026-05-24 더블인스턴스 ledger 중복 사고 영구 차단).
2. **position_state / regime_state** — 재시작 생존 상태 영속(broker SSOT 정합 / regime hysteresis).
3. dormant: cooldown/exposure/session (미배선).

---

## 2. 구조도 (7 파일)

```
engine/infra/state/
├── singleton_guard.py (167)  ★ 봇 다중기동 차단(O_EXCL lock + PID-alive + stale 정리). LIVE(bot.py:328)
│     ⚠️ stale-simultaneous TOCTOU S1 → flock 전환 chip(task_18fce6db)
├── position_state.py (123)   포지션 상태 영속(sync_from_broker=SSOT 정합). LIVE. ★atomic_io 전환(#17)
├── regime_state.py (78)      regime hysteresis 영속(min_duration dwell). LIVE. ★atomic_io 전환(#17)
├── cooldown_state.py (90)    쿨다운 추적 — DORMANT(소비자 0)
├── exposure_state.py (74)    노출 추적(total_notional/risk) — DORMANT
├── session_state.py (68)     세션 상태 — DORMANT
└── __init__.py (20)
```

---

## 3. 핵심 알고리즘

### 3.1 singleton_guard (다중기동 차단)
`acquire_or_exit()`: lock 파일 점검 → PID alive 면 sys.exit(2)(중복차단) / stale(죽은 PID) 면 정리+진행 / O_EXCL create race-loser 면 sys.exit(2). atexit + SIGTERM/SIGINT 정리. ⚠️ stale 정리 경로 TOCTOU(S1, chip).

### 3.2 position_state (broker SSOT 정합)
`sync_from_broker(broker.positions)` — broker(거래소 SSOT)와 add/update/remove 동기화(false orphan/mismatch 차단). 실청산은 broker/userTrades 직접 — position_state 는 재시작 SL/TP 참조. **atomic write(#17)**.

### 3.3 regime_state (hysteresis)
`propose(name, reason)`: 다른 regime 이고 dwell < min_duration(15분) 이면 기존 유지(flip-flop 차단). started_at 보존. wall-clock(lookahead 0). **atomic write(#17)**.

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa singleton lock SOTA("Nobody does pidfiles right"=flock) + atomic write → research.md.
- [x] ② 구조매핑 — 7파일 LIVE/DORMANT(본 §2).
- [x] ③ 정밀감사 — 리드 직접 read(singleton·position·regime) + researcher 1렌즈(전 7파일).
- [x] ④⑥ 검수 — Codex MCP(019eecc7): atomic_io 전환 ①~④ PASS·singleton TOCTOU real S1 확정.
- [x] ⑤ 보완 — position/regime atomic_io 전환(byte-identical) + atomic_io trailing_newline param. pytest 121 PASS.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #17.

---

## 5. 감사보고서 (S0~S3 · 리드+researcher+Codex)

**결론: S0=0.** singleton 정상경로 robust·regime lookahead 0·position broker SSOT 정합.

### ⭐ S1 × 2
- **#1 singleton stale-lock TOCTOU(chip task_18fce6db)**: 두 봇 동시기동+stale → unlink-recreate race → 더블인스턴스. flock 전환 권고(Codex 확정 real S1·flock 타당·chip 적절). 안전 인프라 = dedicated 슬라이스.
- **#2 비원자 write(보완 적용)**: position/regime non-atomic write_text → atomic_io 전환(SSOT 정합, byte-identical). Codex PASS·커밋가능.

### 기타 backlog
- dormant 3모듈(cooldown/exposure/session) 배선 vs 제거 = 대표님 결정 + SYSTEM_ARCHITECTURE.md:575-583 doc-drift(active 로 오기) 정정 · state 헬퍼 common 통합(S3) · position_state SSOT drift 빈도(봇ON).

> **인프라 2/7** — 다음 policy·ops·notify·ws·backtest(5 leaf).
