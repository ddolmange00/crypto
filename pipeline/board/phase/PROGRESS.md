# Phase PROGRESS — 현행 진행 보드 (CRYPTO_PROJECT)

> **활성 진행상태 SSOT**(2026-07-06 PHASE_STATUS 은퇴 승계). 설계·목표 아키텍처·로드맵(P0~P6)·안전 불변식 =
> `flow/SYSTEM_FLOW_MAP.md`(단일 권위). 컴포넌트별 상세 = `flow/<NN_component>/{structure,plan,research}.md`.
> 완료 로그 = [DONE](DONE.md) · 디테일 포인터 = [DETAIL](DETAIL.md). 이 파일 = "지금 어디까지 왔나 + 다음"만.
> 작업 방식(Stage1 이론완성→Stage2 데이터튜닝, 슬라이스 절차) = SYSTEM_FLOW_MAP Part D 운영도리 + `docs/governance/`.

## 컴포넌트 진행 (10-spine — 상세=SYSTEM_FLOW_MAP Part A-2·C)

| # | 컴포넌트 | 상태 | 다음 |
|---|---|---|---|
| 01 | [observe_market](../../../flow/01_observe_market/) | ✅ A→A′ | regime SSOT 단일화·BTC앵커·소진축 |
| 02 | [observe_symbol](../../../flow/02_observe_symbol/) | ✅ 라이브 | rate governor(심볼확장 선결) |
| 03 | [levels](../../../flow/03_levels/) | ✅ 좌표 SSOT(1-a~1-e) | style별 squeeze/min_sl 분기 |
| 04 | [strategy](../../../flow/04_strategy/) | 🔶 S1~S5 ✅(S5 07-07) | S6 lifecycle · S7 S-fire · TrendInitiation 소속(성적표 데이터 후) |
| 05 | [scenario](../../../flow/05_scenario/) | ✅ ZONE+STEP4+EV Stage-1 | 신호엔진 7군 재배치·좌표정밀화 |
| 06 | [reactive](../../../flow/06_reactive/) | 🔶 WS 라이브 | 정식화 4슬라이스 |
| 07 | [entry](../../../flow/07_entry/) | 🔶 EV Stage-1+2 ✅ · probe 5건 ✅(07-07) | 분위수 등급 정밀화·Stage-2 WR 실측 |
| 08 | [risk](../../../flow/08_risk/) | ✅ 청산버퍼(P1)·F9 재검증 ✅·DD-taper ✅(07-07) | 전략 risk budget(성적표 데이터 후)·F4(다심볼 전) |
| 09 | [manage](../../../flow/09_manage/) | ✅ ⑤ A→A′ | 불타기 되돌림·dup carve-out |
| 10 | [learn](../../../flow/10_learn/) | ✅ WFA 게이트 · S5 rollup ✅(07-07) | WFA sign-off |

## 지금 무엇을 하고 있나 (2026-07-07)

- ✅ **P2→P6 완주 루프 종결(2026-07-07, Fable 지휘 + opus/sonnet 3-티어, 커밋 19건)** — P2 probe 5건 전건 확정 →
  재무장 봉합 → P3-①seam·②S5·③F9·⑤DD-Kelly → P4 완주(Slice-1·2·3a·3b — F2 해소) → P5 완주(F3·F6·F7·F10·계약) →
  P6 F8 재판정 집행. 검수 = deep-review 42agents·Fable REFUTE 3회·2-lens 다수·indie 병행 — **전 라운드 S0=0**.
  증거 = [session_20260707](../../results/session_20260707_p2_uncertain_probes.md).
- **재개 조건 lock(대기성 잔여)**: ①Stage-2 WR 실측(paper 표본 축적 후 → EV 문헌값 0.40 복귀 판정) ②P3-④ 전략 risk
  budget(by_strategy 성적표 데이터 충분 시 — 오늘 배선돼 축적 시작) ③P3-⑥ F4 상관 heat(다심볼 확장 전) ④P4 Slice-2c
  (leg2 scenario)·prior 검증 ①승격(scenario-path 검증 런 후) ⑤P6 F5(다거래소 결정 시)·F11(해당 함수 터치 시).

