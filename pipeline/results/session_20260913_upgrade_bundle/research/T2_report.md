# T2 ADD/캠페인 e2e 픽스처 U13 재좌표화 보고

## 좌표 매핑 표 옛→새

`BASE_PRICE = 64000`, 구조 스탑 `BASE_PRICE * 0.997 = 63808`, 목표 `BASE_PRICE * 1.011 = 64704`를 정본으로 사용했다.

| 의도 | 옛 좌표 | 새 좌표/관계식 |
|---|---:|---:|
| 구조 스탑·무효화 | 62000 | `_STOP = BASE_PRICE * 0.997` = 63808 |
| 진입 상단 | 64000 | `_ENTRY_HIGH = BASE_PRICE` = 64000 |
| 목표 | 66500 전제 | `_TARGET = BASE_PRICE * 1.011` = 64704 |
| ADD 중심 | 64000 | `_ENTRY_HIGH - 0.50 * gap` = 63904 |
| ADD 밴드 | [63000, 64500] | 중심 ± `0.12 * gap` = [63880.96, 63927.04] |
| 정상 북 bid/ask | 63990 / 64000 | ADD 중심 ± `0.005 * gap` = 63903.04 / 63904.96 |
| 불리한 북 bid/ask | 64990 / 65000 | 진입→목표 거리의 40% 지점 = 64280.64 / 64281.60 |
| 스탑 너머 북 bid/ask | 60990 / 61000 | 스탑 아래 `0.50 * gap` = 63711.04 / 63712.00 |
| 목표 근접 가장자리 | 65030 | 불리한 ask + 목표 갭의 1.2% = 64290.048 |
| 손실측 tighten/graft | 63000 | 스탑→ADD mark 중간 = 63856 |
| 스탑 아래 graft/mark | 61000 / 61500 | 스탑 아래 관계식 = 63760 |
| 스탑 관통 candle low | 61000 | `_STOP - 0.50 * gap` = 63712 |
| 정상 candle O/H/L/C | 63500/64500/63000/63500 | ADD mark / entry high / ADD band low / ADD mark |
| 수익 lock stop | 64200 | 진입→목표 거리의 25% = 64176 |
| 수익측 mark | 65000 | 진입→목표 거리의 40% = 64281.60 |
| 목표 관통 mark | 66700 | 목표 + `0.10 * gap` = 64723.20 |
| gain-side stop | 66000 | 진입→목표 거리의 80% = 64563.20 |

## 변경 파일

- `tests/auto_trade/app/test_manage_add_execution.py`
  - U13 구조 좌표 파생 상수와 rung 규약을 적용했다.
  - 캔들·북·mark·stop·target·PriceBand·단언의 절대 가격을 관계식으로 치환했다.
  - 독립 SHORT 픽스처는 넓은 스탑에 맞는 테스트 전용 swing R을 사용하도록 했다.
- `tests/auto_trade/app/test_manage_campaign_execution.py`
  - `BASE_PRICE`에서 stop/entry/target을 파생하고 invalidation·tighten·단언을 치환했다.
  - pending entry notional 단언은 ADD mark가 아니라 entry reference를 사용하도록 복원했다.
  - campaign probe 실패 픽스처를 최초 조회에만 실패하도록 한정했다.
- `tests/auto_trade/scenario/test_arbiter_universe.py`
  - 정상 빈 포트폴리오 대신 읽기 실패를 발생시키는 staged book 픽스처로 변경했다.
- `pipeline/results/session_20260913_upgrade_bundle/research/T2_report.md`
  - 본 보고서.

운영 코드(`00_auto_trade/src/**`)와 `tests/auto_trade/scan_fixtures.py`는 수정하지 않았다. 커밋하지 않았다.

## 테스트 명령 + 요약 줄 원문

사전 단일 재현:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/scenario/test_arbiter_universe.py::test_an_unreadable_book_defers_instead_of_allocating_against_an_empty_one --basetemp=C:/pt/wt_t2/.pt-arbiter
1 failed in 2.21s
```

지정 저우선순위 명령은 pytest 진입 전에 공용 락 접근에서 2회 실패했다:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe C:/pt/lowprio.py -- C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_manage_campaign_execution.py tests/auto_trade/scenario/test_arbiter_universe.py --basetemp=C:/pt/wt_t2/.pt
PermissionError: [Errno 13] Permission denied: 'C:/pt/heavy_run.lock'
```

동일 범위·옵션으로 래퍼만 제외한 1차 실행:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_manage_campaign_execution.py tests/auto_trade/scenario/test_arbiter_universe.py --basetemp=C:/pt/wt_t2/.pt
7 failed, 146 passed in 326.75s (0:05:26)
```

픽스처 보정 후 2차 실행:

```text
C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/app/test_manage_add_execution.py tests/auto_trade/app/test_manage_campaign_execution.py tests/auto_trade/scenario/test_arbiter_universe.py --basetemp=C:/pt/wt_t2/.pt
2 failed, 151 passed in 365.43s (0:06:05)
```

남은 실패:

```text
FAILED tests/auto_trade/app/test_manage_add_execution.py::test_add_fill_that_loses_ladder_fee_benefit_is_atomically_abandoned
FAILED tests/auto_trade/scenario/test_arbiter_universe.py::test_an_unreadable_book_defers_instead_of_allocating_against_an_empty_one
```

## 운영 코드 결함 의심이면 그 줄

- 미확인: U13의 진입→스탑 전체 갭은 192인데 실제 rung 상단의 진입 개선폭은 약 72.96이다. `test_add_fill_that_loses_ladder_fee_benefit_is_atomically_abandoned`는 최종 체결 게이트 전에 사전 거절되어 projection이 생성되지 않았다. 운영의 planned ADD도 동일 fee-benefit 사전 게이트를 받는다면 U13 rung이 구조적으로 실행 불가능할 가능성이 있다.
- 미확인: 포트폴리오 객체의 `positions`를 단계적으로 실패시켜도 arbiter 테스트는 정상 빈 책으로 허용했다. `DEFER_ALLOCATION_BOOK`이 실제로 어느 producer 실패에서 생성되는지 운영 코드 생산자→소비자 추적이 필요하나, 이번 범위는 지정 파일 읽기와 테스트 수정으로 제한되어 확인하지 않았다.

## 남은 위험

- 같은 두 실패가 2차 실행에도 남아 프로젝트의 동일 결함 2회 실패 중단 규칙에 따라 추가 수정·재실행하지 않았다.
- 지정 `lowprio.py` 래퍼를 사용한 검증은 작업공간 밖 공용 락 접근 제한 때문에 수행되지 않았다. 직접 pytest 실행 결과만 확보했다.
