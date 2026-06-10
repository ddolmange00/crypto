# 세션 결과 — deep-review 하니스 차용 + SEQ side-blind 결함 교정 (2026-06-11)

## 1. deep-review 하니스 차용 (커밋 34b3238)

STOCKBOT_V3(`~/STOCKBOT_V3/.claude/workflows/deep-review.js`)의 적대 다관점 자체검수 하니스를 CRYPTO로 차용·적응. 이 세션 내내 손으로 띄우던 general-purpose 적대검증을 **정형 워크플로**로 형식화.
- 구조: Attack(다양 실패모드 렌즈 병렬 + blind 렌즈) → Refute(finding당 독립 skeptic 반증, 오탐제거) → Completeness critic.
- CRYPTO 적응: severity **S0~S3**(§4 정렬), 렌즈=mainnet_leak_bypass·risk_stoploss·lookahead_learning·observe_inert·concurrency·contract_lie·coverage·boundary, focus=order-path|learning-loop|signal-side|general, 실거래차단·공개GET허용 경계 내장.
- 자산: `.claude/workflows/deep-review.js` + `/deep-review` 슬래시 + codex_delegation.md §2.4 + memory `project_deep_review_harness`.
- 정직 한계 명시: Claude 서브=맥락-독립이지 모델-독립 아님 → codex_required 최고위험 S0/S1 은 Codex 가용 시 교차 의무, 불가 시 verdict "no cross-model"+채택 S0/S1 잔존 시 완료 금지(§4).

## 2. 검증 demo = R3 SEQ 부활(950a11e) deep-review → 실가치 입증 (커밋 d5c2b21)

주인님 승인("성과 더 좋아질 수 있다면") 하에 SEQ 부활에 `focus: signal-side` 1패스 실행(22 에이전트, 5렌즈+blind).
**결과: 12 confirmed / 3 refuted(정확히 non-bug 식별) + completeness.**

### 🎯 핵심 — 단발 검수가 놓친 진짜 결함 적발
- **[S2] SEQ momentum/drift side-blind 반전**: `_momentum_state`(RSI>50→Intact/<40→Broken)·`_drift_quality`(상승=긍정 모멘텀)가 `signal.side` 를 안 받음. `decide_entry_mode` 는 momentum==Broken→하드 SKIP. → **건강한 숏(하락추세·RSI<40·price<EMA50)이 Broken→SKIP, 악화되는 숏이 Intact→ENTER_NOW** = 방향 로직 완전 반전.
  - **앞선 단발 general-purpose 검수(950a11e)는 "observe-only·lookahead 없음"만 확인하고 이 의미적 반전을 놓침.** deep-review 의 다관점(contract_lie + completeness critic)이 잡음 = 하니스 실가치 입증.
  - 실코드 ground-truth 확정(맹신 금지): `_drift_quality`(side 미수신, rising=긍정)·`_momentum_state`(RSI 임계 롱전용)·`decide_entry_mode`(side 무관 Broken→SKIP) 전부 실라인 확인.
  - **현재 observe-only 라 라이브 게이트 무영향**(거기선 momentum/drift 항상 N/A)이나, 내 observe 데이터가 숏에서 오염되고 enforce 시 전 숏 SKIP 위험.
  - 교정: `side` 파라미터(default long=byte-identical) + short 미러(RSI<50·price<ema=Intact, favorable=하락). 라이브 게이트 불변(N/A 유지) + observe 데이터 정확화.

### 함께 처리한 S2/S3 (deep-review 적발)
- [S2] ema50 degenerate(20≤len<50 짧은창)→ len≥50 일 때만 산출.
- [S2] observe 블록 no-mutation 계약 미커버 → ON/OFF qty 동일 테스트 추가.
- [S3] NaN-close 가드(rvol 만 있던 것 확장). [S3] docstring contract-lie('lookahead 없음'=CRYPTO_DROP_FORMING_BAR=1 전제 명시).

### refuted(하니스가 오탐 정확히 기각) 3건
- "학습 오염 경로 부재"(self-refuting CLEAR)·"no-mutation 성립"(bug 아님)·"default bytewise weak-assert"(test-polish, S3 self-admit).

### 잔여 accept/defer
- [S3] observe double-compute 레이턴시(구조적·observe-only)·일부 test-polish = accept.
- completeness highest_residual_risk: enforce 승격 시 side-awareness 누락 위험 → **본 커밋으로 선제 해소**.

## 3. 검증
- 신규 6테스트(short 미러·ema50·NaN·no-mutation) + 전체 회귀 **exit 0**, safety check PASS.
- 봇 재기동(PID 473, paper) — side-aware observe 데이터 수집 시작.
- ⚠️ codex_required(gate/sizing) — Codex 복구(9:26) 후 confirmatory 권장. observe-only 라 행동변화 0.

## 결론
deep-review 차용이 **즉시 ROI**: 도입 검증 demo 자체가 라이브 진입 게이트의 방향 반전 결함(enforce 시 전 숏 차단)을 enforce 전에 선제 적발·교정. "에이전트 수"가 아니라 "다관점 find→refute"의 질이 단발 검수 대비 우위임을 실증.
