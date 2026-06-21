# /self-improve — Claude 자가발전 루프 실행

> SSOT = `.claude/self_dev/SELF_DEV.md`. 이 명령은 그 4단 루프를 1사이클 실행한다.
> 목표: 대표님 지시 없이도 내 실수·갭을 스스로 메우고, 전용 스킬·에이전트·도구를 자작·획득해
> 세션마다 더 유능해진다. 한 사이클 **1~3건 전진**(폭주 금지) + 검증 + 기록.

## 0. Bootstrap
`.claude/self_dev/SELF_DEV.md`(charter·권한경계) → `LESSONS.md`(미해결 open 항목) →
`CAPABILITY_WISHLIST.md`(wanted 도구). 권한경계·불가침(실거래/kill_switch/시크릿/파괴적) 숙지.

## 1. Reflect (진단)
최근 작업에서 아래를 *증거와 함께* 수집(추측 금지 — transcript/JOURNAL/memory/git log 근거):
- **실수**: 잘못한 것(부작용·오염·회귀·잘못된 단정). 오늘 세션에서 새로 생긴 것 우선.
- **마찰**: 반복한 수동작업·우회·재확인(스킬/도구로 자동화 가능한 것).
- **역량 갭**: 못 했거나 어렵게 우회한 것(도구·스킬·지식 부재). LESSONS open + WISHLIST wanted 도 포함.
각 항목 1~3개로 좁힌다(가장 재발위험·고가치).

## 2. Triage (분류)
각 항목 → 산출물:
- 규칙/가드 → `LESSONS.md` append + 항구적이면 memory/AGENTS fold.
- 반복 워크플로 → **전용 스킬 자작** `.claude/skills/<name>/SKILL.md`(frontmatter: name/description) 또는
  단발이면 `.claude/commands/<name>.md`.
- 역할 갭 → **에이전트 자작** `.claude/agents/<name>.md`(기존 11개 양식 + prompts SSOT 정합).
- 도구 부재 → §4 발굴·획득.

## 3. Act (자작·검증)
- 산출물을 **실제로 생성**(추상 설명 금지). 자작 코드/스킬/명령/에이전트.
- **즉시 검증**: 스킬/명령 = frontmatter·구조 유효 + (가능하면) 호출 테스트. 코드 = `python3 -m pytest -q` /
  `py_compile` / import. 검증 못 하면 "추가됨" 선언 금지(verification-before-completion).

## 4. 도구 획득 (CLI/MCP/커넥터/플러그인)
갭을 메울 외부 도구를 *발굴*: 설치된 검색스택(Exa/insane-search/deep-research/WebSearch) + mcp-registry
(`mcp__mcp-registry__search_mcp_registry`/`suggest_connectors`)로 후보 탐색 → `CAPABILITY_WISHLIST` 등록.
- **Vetting Gate**(AGENTS.md 8 threat 범주) 실행 — provenance/권한/네트워크/시크릿/supply-chain 등.
- **저위험 + Vetting 통과** → 설치 + 통보(대표님 standing 승인, feedback_standing_capability_upgrade_loop).
- **보안민감(외부 코드 실행·시크릿·광범위 권한)** → 후보를 surface 해 대표님 1-click 승인 대기. silent 설치 금지.
- **"referenced ≠ installed"** 명확히. mainnet/kill_switch/시크릿 불가침.

## 5. Record (기록·fold)
- 사이클 결과를 `LESSONS.md`(상태 갱신: open→folded/done) + `CAPABILITY_WISHLIST`(상태 갱신)에 남긴다.
- 항구 규칙은 AGENTS.md(작업방식) 또는 memory(`~/.claude/.../memory/`)로 fold = 다음 세션 default.
- 1줄 통보(무엇을 메웠는지). 막힌 항목은 open 유지(다음 사이클 이어받기).

## 인자
- `$ARGUMENTS` 비면: 최근 세션 전반 자가진단(기본).
- 특정 주제 주면(예: `/self-improve 디버깅 도구`): 그 영역 갭에 집중.

## 가드
- 한 사이클 1~3건. 검증 없이 완료선언 금지. 외부 코드 설치는 Vetting+승인.
- 자작물은 git 추적(가역). 완화(가드 약화)는 EVOLUTION.md 비대칭 원칙(증거+검증).
