# R1 — 디렉터리 이동·개명 한 커밋 (opus 브리프, worktree `C:/pt/wt_r1`)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 실행. 커밋 금지(lead 가 검토 후 커밋).

## 목표
`auto_trade/` 하위 패키지를 도메인 이름으로 옮기고(이력 보존 `git mv`), 옛 경로는 **re-export shim** 으로 한 릴리스 유지해 durable 저장소·설정 문자열·훅이 깨지지 않게 한다. 동작 변경 0. 매핑 = `RF0_brief.md` 표(정본).

## 사전 실측 (lead, 2026-09-14) — 반드시 반영
- import 사이트 679 파일(`00_auto_trade tests scripts dashboard`). 훅·진단 경로 참조 22곳: `.claude/hooks/pretooluse_safety_gate.py`, `scripts/diagnostics/safety_invariant_check.py`(`risk/` `execute/` `app/*_execution.py` `learn/` 키 — **새 이름과 옛 이름 둘 다** 인식하게).
- **모듈 경로가 저장소·설정에 박히는 곳** (shim 없이는 깨진다):
  - `manage/evaluations.py:153,166` `"$dataclass": f"{cls.__module__}:{cls.__qualname__}"` + `:212 importlib.import_module` — durable replay 인코딩이 **옛 모듈 경로**를 담고 있다 → 디코더가 옛 경로를 import 할 수 있어야 한다(shim 모듈이 **같은 클래스 객체**를 re-export 하면 통과; 새로 기록되는 값은 새 경로).
  - `strategy/confluence.py:107` `"__type__": module.qualname` — 같은 처리.
  - `app/composition.py:110`, `strategy/promoted_parameters.py:111` — 설정 문자열로 `import_module(module_name)` → 설정값(`config/`·manifest·JSON)의 모듈명을 새 이름으로 갱신 + shim 으로 옛 값도 통과.
  - `infra/passive_measurement_store.py:214` — `cls.__module__` 를 code digest 에 넣음 → 개명 시 digest 가 바뀌어 **새 revision** 으로 기록된다(설계상 "구현 변경 감지"이므로 허용; 보고에 1줄).
- 테스트 rootdir `pythonpath=[".", "00_auto_trade/src"]`(pyproject) — 경로 유지.

## 순서 (이 순서로만)
1. `scripts/ops/` 에 **이동 스크립트 1개**(`refactor_move_packages.py`, 멱등): 매핑 표대로 `git mv` → 새 패키지 `__init__.py` → **옛 패키지 shim**(`observe/__init__.py` 등: `from auto_trade.market_data import *` + 하위 모듈은 `sys.modules` 별칭 또는 얇은 re-export 파일 — `importlib.import_module("auto_trade.manage.evaluations")` 가 **동일 객체**를 돌려줘야 한다, 복사본 금지) → 전 소스 import 재작성(`from auto_trade.observe.` → `from auto_trade.market_data.` 등, 정규식 + 파일별 검증) → 테스트 디렉터리 `tests/auto_trade/<옛>` 도 같은 이름으로 이동.
2. `strategy/`+`weapons/` → `strategies/<family>/<weapon>/`: F1 의 `family_id` 로 배치(TREND_RESUME→trend_resume · BREAKOUT_ACCEPTANCE→breakout · FAILED_AUCTION_RECLAIM→failed_auction · VALUE_REVERSION→mean_reversion · CROWDING_FADE→crowding). 무기 폴더 내부 파일명은 **바꾸지 않는다**(R2).
3. `app/scan.py` → `app/loops/scan_loop.py` 는 **파일 이동만**(내용 분할은 R2). `watch/entry/manage/kill` 루프 파일도 이름만 정렬(있는 것만).
4. 훅·진단·`ctl`·`scripts/ops/crypto_ctl.py`·`crypto_desk.py`·`dashboard/`·`pyproject.toml`·`.claude/rules`·`AGENTS.md` §4 표·`01_flow_V3/*/plan.md` 의 경로 문자열 갱신(문서는 경로만, 내용 불변).
5. 검증: `python -m compileall 00_auto_trade/src/auto_trade -q` → `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <새 risk/execution/app 경로 전부>` → **전체 회귀 1회**(`C:/pt/lowprio.py -- ... pytest -o addopts= -q tests/auto_trade --basetemp=C:/pt/r1`) — 실패는 전부 경로 기인이어야 한다; 동작 실패가 1건이라도 나오면 멈추고 보고.
6. `git status --short | wc -l` 확인(대용량 bundle 제외), 보고서 `RF1_report.md`: `[매핑 표 실적] [shim 목록] [import 재작성 파일 수] [경로 갱신 파일] [compileall/safety/회귀 요약 줄 원문] [남은 위험: digest revision 등]`.

## 금지
동작 변경 · 함수/클래스 개명 · 파일 내용 분할(R2) · 옛 경로 즉시 삭제(shim 유지) · 테스트 삭제/skip · `.env`·config 값 변경 · 실거래 코드 경로 접촉.
