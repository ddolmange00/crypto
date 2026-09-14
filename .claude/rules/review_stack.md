# 검수 기준 — CRYPTO_PROJECT

> 전역 흐름(`PRINCIPLES.md` §2)의 **③ 외부 검수·토론**과 **⑦ 최종 검수**에서 쓰는 기준만 담는다. 2026-09-14 재작성(구판의 "채널 전부 가산"·"검수→보완→검수 반복" 규칙은 폐기). 수정은 대표님 지시로만, ≤ 6KB.

## 1. 채널
- ③ 외부 검수·토론 채널(영역별·lead 모델별) = `AGENTS.md` §11 표가 정본이다. 요약: 전략·시나리오·관리 = astra, S0 위험 구역(`risk/` `execution/` `app/*_execution.py` `research/learn/`) = astra + `safety-auditor`, 인프라 = opus `code-reviewer`. Codex가 lead면 Claude/`grok`.
- ⑦ 최종 검수 = opus `code-reviewer`·`test-auditor` + 전체 회귀 1회.
- 선택(① 브리핑에서 승인된 경우만): `/deep-review` (`.claude/workflows/deep-review.js`).
- 외부 모델용 브리핑은 자기완결로 쓰고 stdin으로 넣은 뒤 닫는다. 검수 프로세스가 도는 동안 커밋하지 않고, 끝나면 `git status`/`git diff`로 검수자가 남긴 변경이 없는지 확인한다.

## 2. ⑦ 최종 검수 체크리스트
1. 전체 회귀 1회 요약 줄
2. 변경 함수·데이터의 호출자·생산자·소비자 라인 전수 대조 — 빠진 배선, 죽은 참조, 매매 판단이 읽지 않는 새 데이터
3. 데드코드 · 중복 구현 · 요청과 무관한 변경
4. 더 단순하거나 나은 방법
5. 오류 처리 누락 · 조용한 폴백 · div0/NaN/None · 룩어헤드
6. 실행·리스크 변경이면 `scripts/diagnostics/safety_invariant_check.py`

**무결 = accepted S0·S1·S2 0건**(S3는 보고에 기록만). 결함 → 수정 → 해당 테스트 → 커밋 → 재검수. 2회 안에 무결이 안 나면 멈추고 대표님께 보고.

## 3. 심각도
| 등급 | 내용 | 처리 |
|---|---|---|
| S0 | 실거래 누수 · 킬스위치/심볼 제한 우회 · 룩어헤드(학습·백테 오염 포함) | 즉시 차단, 해소 전 진행 불가 |
| S1 | 사이징·레버리지·heat 오산 · SL 부호/방향/미발화 · 매매 판단 오류 | 이번 작업 안에서 수정 |
| S2 | 일반 로직 버그·엣지 케이스 | 수정 또는 대표님 보고 |
| S3 | 스타일·경미 | 기록만 |

## 4. finding 판정
모든 finding은 실코드와 대조해 **accepted**(실코드로 확인) / **rejected**(오탐 — 근거) / **uncertain**(데이터·섀도우 확인 필요) + 근거 1줄. 외부 모델 finding도 맹신하지 않는다.

## 5. 특수 영역
- **학습 루프**(`research/learn/`, `position/conviction.py`, `storage/decision_journal.py`): 학습 오염은 모든 전략을 오염시키므로 룩어헤드 = S0. 엔진 코드를 읽지 않고 조건·확신도를 추정하지 않는다.
- **전략 변경**(진입 규칙·리밸런스·팩터·파라미터): 백테·replay 숫자를 인용하기 전에 "구현이 계획한 전략과 같은가"를 외부 모델로 확인한다. 방법 = `pipeline/prompts/CHECKLIST_quant_backtest.md` §0.5·§2·§6, 검수자 = `.claude/agents/strategy-reviewer.md`.

## 6. 서브에이전트 출력 형식
①역할·목표 ②확인한 범위 ③직접 확인한 사실 ④수정 파일(검수류 none) ⑤Findings: S0~S3 × accepted/rejected/uncertain + 근거 1줄 ⑥S0 잔존 여부 ⑦권고(apply now / defer / reject).
