---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, stockbot, transfer, scenario-first]
---

# 04 · 스톡봇 설계 이식표 (대표님 "스톡봇 프로젝트 참고해도 좋다")

> 조사 = research/research-lead(opus) 읽기 전용, 문서만(스톡봇 코드·프로세스·DB 미접근). `SB` = `C:/Users/ddolm/orca/stockbot-v3`. 읽은 것: `SB/STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/STR.md`·`plan/impl/IMP-40-LIFECYCLE.md`·`research/lab/GPT_FEEDBACK/GPT_GOAL/{00,02,03,04,12}`·`GPT_DECISION_HANDOFF`·`GPT_DATA_INTERPRETATION_HANDOFF`·`GPT_5_PACKAGE_CHALLENGE`·`docs/research/2026-09-15-s2b/{r6,r1}`·`aibrain/research/github_2026-06-14/{05,01,06}`·`strategies/packages/S04_SWING_BREAKOUT/1.0.0/strategy.toml`·`strategies/schema/strategy_package.v1.json`. `stockbot-v3-gpt/STRATEGY.md`는 샘플 대조만(동일).
> 결론: 대표님 구상과 스톡봇 목표 설계는 구조가 대부분 같다. 다만 스톡봇은 **롱 전용**이라 지지 이탈·돌파 실패 숏은 새로 만든다. 문서 수치 대부분 `[prior]`/`[U]`라 값은 가져오지 않는다.

## A. 스톡봇 판단 파이프라인
- 문서상 현행: Universe → 품질 → 유동성 → Scan → Candidate(A/B/C) → Scenario(진입·손절·목표·무효화 좌표, 큐) → Entry(활성화→감시→확인→등급→사이징→리스크→결정) → Execution(shadow) → Position → Journal → Learn (`SB/ARCHITECTURE.md:29-33`).
- 목표 최단 경로: Candidate → Scenario → Entry Condition → Capital/Loss-at-Invalidation → Safety → Execution (`ARCHITECTURE.md:17`, `GPT_GOAL/00_MASTER_MAP.md:29,35`).
- 목표 Rust 타입: `Candidate`·`ScenarioRevision`·`CompiledStrategy`·`EntryState{Watch,Armed,Triggered,OrderPending,Active}`→`EntryDecision{Wait,Arm,Trigger,Invalidate}`·`CapitalRequest`·`OrderIntent`·`PositionLot`·`PositionIntent` (`IMP-40-LIFECYCLE.md:77-109,175-189,265-273,295-300`).
- 시장 문장 문법 `ENTITY + HORIZON + PRIMARY_TF + STRUCTURE + RELATIONSHIP[] + TRANSITION_SEQUENCE[] + CONTEXT[] + EVIDENCE[] + MARKET_CONDITION[]` (`STRATEGY.md:109`).

