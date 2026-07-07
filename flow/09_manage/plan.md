---
type: design
status: active
updated: 2026-07-05
component: manage
tags: [crypto, manage, plan]
---

# 09_manage — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적). 구 flow/manage/manage/plan.md(#12) + monitor/plan.md(#13) distill.

## 개편 슬라이스
1. **불타기 되돌림 트리거 (죽은 swing_pyramid_pullback_pct 되살리기).** `config/settings.py:215 swing_pyramid_pullback_pct`(default 0.5%, engine 소비처 0=dead) 를 `pyramiding_engine.evaluate_addon` 에 배선 — 불타기는 1% 이익방향이 아니라 이익 중 되돌림 온 지점에서 추가(평단 개선). 테제 생존 + Σrisk 캡 + SL 평단상향 no-retreat 유지(마틴게일 아님).
2. **2차진입 duplicate guard carve-out.** `duplicate_position_guard.is_duplicate_entry`(08_risk 소유)가 사전계획 leg2·anti-martingale add-on 을 차단 안 하도록 carve-out — 사전계획/add-on 한정(반응적 물타기 영구금지). 계약은 08_risk 와 조율.
3. **승격 성적표.** SCALP→SWING 승격 시 style 전환 명시 기록(진입 태그 보존 + 보유 스타일 별도) — §7 latent 봉합. 승격 손절 = 익절분 방어+구조(본절 당김 금지).

## ⭐ 역행 결정로직 (GRADED §6.5 결정트리 distill)
```
포지션 역행(미실현 손실 진행)
├─ ① 테제 무효화?(invalidated_by_scenario: 구조 종가이탈 / 4H MSS flip)
│     └─ YES → 즉시 CUT(S4 live). scale-in·hedge 금지. ← 마틴게일 차단점
├─ ② 테제 생존 + 사전계획 scale-in 레벨(enter2) 도달 + 총위험≤예산 + 컷선이 레벨 아래?
│     └─ YES → SCALE-IN(계획 평단, Σrisk 고정). 단타 ≤1 / 스윙 ≤2~3.
│        ⚠️ "추가 직후 컷" 가능 위치(SL이 추가레벨 너무 가까움)=레벨 무효 → HOLD/CUT.
├─ ③ 테제 생존 + 외인 이벤트(FOMC/CPI/청산 cascade)가 구조SL 일시 위협?
│     └─ YES → HEDGE(⏸️보류 — one-way venue blocker). 재개=매매 안정화 후.
└─ ④ 그 외 → HOLD(구조SL/TP가 관리).
```
- **"물탔다 바로 손절" 방지 불변식**: scale-in 은 enter2 가 structural_sl *위*(enter1>enter2>SL 좌표 불변식) — 추가해도 컷까지 room. 추가 전 컷까지 거리 < 노이즈(min_sl_pct) 면 추가 무효(HOLD/CUT). 추가 후 SL → 평단 방향 상향(no-retreat).
- **불타기 vs 물타기 구분(G3 심층해부)**: `evaluate_addon`(pyramiding_engine.py:115)은 live-path 완전배선(scan.py:1069 + position_monitor:1263), ADDON=0 플래그만 off. **수익측 불타기만**(동방향 시그널 재발화 + R트리거 = anti-martingale). 손실측 규율 scale-in = 사전계획 resting leg2(P2)로만, 반응적 물타기 영구금지(test_p3 음성 lock). 둘 혼동 금지.

## 안전등급 · 검수
- 추가진입/헷지=entry-like order-path · 청산/SL=liquidation_logic 최고위험 → 슬라이스마다 `safety-reviewer`+`quant-reviewer`(REFUTE) + `/deep-review`+`/indie-review`. 마틴게일/손실2배 차단(무효화 시 추가·헷지 중단→CUT, unwind 트리거 없는 헷지 금지) 회귀가드 필수.
- SL no-retreat SSOT(base.py set_stop_loss, long ns>cf·short ns<cf) — 모든 SL write 경유. 승격 ×1.5 넓힘도 거부(sl_mutation_lock_enabled default ON). S0(실거래/kill/lookahead) 즉시차단.

