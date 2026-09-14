# RF0 결과 — 사람이 읽는 코드베이스: 규칙·문서·tripwire

목표: 대표님 "Claude/GPT 없이도 파일 이름만 보고 어디를 수정해야 하는지 찾을 수 있다" (RF0_brief.md 인용). R1 코드 이동 없이 규칙·지도만 작성. 작업 트리 = `C:/pt/wt_r0`(메인 레포 미접촉).

## 생성/수정 파일

- `ARCHITECTURE.md`(신규, 레포 루트, 54줄) — 흐름 다이어그램, 계약 객체 표(파일:line, `grep "^class "`로 확인), 의존 방향 규칙, R1 디렉터리 매핑 표.
- `AGENTS.md`(수정, §4 아래 5줄 추가) — 의존 방향/파일 크기 경고선/함수 동사 규칙/utils 금지/숫자→config.py.
- `README.md`(수정, 60줄) — 없던 "실행·주요 명령(`./ctl`)"·"paper-shadow 상태" 절 추가("무엇" 절은 기존 서두 문단으로 이미 충족). `DEVELOPMENT.md`·`CHANGELOG.md`는 브리프 지시대로 만들지 않음(세션 결과·PLAN.md가 그 역할).
- `.claude/hooks/posttooluse_pycheck.py`(수정) — `_PIPELINE_ORDER`/`_STAGE_RANK`/`_reverse_import_warn` 추가, `_handle_edit`에서 편집된 `.py` 파일마다 호출. 보고만(차단 없음), 기존 py_compile+safety_invariant_check 계약 유지.
- 신규 디렉터리 8개(`market_data structure strategies setup execution position research storage`)를 만들고 각 `README.md` 1개씩 배치. 기존 디렉터리 3개(`entry risk app`)에는 `README.md`만 추가(디렉터리 자체는 이미 존재). 11개 모두 15~16줄(≤25줄 준수).

## AGENTS.md 크기

`wc -c AGENTS.md` = **14937 bytes** (한도 16KB=16384B, 여유 1447B). 줄 수 135줄. V2 이력 줄 삭제 불필요.

## 훅 자가 테스트 출력 (원문)

`_reverse_import_warn`을 직접 호출 + PostToolUse stdin 전체 경로 양쪽으로 확인. 역방향 샘플(`observe/`가 `auto_trade.strategy`를 import) 1건 경고:

```
🔀 역방향 import 의심: 00_auto_trade/src/auto_trade/observe/_r0_selftest_sample.py (`observe`) 가 파이프라인 뒤 단계 `strategy` 를 import. 순서 = market_data->structure->strategies->setup->entry->risk->execution->position->research (AGENTS.md §4). 계약 객체만 참조하는지 확인 (보고만, 차단 아님).
```

PostToolUse stdin 실행(임시 더미 프로젝트 `C:/pt/r0_selftest_dummy`, 작업 종료 후 삭제) 원문 stdout(JSON, exit 0):
```
{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "🔀 역방향 import 의심: ... (보고만, 차단 아님)."}}
```
- 정상(순방향: `strategy/`가 `auto_trade.observe` import) 파일 → 경고 없음(빈 stdout), 기존 계약과 동일.
- 실레포 전수 스윕(순서 안 계층 파일 281개) → 42개 파일에서 경고 발생(예: `risk/management.py`→`manage`, `weapons/*/blueprint.py`→`scenario`). 보고 전용이라 판정 없이 그대로 둠 — 실제 위반인지 계약 객체만 참조하는 정당한 패턴인지는 R1 착수 시 사람이 판단.
- `python3 -m py_compile .claude/hooks/posttooluse_pycheck.py` → 통과.

## prompt_drift_audit 요약

`.venv-win/Scripts/python.exe scripts/diagnostics/prompt_drift_audit.py` (cwd=`C:/pt/wt_r0`) → `prompt drift audit: PASS`.

## 남은 위험

- `posttooluse_pycheck.py`의 기존 `_md_placement_warn`이 Windows에서 `rel = file_path[len(project_dir):].lstrip("/")`가 백슬래시를 못 벗겨 `AGENTS.md`/`README.md`처럼 허용목록(`_MD_ROOT_ALLOW`)에 있는 파일도 "루트에 새 .md 생성" 경고를 오탐 — 이번 세션 편집 중 실측(Edit 후 PostToolUse 컨텍스트로 확인). 브리프 범위 밖(기존 로직, 내가 만든 신규 tripwire 코드는 별도 정규화로 이 문제 없음)이라 수정하지 않음. R1/차기 세션에서 `rel.replace("\\","/")` 한 줄 보정 권장.
- 역방향 import 경고 42건은 미판정 상태로 남음(보고 전용 설계 의도대로) — RF1이 코드를 실제로 옮길 때 계약 객체 vs 구현 내부 참조 여부를 사람이 가려야 함.
- `ARCHITECTURE.md`의 `position` 계약 객체는 `TradeCampaignParent`(포지션의 durable 물리 상태, `manage/models.py:385`)로 표기 — 브리프 예시 이름 "PositionState"는 실코드에 없어(grep 확인) 실제 클래스명으로 교체함. `execution` 계약 객체도 예시 "ExecutionResult" 대신 실재하는 `ExecutionEvent`(`execute/lifecycle.py:106`)를, `research`는 "TradeResult" 대신 `PositionAttribution`(`learn/attribution.py:755`)을 씀.