## B. 주제별 이식표 (`[목표]` 표시 항목은 스톡봇도 미구현)
| 주제 | 스톡봇 규칙 | file:line | 판정 | 크립토 v3 반영 |
|---|---|---|---|---|
| TF 위계 | `PRIMARY_TF/CONTEXT_TF/TRIGGER_TF` 3분할, 상위 TF는 종가 때만·하위는 봉 마감마다·구조 불변이면 DELTA만. "4H 폐기"(주식 결정) | `STRATEGY.md:115`, S04 toml:95-97 | 조건부 | OBS-02(4H 유지) |
| 판단 주기 | "판단은 봉·구조 그대로 — 스트림은 집행 정밀도만"(W2-1 실사고: 분봉 노이즈로 +87초 스톱 이동) | `ARCHITECTURE.md:96`, r6:409 | 이식 | §1 설계 원칙 |
| 레벨 | 존 + 강도·터치·거부·역할전환 메타. 상위 TF 레벨 = 하드 게이트가 아니라 상태(`APPROACHING_HTF_RESISTANCE/HTF_RETEST_HELD/HTF_REJECTED/OPEN_SPACE_ABOVE`) | `STRATEGY.md:111-112`, 02_SCANNER:53,57 | 이식 | OBS-04·05 |
| 손절 기준 | 돌파 손절 = `base_low`(멀티TF 최근접 지지존 하단), ATR 하한은 넓히기만, 근접도 = 존 폭 ×2 | `STRATEGY.md:189`, r6:94, 01_chart_analysis:78,92 | 이식 | MGMT-05 |
| Family 8종 | F01 추세지속·F02 돌파지속·**F03 돌파실패**·F04 눌림·**F05 구조붕괴**·F06 반전·F07 레인지·F08 회복 + UNRESOLVED. 전이 `APPROACH/TOUCH/TEST/BREAK/ACCEPT/RETEST/HOLD/REJECT/RECLAIM/FAIL`. **BREAK 즉시 Family 변경 없음 → PROVISIONAL → ACCEPT 때 COMMIT** | `STRATEGY.md:113,118,153` | **이식(핵심)** | OBS-05 BROKEN_PROV, T33 |
| 레짐 | 필터 아닌 사이징 곱수(0.6/0.8, 하한 0.5, 0 금지) | `STRATEGY.md:105` | 조건부(값 prior) | RISK-00 정렬 배수 |
| 시나리오 좌표 | entry·stop·target·invalidation(가격+어휘)·wait·expiry 6축, 전부 진입 전 결정, 불변 revision | `STRATEGY.md:187,195,152` | 이식 | SC-CORE |
| 발화 직전 재확인 | Entry 직전 Primary Family ∈ `eligible_families` 아니면 WAIT/NO_ENTRY | `STRATEGY.md:147`, GPT_DECISION_HANDOFF:5-13 | 이식 | 카드 TRIGGERED 조건 |
| 충돌 | 종목×구조×지평당 Primary Family 1, "lot당 관리자 1·조언자 N". 동시 성립 선택 규칙은 "토론 필요" | `STRATEGY.md:118,150`, 02_SCANNER:21-25 | 조건부 | 짝 카드 + 주/부(STATE-03) |
| Entry 상태 | `WATCH→ARMED→TRIGGERED→STARTER_PENDING→STARTER_FILLED→ADD_ELIGIBLE/INVALIDATED/EXPIRED` | `STRATEGY.md:209`, 03_ENTRY:9 | 이식 | SC-CORE 상태 |
| 돌파 기하 | ×1.03 IMMEDIATE, +0.5% wait, 초과 QUEUE(지정가=트리거); 눌림 = 지지존 상단 1% 안 resting LIMIT; 판정 PASS/FAIL/**NA(부재 = PASS 아님)** | `STRATEGY.md:204-205`, r6:226-227 | 이식(수치 prior) | EXEC-00 |
| 추격 강등 | VI·점심·상한가·RR<2·후행 섹터 | r6:222-224 | 비이식(RR<2만 후보) | — |
| 호가 지정가 | 잔량·스프레드로 호가 선택, 유효 창 밖 회수, "체결을 발명하지 않는다"; 백테 터치=체결 금지 | `STRATEGY.md:427,387` | 이식 | EXEC-00 |
| 무효화 | 무효화 ≠ 가격 손절, ≥1 필수, 어휘 `trigger_level_break_intraday/structure_break_intraday/rvol_collapse`, 판정 YES/WATCH/DISCARD | `STRATEGY.md:147,190,187`, toml:113-123, GPT_5:69 | 이식 | SC-CORE 무효화 3층 |
| 선제 손절 | 연속 3회 관측가 < 구조 ∧ RVOL ≥ 1.5; 종가 확정 이탈; 악재 공시 즉시 | `STRATEGY.md:264` | 조건부/비이식(공시) | emergency 층 |
| 분할 진입 | 스타터 1/3 즉시 → 본진입 2/3, 2·3차 = 사전 하위 구조 resting LIMIT, 가격 하강 ∧ 수량 비증가, 단일 계획 손절, 총 1R, `MAX_TRANCHES=3`, 갭 관통 시 leg 폐기 | `STRATEGY.md:211-218` | 이식 | RISK-00 단계 |
| 사다리 좌표 | leg1 = max(최근접 구조, 앵커−0.5ATR), leg2 = max(2번째 구조, 앵커−1.0ATR), 되돌림 59% 클램프, 67% 무효, "구조 0이면 ATR로 날조 금지" | `STRATEGY.md:220`, r6:103-113 | 이식(수치 prior) | SC-CORE 단계(실구조만) |
| 불타기 | MFE ≥ 1.0R ∧ 신고가 ∧ 최대 3 ∧ 직전 × 0.5 ∧ conviction ≥ 1.2; `new_stop = raise_only(current, new_avg − 총1R/new_qty)`; **미체결 사다리 먼저 회수**; 손실 중 추가 불가 | `STRATEGY.md:262,265`, r6:411-421 | **이식(수학)** | MGMT-03 |
| 시나리오형 불타기 | "돌파 후 리테스트 확인 시 추가" 객체는 미발견 | — | 신규 | MGMT-02 ① |
| TP 사다리·러너 | S04 = 1R·25% / 3R·33% / trail 2R(chandelier 3); 눌림 = 1R·60% / 1.5R; "우측꼬리 보존이 수익원" | `STRATEGY.md:84-87`, r6:164 | 구조 이식(값 prior) | MGMT-04 |
| 트레일 | max(고정 1R, 고점−3ATR, 확정 스윙저−0.3ATR), 올리기만, 확정 봉에서만, MFE ≥ 0.5R부터; giveback 40% | `STRATEGY.md:257-258` | 이식(giveback은 미채택) | MGMT-04·05 |
| 지평 도달 | 기계적 청산 아닌 Scenario Review(EXIT/HOLD-RENEW/REDUCE/새 시나리오) | 02_SCANNER:80 | 이식 | MGMT-02 |
| 손절 이동 | 올릴 수만(`current_stop < initial_stop` 오류). 본절 = 구조 1순위, MFE ≥ 0.75R 폴백. **0.35R 고정 본절 폐지** | `STRATEGY.md:253-254`, IMP-40:302-306 | 이식 | MGMT-05 |
| 버퍼 드리프트 | 0.5ATR(§7-1) vs 0.4ATR(사이저) | `STRATEGY.md:236,252` | 조건부 | PARAM-00 단일값 |
| 재진입 | Horizon 종료 후 연장 금지, 새 인스턴스·provenance 단절, 만료 id 부활 금지, 청산 후 논지 살아 있으면 WATCHLIST | 02_SCANNER:76-79, `STRATEGY.md:151,193` | 이식 | MGMT-06 |
| 쿨다운 | 손절 후 같은 레벨(0.3 ATR) 30분 차단, 방향별 | 05_entry_exit_scenario:53-58,229-237 | 조건부(미구현 아이디어) | 미채택(새 사건 = 새 카드) |
| 물타기 | 계획 사다리 외 추가매수 0 | `STRATEGY.md:263` | 이식 | MGMT-03 금지 조건 |
| 자본 | 1R = 0.5% NAV × 등급(A1.5/B1.0/C0.5), `qty = floor(자본×risk%×mult/(entry−stop))`, mult 0.25~2.0 | `STRATEGY.md:224,230` | 조건부 | RISK-00(1% 승계) |
| 예약 | `FREE→PLANNED→CONDITIONAL_RESERVE→DEPLOYED`, 2·3차 = 조건부 청구권, "Risk budget이 Scenario를 만들지 않는다" | `STRATEGY.md:30,241`, 12_CAPITAL:6-12, 00_MASTER:30 | 이식 | RISK-00 |
| 시드 | 월 입금 `CAPITAL_DEPOSIT`, flow-adjusted 곡선 | `STRATEGY.md:32` | 조건부 | 해당 시 |
| 손실 장치 | 5종 차단→표시 강등, 레버리지 1.0, 계좌 독립 | `STRATEGY.md:36,292-306,29` | **비이식** | AGENTS 킬스위치·D-8 |

## C. Strategy Package 스키마
- 10절(`STRATEGY.md:133-145`, GPT_5:6): identity/version · data_contract(required/optional/forbidden/unknown_policy) · discovery · scenario · entry · capital_request · position_policy · exit_policy · execution_requirements · validation_contract.
- toml(`S04_SWING_BREAKOUT/1.0.0/strategy.toml`): `[discovery]` axis·primary_tf·context_tf[]·trigger_tf[](:93-97) · `[scenario]` horizon·policy_version·entry_opportunities[]·`[scenario.coordinates]` entry/stop/target/wait_label/expiry·`[[scenario.invalidation]]` kind/spec(:99-123) · `[entry]` can_arm·can_trigger·invalidate·trigger_tf·eligible_families(:125-130) · `[capital_policy]` RISK_BASED|TARGET_WEIGHT(:132-136) · `[position_policy]` tp1_r·fraction·tp2·trail_r·chandelier_atr·stop_rule·breakeven_fallback_mfe_r·time_stop·holding_limit(:140-152) · `[exit_policy]` priority 14단(:158-173) · `[execution_requirements]` order_types·chase_cap_pct·cancel_on_kill(:175-179). 스키마 필수: scenario·coordinates·invalidation·entry(json:90-248). 현재 컴파일 결과 "결정론 거부"(입력 생산자 부재, toml:3-9).
- 불변식 15(GPT_5:65-80): RISK_BASED는 손실 정의 없이 컴파일 불가·invalidation ≥ 1·revision 불변·보유 상한 = Position, 지평 = Scenario·보호 청산 ABSTAIN 금지. 포지션 pin(`STRATEGY.md:147,149`, IMP-40:364).
→ 크립토 v3 레시피 패키지(ARCHITECTURE §3, I27)의 원형.

## D-1. 가져온 것 TOP 10
1 TF 역할 3분할 + "판단은 봉, 스트림은 집행" 2 존 + 메타, HTF 레벨 = 상태 3 Family 전이 + PROVISIONAL→COMMIT 4 좌표 6축 + 무효화 ≥ 1 + 불변 revision 5 발화 직전 재확인 6 Entry 상태 + NA ≠ PASS 7 스타터 + 계획 사다리(실구조만, 총 1R) 8 불타기 수학(총 1R, 회수 선행, 손실 중 금지) 9 TP 사다리·확정봉 트레일·구조 우선 본절·지평 도달 재검토 10 조건부 예약 + lot당 관리자 1.

## D-2. 가져오지 않은 것 TOP 5
1 손실 제한 폐지·레버리지 1.0(크립토 `AGENTS.md` §1·§3 충돌) 2 한국장 전용 게이트(VI·점심·상한가·15:20·DART·거래세) 3 주식 발견 계층(8,500종목·시장 폭·HIDDEN_GEM·ACCUMULATE 12분할) 4 Brain 인프라 선이식(Semantic ABI·Intent Netting·Human Ledger) — 계약 형태만 참고 5 수치 그대로(추격 3/1.5/1%, 0.5% NAV, TP 비율, time-stop, TTL, 사다리 ATR) — 전부 `[prior]`/`[U]`.

## E. 미확인·모순
스톡봇 코드 미대조(`[코드]` 표기, `ENTER_SMALL` 생성 지점 r6:182,247 vs `STRATEGY.md:213` 모순) · 4H(02_SCANNER:55 "4H Primary" vs `STRATEGY.md:115` "4H 폐기", 이유 원문 미독) · base risk 2%(GPT_5) vs 0.5%(`STRATEGY.md:230`) · 추격 강등 4축 vs 7축 · 버퍼 0.4/0.5 · 효과 측정 없음(U2·U3·U5) · 숏 대칭 부재 · 읽지 않은 문서: CLAUDE_REPLY_4/5·16_BACKTEST_REPLAY_LAB·IMP-30-STRATEGY·ACC_HIDDEN_GEM toml·OVERHEAT_COOLDOWN_IDEA.