## ✅ 완료 이력 (구 flow #12·#13 + ⑤ A→A' distill)
- **감사완료 S0/S1=0**(#12). SL no-retreat 홀드(최고 불변식)·carve-out SL-배타성·disaster backstop·kill 우회 0·reduce_only·lookahead 0·pyramiding Σrisk 안전·adopter 무방비 window 0.
- **보완**: tp_downward TP-vs-current-SL geometry 가드(Codex 적발 S2 — SL ratchet 후 손실측 TP 하향 차단, correct-by-construction, test 3건). ⭐리드 자급 disproof 가 틀림(initial vs ratcheted SL 혼동) → Codex concrete repro 로 reachable 입증(독립성 가치 실증).
- **⑤ A→A' 완료**(Codex xhigh S0/S1=0): ⑤-S0a(scenario_type carry `f5cc16d`)·S1(무효화 predicate `87bcd60`)·S2(LLM 주입 `06d5323`)·S3(TP enforce)·P1(무효화 reason archetype). P2 종가 사이드카(c03349b, wick 과발화 제거)·P3 CVD flow(4ad7bfc)·P4 archetype 라우팅(7335a53) observe.
- **⑤-S4 무효화청산 enforce**(3ccafc1): would_thesis_exit→reduce_only 전량청산, 종가확인(closed_close)=wick 단발 청산 차단. mode 토글 default observe. Codex /codex-safety S0=0.
- **⑤-S5 구조 SL backstop enforce**(5985036): structural_invalidation ∓ buffer×ATR → set_stop_loss(no-retreat), S4 직후·SL-hit 前. catastrophe backstop(buffer 너머=wick-hunt 면역). **대표님 GPT 독립검수=조건부승인** + Codex /codex-safety S0=0. buffer 0.5×ATR(Stage2 cohort 0.5/0.75/1.0). 활성=대표님 mode 플래그.
- **preset_safety 복구**(#13): pair-matching id-map(구 0 매칭→313 복구, Codex 실증) + lookahead now-bound + daily-agg Sharpe. 권고전용·봇 미배선.

## 떠돌이 dormant 녹이기
- **`CRYPTO_ADDON_ENABLED`=0**(불타기) → §b 규율(Σrisk캡·테제생존·총qty≤2×·SL 평단상향)과 함께 live 통합(그냥 켜기 아님 — 규율이 없어서 떠돌던 것).
- **`swing_pyramid_pullback_pct`**(dead config) → 개편 슬라이스 1(되돌림 트리거)로 소비 배선.
- 데이터반증/미검증 정당 OFF(Stage-2 cohort): `CRYPTO_EXIT_VOL_CHANDELIER/PARTIAL/MAXHOLD`×3 — §d 스윙 인내 규율과 함께 bot-ON cohort 재평가.

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `flow/manage/manage/plan.md`·`research.md`(#12) — 출구머신 감사 + position management SOTA + tp_downward 가드 보완.
- `flow/manage/manage/POSITION_MANAGE_REDESIGN.md`(아카이브 git `e67614a^:flow/manage/manage/POSITION_MANAGE_REDESIGN.md`) — ⑤ A→A' 설계 SSOT(시나리오 기반 동적관리, 소비/라우팅 층).
- `flow/manage/manage/S5_STRUCTURAL_SL_ENFORCE_SPEC.md`(아카이브 git `e67614a^:flow/manage/manage/S5_STRUCTURAL_SL_ENFORCE_SPEC.md`) — 구조 SL enforce 스펙(대표님 GPT 조건부승인).
- `flow/manage/monitor/plan.md`·`research.md`(#13) — preset_safety 전략-건강 모니터 + ⑤ running log.
- `flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md` §b(scale-in)·§c(hedge 보류)·§d(style 차등) — 관리 부분(§d 설계 차등표 = research.md 흡수 완료 2026-07-05 P0-1b, 아카이브 git `e67614a^:flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md`).
- `flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md` §1(규율 scale-in)·§6.5(역행 결정트리) — 관리 부분(아카이브 git `e67614a^:flow/GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md`).
- `flow/learn/ai_native/plan.md`·`research.md` — HEDGE_SMALL·ADD_PARTIAL LLM 관리 규율 부분(자가발전 학습은 10_learn).

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** SL no-retreat·무효화 청산(S4)·구조 SL backstop(S5) enforce 스택 = 감사 "장애복구 강" 판정의 기둥. 기존 3슬라이스 유효.
- **LLM 스탠스 확정(외부 합의 — research.md 2026-07-05)**: proposer(LLM 제안) + 결정론 가드(action_executor: staleness·drift cap·SL-retreat 방지) 구조는 2025~26 학술 권장과 **정확히 일치**. → multi-agent debate 류 **확장 기각**, 방향 = 가드 완결성 강화만. LLM 알파 백테 주장(FinMem/TradingAgents류)은 hype 실증(cutoff 이후 Sharpe 51~62% 붕괴) — 인용 금지.
- **P2 probe**: ① LLM 컨텍스트 시점정합(news publish-time vs ingest-time·회고 memory Oracle Fallacy) = lookahead **S0 후보** → `/deep-review learning-loop`(10_learn 공동) ② ~~binance_virtual 재시작 시 거래소측 STOP/TP 재무장 여부(미확인)~~ → ✅ **확정(2026-07-07 probe)**: 재시작 재발주 없음·거래소 algo 잔존(PERSISTS_ON_EXCHANGE), 봉합 = boot re-arm(GAP-A/B). 계약·잔여 uncertain(demo-fapi algo 서버측 TTL 라이브 probe) = `flow/infra/state/plan.md §6`.
- **F9 (P3-3)**: 승격·불타기 사이즈증가 → 08 재통과 훅의 09쪽 배선 — **불타기 ON(dormant 녹이기) 전 선결**. F1(청산버퍼-SL 게이트)과 결합 시 증폭 리스크라 순서 고정: F1 → F9 → ADDON ON.
- **모델 티어**: 역행 결정로직·헷지 재개 판단 = Fable · 구현 = Opus · REFUTE = Opus 하한 + 청산·SL 거동변경분 **Fable 상향**(§7-0 고위험 적대검수).
- **P0-1b 흡수분 후속 의무(위험요소 해소 귀속)**: §d 스타일 차등표(research.md §d — RR플로어·add캡·테이퍼·컷규율·time-stop)는 **문헌 prior 수치**다 — 개편 슬라이스 1(불타기 되돌림 트리거)·Stage-2 cohort 정합 착수 시 **§d 수치를 함께 실측 보정**한다(자의적 하드코딩 금지 0-A, design-first-data-last). 06 잔여 상세(STYLE/TF 원본) 흡수는 06 슬라이스 1 lock 준수.