- ✅ **추세 스캘핑 진단 + L1+L2 구조완성**(07/05 EV Stage-2 P2 후속) — HTF 정렬 게이트(Scalp1m/Alma/Day5m) +
  scalp TP resolver SSOT + momentum fee floor. 2-lens S0=0, pytest 6009. 상세 =
  [session_20260706](../../results/session_20260706_trend_scalp_rootcause_diagnosis.md).
- ✅ **문서 거버넌스 정리**(2026-07-06) — PHASE_STATUS 은퇴→SYSTEM_FLOW_MAP+본 보드 단일화, 작업방식→docs/governance/,
  완료문서→superseded, STRATEGY_LAYER_DESIGN(중복본) 삭제.

## 다음 (대표님 방향 대기)

- ⭐ **마감 순서 확정(대표님 2026-07-12)**: ①~~Wave 5~~ 🏁 **완주(2026-07-13)** — engine/ 트리 소멸(S0~S9, 커밋 c39ea0d·8d54805~710c2d9 · AST-identical 증거 전 슬라이스 · crash-window 4건 봉합 · 매 슬라이스 pytest EXIT=0+재기동 8회 Boot audit OK. 기록=flow_V2/08_infra_ops/result.md) → ②전략 알파 구현(알파 팩토리 루프 가동 — **다음**) → ③**텔레그램 알림 포맷/UI 정비 + 오류 sweep**(유령 포지션 사건의 "Binance 서버" 오해문구類 전수 점검 — 개별 문구는 0aad3ad 선봉합됨. + W5 defer: O-6 소속 재배치 4건·docstring 구경로 정리·백서 01/05/08 정오표·news_classifier 배선/삭제 판정) → ④**대시보드 스톡봇에서 분리 → 크립토 전용 버전**(현행 = STOCKBOT_V3(9101) passthrough, [[project_dashboard_arch]]) — 여기까지가 마무리.

- ⚠️🔴 **[최우선·루프] 손익 비대칭 방식 개편 (대표님 2026-07-08 지시)** — 큐 SSOT = [session_20260708](../../results/session_20260708_pnl_asymmetry_slices.md). 다음 세션 `/loop` 진입:
  - **B-0 (도리 위반 시정 최우선)**: 이번 세션이 방식 개편을 **env 토글/중복 함수**로 한 위반 3건을 **코드 교체**로 전환 — ①`CRYPTO_PERSONA_SL_WIDEN_ONLY` env→persona 조임 방식 코드 교체 ②`CRYPTO_COMBINED_MULT_FLOOR`/`MAX_RISK_PER_TRADE_PCT` env→Kelly scout 나선 방식 코드 교체 ③`compute_structural_trail_candidate` 중복함수→기존 pre_tp/chandelier ATR 방식을 구조 방식으로 교체. **env=무기/전략 on/off만·방식개편=코드교체·중복금지**([[feedback_no_env_toggle_for_system_redesign]]). 봇 현재 잘못된 env 라이브 중→시정 후 재기동.
  - **B(구조 트레일)→D(불타기 pyramiding 조건부)→E(단타→스윙 승격)** 순차. 각 코드 교체 + 2-lens REFUTE + pytest + forward.
  - **유지(정당)**: [A] risk_submit 전 포지션 mark 공급(코드수정) · `_swing_extreme` SSOT 추출. 진단 데이터(payoff 0.68·배율 Kelly scout 0.125 붕괴·leg2 체결0) 전부 실측 확정.
  - 09 manage 상태 = 트레일 ATR→구조 방식 개편 착수(B-1 primitive 완료·미배선).
- **Stage-2 실측**: 봇 ON → L1 게이트 後 추세 WR 재측정 → EV 문헌값(PRIOR_TREND 0.40) 복귀 판단.
- **P3 되먹임 봉합**(SYSTEM_FLOW_MAP Part D): OrderRequest seam·S5 by_strategy rollup·F9 재검증 루프·전략 risk budget·DD↓Kelly.
- ~~미해결 S2: EV p_win venue 소스=binance_virtual(가짜SL)~~ → ✅ L3-b/T5 해소 확인(2026-07-07 — `resolve_learning_venue` paper 고정, trade_logger·attribution·data_rollup·win_prior 전 경로 실배선 grep 검증).
