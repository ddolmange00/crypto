# T2 — ADD/캠페인 e2e 픽스처를 U13 이후 기하로 재좌표화 (sol 구현 브리프, 테스트 전용)

> **APPROVED-BY-대표님 2026-09-14 (PRINCIPLES §2 ① 브리핑·승인 단계는 lead 가 이미 마쳤다). 브리핑을 다시 내거나 승인을 묻지 말고 즉시 구현하라. 비대화식 실행이라 질문하면 그대로 종료된다. 판단이 갈리는 지점은 보고서 [남은 위험] 에 적고 진행한다.**

You are working in this worktree (cwd). Answer in Korean. Read ONLY the files listed. Tests only — **운영 코드 변경 금지**. Do not commit.

## 사실 (실측 2026-09-14, 대상 묶음 393 passed / 58 failed)
- 실패 = `tests/auto_trade/app/test_manage_add_execution.py` 36 · `tests/auto_trade/app/test_manage_campaign_execution.py` 21 · `tests/auto_trade/scenario/test_arbiter_universe.py` 1.
- 뿌리: U13(구조 스탑) 착륙 때 공용 픽스처 도면 `tests/auto_trade/scan_fixtures.py` `SatisfiableAnchorBlueprint` 의 좌표가 합성 테이프 실척으로 바뀌었다 — **진입 밴드 [BASE*0.9995, BASE] = [63968, 64000] · 무효화 스탑 BASE*0.997 = 63808 · 목표 BASE*1.011 = 64704**(`tests/auto_trade/app/test_exit_execution.py` 47-63 의 주석과 `_STOP_PRICE`/`_TARGET_PRICE` 파생이 정본 — 이미 그 파일은 green). 그런데 위 두 파일은 **옛 좌표를 하드코딩**한다: `_ADD_MARK = 64000`, `_ADD_BAND = (63000, 64500)`(스탑 62000 전제), `current_stop=62000`, 캔들 open/high/low/close 63500/64500/63000, 북 63990/64000·64990/65000·60990/61000, `target_near_edge=65030`, `stop_price=62000/63000`, `invalidation_price=62000`, `ProposedGeometry(stop_price=63000)` 등(`grep -nE "6[0-9]{4}" 두 파일`). 결과 시그니처: `RiskDecision(allowed=False, reasons=('add_band_crosses_stop',))` 8건, ADD 인텐트 0건(`len([]) == 0`) 11건, `assert False is True` 15건.

## 할 것
1. 두 파일 상단에 `from tests.auto_trade.scan_fixtures import BASE_PRICE` 로 좌표를 **파생**한다(test_exit_execution.py 방식 그대로): `_STOP = BASE_PRICE*0.997`, `_ENTRY_HIGH = BASE_PRICE`, `_TARGET = BASE_PRICE*1.011`. ADD 밴드는 진입→스탑 갭(192)의 rung 규약(`scenario/geometry_primitives/ladder.py` `LadderConfig` rung_depth 0.5 · half_width 0.12 · boundary_margin 0.15 — 읽기만)에 맞춰 스탑 위·진입 아래에 두고(예: 중심 entry−0.5·gap, 반폭 0.12·gap), `_ADD_MARK` 는 밴드 안. 캔들·북·mark·`target_near_edge`·`ProposedGeometry.stop_price`·`invalidation_price` 등 모든 하드코딩 가격을 같은 비율로 옮긴다 — 각 상수의 **의도**(스탑 위/아래, 목표 안/밖, 불리한 북 = 스탑 너머)를 주석 1줄로 보존하고 그 관계식으로 쓴다(`stop*0.98` 처럼 절대값 대신 관계).
2. 단언에 박힌 절대값(`== pytest.approx(62000.0)`, `>= 62000`, `== 63000.0`)도 같은 상수로 바꾼다.
3. `test_arbiter_universe.py` 실패 1건: 먼저 실행해 실패 줄을 읽고, 같은 부류(좌표/다이얼 단언)면 고친다. 운영 코드 결함으로 보이면 고치지 말고 보고에 적는다.
4. 실행 1회: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe C:/pt/lowprio.py -- C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_manage_campaign_execution.py tests/auto_trade/scenario/test_arbiter_universe.py --basetemp=C:/pt/wt_t2/.pt` (무거움 — 이 세 파일만, 1회).

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/T2_report.md`: `[좌표 매핑 표 옛→새] [변경 파일] [테스트 명령 + 요약 줄 원문] [운영 코드 결함 의심이면 그 줄]`.

## 금지
운영 코드(`00_auto_trade/src/**`) 수정·`scan_fixtures.py` 수정·테스트 삭제/skip·새 파일·전체 스위트.

## 추가 (2차 실행): `test_arbiter_universe.py::test_an_unreadable_book_defers_instead_of_allocating_against_an_empty_one`
1차 실측: "실패 픽스처가 '읽기 실패' 대신 정상적인 빈 포트폴리오를 반환" — 즉 테스트 의도(책 읽기 실패 → DEFER)와 픽스처(빈 책 정상 반환)가 어긋난다. 운영 코드가 아니라 **픽스처를 테스트 의도대로 복원**하라(읽기 실패를 실제로 일으키는 기존 픽스처 패턴을 같은 파일에서 찾아 재사용). 운영 코드 수정 금지는 그대로.
