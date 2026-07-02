---
description: non-Claude 모델(기본 로컬 deepseek-r1)에게 모델-독립 적대 검수를 위임한다 — 현행 검수 스택의 programmatic 모델-독립 채널. 인자=파일경로들 또는 --diff
---

너는 **모델-독립 검수 채널**을 소환한다. *너와 다른 모델*(non-Claude)의 시각으로 맹점을 잡는 것이 목적이다 — 현행 검수 스택(`.claude/rules/review_stack.md`)의 표준 채널 ③. 도구 = `scripts/llm/independent_review.py`.
- **표준 = 로컬 ollama `deepseek-r1:7b`** (`--provider local`, 기본) — 유출 0·무료·키불필요. private 코드가 기기 밖으로 안 나감.
- **외부 전송은 표준 정책상 OFF.** `--provider groq`(외부)는 3중 차단(스크립트 옵트인 env + 분류기 하드블록 + 대표님 1회성 의도). 민감/비민감 분류 불가(엣지가 로직 전체) → 구조로 차단. 평상시 호출하지 말 것.

## 대상
$ARGUMENTS
(비어 있으면 `--diff` 로 working-tree 변경을 검수. 특정 파일이면 경로들을 나열. `--focus order-path|learning-loop|signal-side|general`, `--context "IMP-XXX 의도"`, `--provider local|groq` 옵션.)

## 실행
Bash 로 호출:
```
python3 scripts/llm/independent_review.py <파일들|--diff> [--focus ...] [--context "..."]   # 로컬 deepseek-r1 (표준)
```
- 로컬 모드는 키 불필요(ollama 가동 중이어야 함). 외부(groq)는 표준 정책상 사용하지 않는다 — 대표님이 명시적으로 "이 파일 외부 검수해도 된다"고 지시한 경우에만 `INDIE_REVIEW_ALLOW_EXTERNAL=1 ... --provider groq`.
- 스크립트는 read-only — 파일 수정 안 함. `.env`/secret 의심 파일은 전송 전 자동 차단.
- 출력 = `[S0~S3] file:line — 증상 — 근본원인 — 권고` + VERDICT + "S0 present?".
  (S0=실거래누수/정책위반/lookahead · S1=리스크오산/stoploss버그 · S2=logic/edge · S3=style/refactor)

## 검수 후 (0-A/0-D + 완료 게이트 — review_stack.md §3·§4 동일)
LLM 출력을 **그대로 믿지 마라.** 로컬 deepseek-r1:7b 는 frontier 모델보다 추론력이 약하고 환각도 한다. 각 지적을:
1. 실코드를 grep/Read 로 직접 대조해 사실 확인
2. **accepted / rejected / uncertain** 3분류 + 근거 1줄씩
3. accepted 를 S등급순으로 대표님께 보고. 수정 여부는 대표님 결정 후
4. **🚫 accepted S0 가 1개라도 있으면 해소 전 진행 금지.** S1 은 보완 우선, S2/S3 defer 가능
5. **정직 한계:** 이 채널은 모델-독립이나 *능력*은 frontier 미만(7b). 최고위험 S0 영역은 대표님 ChatGPT-웹 수동검수 교차가 더 강하다(review_stack.md §1 채널 ④). `/deep-review`(다관점 Claude)와 **함께** 돌려 커버리지를 겹쳐라 — 둘은 순수 가산이다.

비용 = 0 (표준 = 로컬 ollama deepseek-r1:7b — 유출 0·무료·키 불필요). 의미 있는 시점(review_priority 변경 후)에만 호출.
