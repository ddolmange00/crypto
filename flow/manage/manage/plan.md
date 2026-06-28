# manage/manage — 포지션 관리·청산 엔진 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #12 leaf 완료(2026-06-22). engine 미러 = `engine/manage/manage/` (5,611 LOC, 20+ 파일).
> 자료조사·감사 = [research.md](research.md). ⑤ 설계 SSOT = `flow/manage/manage/POSITION_MANAGE_REDESIGN.md`.
> **상태: ✅ 감사완료 — S0/S1=0. 보완=tp_downward TP-vs-SL geometry 가드(Codex 적발 S2, 수정·검증).**

---

## 1. 목적

**진입 후 보유~청산까지 포지션 생명주기 관리.** `Observe→…→Execution→[Manage]` 의 마지막 단. `position_monitor.check_and_act` 가 매 틱 엄격 우선순위로 출구 판정: 파산 backstop → 보호 SL → 타임스톱 → TP/트레일/BE → 부분익절 → 승격/불타기. **출구 = 항상 reduce_only + risk_gate 경유**(직접 broker 금지). SL = no-retreat ratchet(절대 안 넓힘).

---

## 2. 구조도 (20+ 파일)

```
engine/manage/manage/
├── position_monitor.py (1834)  ★ check_and_act 출구머신(우선순위) + _close_full(protective_sl 생산자) + ghost-drop 회계
├── [SL/트레일/BE]
│   ├── chandelier_stop.py (304)   ATR×mult 트레일 (set_stop_loss ratchet)
│   ├── breakeven_r.py (290)       R-multiple BE 이동 (fee-aware)
│   ├── stop_tighten_guard.py (105) 조기 SL 타이트닝 게이트
│   └── style_manager.py (366)     SCALP→SWING 승격(SL 넓힘은 lock 거부)
├── [TP]
│   ├── dynamic_tp_reanchor.py (194)  TP2 바깥 ratchet(BE 확보 후)
│   ├── tp_downward.py (97)        EXHAUSTION TP 하향 ★SL 가드 추가(#12)
│   ├── partial_exit.py (194)      TP1 부분익절(SL→BE atomic)
│   ├── pre_tp_profit_trail.py (115)·pre_tp_giveback.py (181)·pre_tp_trail_defer.py (100)  pre-TP 트레일/되돌림
├── [타임/배리어]
│   ├── triple_barrier.py (368)    상단/하단/시간 배리어
│   └── adaptive_time_stop.py (162) 엔진별 타임스톱(RUNNER 연장)
├── [분류·라우팅·입양]
│   ├── persona_classifier.py (339)·exit_route_prior.py (140)  persona·출구 라우팅(observe)
│   ├── pyramiding_engine.py (227) 불타기(Σrisk heat 캡)
│   ├── reverse_exit.py (152)      반대신호 청산(reduce_only+gate)
│   └── position_adopter.py (239)  거래소 고아 포지션 입양(SL 부여)
```

---

## 3. 핵심 알고리즘

### 3.1 출구 우선순위 (check_and_act, position_monitor.py:231-1293)
1. **MAX_LOSS_R backstop**(:333-345, 절대 -2.5R, protective_sl=True) — should_block_exit 위.
2. **ALL_BLOCK protective SL carve-out**(:352-366, SL-breach, protective_sl=True) — 파산선 사수.
3. triple-barrier/adaptive **타임스톱** · vol_state max-hold.
4. **TP 하향**(tp_downward, observe default, ★SL 가드) · would_manage_route(observe).
5. **SL hit**(HARD/TRAIL/BE) — `_sl_hit_now`(:655) → _close_full.
6. dynamic TP2 reanchor · **TP2** · **TIME_STOP**.
7. **TP1 partial**(SL→BE atomic, _be_sl precompute → _close_partial be_stop_loss=).
8. SCALP→SWING 승격 · 불타기 · Chandelier 트레일.

### 3.2 SL no-retreat SSOT (base.py:300-330 set_stop_loss)
per-position RLock 하 long `ns>cf` 만·short `ns<cf` 만 write. 4 write 경로(chandelier/BE/giveback-enforce/partial-BE) 전부 `update_position_sl_ratchet`→set_stop_loss 경유. **ratcheted SL 절대 안 넓힘** — promote ×1.5 넓힘도 거부. `sl_mutation_lock_enabled` default ON.

### 3.3 ★ tp_downward TP-vs-SL geometry 가드 (#12 보완)
EXHAUSTION(추세 죽음+이익확보 fav≥1R)에서 TP 를 mark 쪽으로 당겨 확보. candidate=mark±0.5ATR. **가드**: candidate 가 mark 너머(`>mark` long)+old_tp 안쪽(하향)+**SL 이익측**(`>stop_loss` long·`<stop_loss` short). SL ratchet 으로 current SL 이 mark 위로 올라간 1-cycle window 의 손실측 TP 하향 차단. default observe(enforce 데이터 후).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa position-management SOTA(R-multiple partial·BE-after-partial·trailing·constant-max-loss) → research.md.
- [x] ② 구조매핑 — 20+ 파일 기능군(본 §2).
- [x] ③ 정밀감사 — 자급 3렌즈(exit core/stop-trail-TP/classification) + 리드 직접 read(no-retreat·carve-out·reduce_only 불변식 grep).
- [x] ④ 검수 — Codex MCP(019eec15): S0/S1=0 HOLDS, ⭐tp_downward S2 적발(리드 disproof 반증).
- [x] ⑤ 보완 — tp_downward SL geometry 가드(pure function correct-by-construction) + 라이브 호출부 배선 + test 3건.
- [x] ⑥ 재검수 — Codex MCP(019eec1e) 5/5 PASS(정확·과차단없음·하위호환·완전). pytest 14+manage 회귀 PASS.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #12 갱신.

