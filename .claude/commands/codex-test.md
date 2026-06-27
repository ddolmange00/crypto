---
description: Codex에게 테스트 빈틈 사냥을 위임한다(미커버 엣지케이스 발견). 인자=대상 모듈
---

> ⛔ **DEPRECATED (2026-06-26): Codex 종료로 `mcp__codex__codex` 사용 불가.** 테스트 빈틈 사냥은 `/deep-review`(다관점 Claude, 미커버 케이스 열거 렌즈) + `/indie-review <module> <testfile>` 로 대체. 테스트 작성은 어차피 Claude(메인 루프) 몫. 아래 본문은 dormant.

너는 Codex MCP 에이전트(`mcp__codex__codex`)를 **테스트 적대자**로 소환한다. 목적: 현재 테스트가 **놓치고 있는** 케이스를 찾는 것(통과하는 테스트 칭찬 금지).

## 대상
$ARGUMENTS
(모듈 1개 + 그에 대응하는 `tests/` 파일. 둘 다 Codex에 읽히도록 경로를 명시하라.)

## 실행
`mcp__codex__codex` 호출: `cwd=/Users/ljm/CRYPTO_PROJECT`, `sandbox=read-only`, `approval-policy=never`.
프롬프트에 대상 모듈과 그 테스트 파일을 직접 읽고:
1. 경우의 수를 열거(입력값·시간·상태·데이터 가용성·옵션 ON/OFF)
2. 그중 **현재 테스트가 검증하지 않는** 케이스를 골라내라
3. 특히: None/NaN/비유한 입력, 빈 캔들·짧은 history, 경계값(0·음수·funding 극단), long/short 부호 대칭, 옵션 플래그 ON/OFF 양쪽(IMP 표준), fail-soft가 정말 조용히 넘어가는지, 회귀(기존 dict key 변경)
출력: `미커버 케이스 — 입력/상태 — 기대 동작 — 왜 위험한가` 리스트. 새 테스트 코드 초안은 선택(있으면 좋음).

## 사냥 후
Codex가 지목한 빈틈을 실제 테스트 파일과 대조해 **accepted / rejected / uncertain** 3분류(rejected=이미 다른 이름으로 커버됨, uncertain=커버 여부 모호). accepted 빈틈만 → 너(Claude)가 테스트를 작성하고 `python3 -m pytest tests/ -q`로 전체 통과(회귀 0) 확인 → 주인님 보고. 미커버가 S0/S1(실거래·정책·사이징·청산) 경로면 테스트 추가는 **완료 선언 전 필수**. 테스트 작성은 Codex가 아니라 네가 한다(구현 책임은 메인 루프).
