---
description: Claude 다관점 적대 자체검수 하니스(deep-review.js)를 돌린다 — 현행 검수 스택의 상시 1차 검증. 인자=선택적 focus·범위 노트
---

너는 **deep-review 워크플로**(`.claude/workflows/deep-review.js`)를 소환한다. STOCKBOT_V3 에서 차용·CRYPTO 적응한 자산으로, 손으로 돌리던 "general-purpose 적대검증 서브에이전트"를 **정형 하니스**(다양 실패모드 렌즈 병렬 Attack → 독립 skeptic Refute(오탐 제거) → Completeness critic)로 형식화한 것이다.

## 언제 쓰나 (`.claude/rules/review_stack.md` §1)
- **현행 검수 스택의 상시 1차 검증**이다 — review_priority(order-path·risk·learning_loop 등) 변경 시 `/indie-review`(로컬 deepseek-r1, 모델-독립)와 **둘 다** 돌린다(순수 가산).
- **한계 정직**: Claude 서브는 맥락-독립이지 **모델-독립이 아니다**(같은 Claude 계열 맹점 공유) → 모델-독립 커버는 `/indie-review`, 최고위험 S0 는 대표님 ChatGPT-웹 수동 교차. 채택 S0 잔존 시 "완료" 금지.

## 호출 (orchestration opt-in 필요 — 대표님 승인/요청 시)
```
Workflow({ scriptPath: "/Users/ljm/CRYPTO_PROJECT/.claude/workflows/deep-review.js",
  args: {
    files: ["<검수 대상 절대경로>", ...],          // REQUIRED
    context: "<무엇을 하는 변경 + 지켜야 할 계약/불변식. 결론·자기평가 제외(anchoring 차단)>",
    design_refs: ["<설계 SSOT 절대경로(+§)>", ...],  // 선택
    focus: "order-path" | "learning-loop" | "signal-side" | "general"  // 렌즈셋
  }})
```
- **focus 선택**: execution/risk 변경=`order-path` / 학습·복기·calibration·engine_profile=`learning-loop`(§6) / signal·scanner·analysis·지표=`signal-side` / 그 외=`general`.
- ⚠️ `name` 레지스트리 미등록일 수 있음 → **scriptPath** 로 호출. args 는 JSON 문자열로 와도 정규화됨.

## 반환 후 (맹신 금지, 0-A/0-D)
`{confirmed, refuted, could_not_break, completeness}` 반환. **confirmed 전부 실코드 grep/Read 로 직접 ground-truth** 후에만 채택(refute 통과해도 환각 가능). 채택을 accepted/rejected/uncertain 3분류(근거 1줄). **🚫 채택 S0/S1 이 1개라도 잔존하면 IMP 완료·라이브 진입 금지**(§4). completeness 의 highest_residual_risk 를 다음 검증 입력으로.

$ARGUMENTS