---

## 5. 감사보고서 (S0~S3 · 3렌즈 + Codex MCP)

**결론: S0 = 0 · S1 = 0.** SL no-retreat 홀드(최고 불변식)·carve-out SL-배타성·disaster backstop·kill 우회 0·reduce_only·lookahead 0·pyramiding Σrisk 안전·adopter 무방비 window 0.

### ⭐ 보완 — tp_downward TP-vs-current-SL geometry 가드
Codex(독립 2차모델)가 적발한 S2(enforce 시 ratchet-SL 너머 손실측 TP 하향). **리드 자급 disproof 가 틀림**(initial vs ratcheted SL 혼동) → Codex repro(mark=109·SL=110→TP 109.5<SL)로 reachable 입증. pure function 에 `stop_loss` 가드 추가(correct-by-construction), 라이브 배선, test 3건. Codex 재검수 5/5 PASS. **= 대표님 "독립성이 가치" 실증(self-stack 맹점 공유, Codex 가 보완).**

### Codex 판정 — S1-uncertain 해소
ghost-drop 회계·adopter stale = **S1 아님**(userTrades SSOT+bounded exclusion+estimate 격리 / adopter 는 상류 #11 reconcile 책임). 코드변경 불요.

### backlog (S2/S3)
pyramiding 정책 이원화(단일 AddonDecision, order-path) · TIME_STOP runner 절단(cohort) · lock-OFF 회귀테스트 · dead property.

### ⑤ A→A' 다음 단계
시나리오 기반 동적관리(소비자측 MISSING). **⑤-S0a(scenario_type producer carry)=observe-safe 자율-ready 선결**(order-path dataclass=별도 Codex 슬라이스). R-multiple 사다리·RUNNER SSOT 통합·pyramiding 단일화 전부 codex_required. [[project_blended_avg_rr_gate]] 평행(④ 진입 라우팅 ↔ ⑤ 출구 라우팅).

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §b scale-in + §c hedge 녹이기 (2026-06-28)
> 방향=**기존 pyramiding/관리 업그레이드 + 잔존 dormant 규율 통합**(분리 신설 아님). deep-spec §b·§c·§6.5 결정트리.

**기존을 어떻게 업그레이드:**
1. `pyramiding_engine.py`(anti-martingale 불타기, persona별 SWING 3leg/SCALP 1leg/REVERT·COUNTER 금지 — 이미
   §d prior 와 일치) — **손실측 규율 scale-in 분기 추가**(현 수익측 불타기만): 테제 생존(`invalidated_by_scenario`
   =False) + 사전계획 레벨(enter2) + 총위험≤예산일 때만. = §6.5 결정트리의 SCALE-IN 가지.
2. `position_monitor.py`(check_and_act) — §6.5 결정트리 배선: 무효화→CUT(S4 live 재사용) / 계획레벨→scale-in /
   이벤트→hedge / else→hold. 기존 S4(무효화컷)·S5(구조SL)가 CUT 가지 토대.
3. **헷지 생애주기(§c)** — 기존 `action_executor HEDGE_SMALL`(LLM)을 결정적 트리거로 보강(flow/learn/ai_native 평행):
   이벤트-스코프 부분헷지(HR 0.3~0.5)·unwind 필수·무효화 시 CUT. monitor 관리액션으로 승격 검토.

**⭐ G3 심층해부(2026-06-29 — 불타기 vs 물타기 구분):** `pyramiding_engine.evaluate_addon`(:115)은 **live-path
완전배선**(scan.py:1069 + position_monitor:1263), `is_addon_enabled()` 플래그(ADDON=0)만 off. 단 **수익측 불타기만**
(동방향 시그널 재발화 + R트리거 = anti-martingale, 이긴 포지션 추가). **대표님 "물타기"(손실측 평단)는 미구현** —
evaluate_addon 에 손실측 분기 없음. 즉: ① 불타기 = 켜기준비됨(저위험, P3 플래그+규율확인) ② **물타기 = §b 신규 분기**
(테제생존[invalidated_by_scenario=False]+사전계획 enter2+Σrisk캡, 위험 → 신중 설계). 둘을 혼동 말 것.

**🔌 떠돌이 dormant 녹이기(이 pkg):**
- **`CRYPTO_ADDON_ENABLED`=0**(docstring "paper 검증 후 활성화"=대표님 금지한 '검증후켜기' 떠돌이) → §b 규율
  (Σrisk캡·테제생존·총qty≤2×·SL 평단상향)과 함께 **live 통합**(P3). 그냥 켜기 아님 — 규율이 없어서 떠돌던 것.
- 이미-판정(데이터반증/미검증 정당 OFF, Stage-2 cohort): `CRYPTO_EXIT_VOL_CHANDELIER/PARTIAL/MAXHOLD`×3 —
  exit 변동적응(방향 미검증). §d 스윙 인내 규율과 함께 bot-ON cohort 로 재평가(켤지/삭제).

**안전:** 추가진입/헷지=entry-like order-path → P3 슬라이스마다 /codex-safety+/codex-quant + 2-lens REFUTE.
마틴게일/손실2배 차단(무효화 시 추가·헷지 중단→CUT, unwind 트리거 없는 헷지 금지) 회귀가드 필수.
**상태:** ⬜ 계획(P3 scale-in·P4 hedge). ADDON dormant=규율 통합 시 졸업(떠돌이 종결).
