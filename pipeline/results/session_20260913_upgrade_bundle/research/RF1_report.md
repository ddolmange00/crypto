# RF1 보고 — 디렉터리 이동·개명 (worktree `C:/pt/wt_r1`, detached @ af139dad)

> 브리프 = `RF1_brief.md`(매핑 정본 `RF0_brief.md`). 동작 변경 0 목표, 커밋 없음.
> 실행 = `scripts/ops/refactor_move_packages.py` (멱등) + 아래 수동 배선 패치.

## 1. 매핑 표 실적 (옛 → 새, `git mv` 이력 보존)

| 옛 `auto_trade/` | 새 | src `.py` | tests 디렉터리 | tests `.py` |
|---|---|---|---|---|
| `observe/` | `market_data/` | 49 | `tests/auto_trade/market_data/` | 60 |
| `levels/` | `structure/` | 9 | `tests/auto_trade/structure/` | 11 |
| `strategy/`(평면 모듈) | `strategies/` | 114(무기 95 포함) | `tests/auto_trade/strategies/` | 42(weapons 8 포함) |
| `weapons/<id>` | `strategies/<family>/<id>` | (위 포함) | `tests/auto_trade/strategies/weapons/` | (위 포함) |
| `scenario/` | `setup/` | 19 | `tests/auto_trade/setup/` | 18 |
| `execute/` | `execution/` | 8 | `tests/auto_trade/execution/` | 8 |
| `manage/` | `position/` | 29 | `tests/auto_trade/position/` | 50 |
| `learn/` + `replay/` | `research/learn/` + `research/replay/` | 36 | `tests/auto_trade/research/{learn,replay}/` | 48 |
| `infra/` | `storage/` | 37 | `tests/auto_trade/storage/` | 52 |
| `app/loops.py` | `app/loops/cadence.py` | — | — | — |
| `app/scan.py` | `app/loops/scan_loop.py` | — | — | — |
| `app/watch.py` | `app/loops/watch_loop.py` | — | — | — |

무기 계열 배치(F1 `family_id`, 무기 폴더 **내부 파일명 불변**):
`trend_resume` 5 (A_pullback_swing · A5_htf_day_pullback · A6_breakdown_short_swing · C2_bear_continuation_swing · L3_trendline_bounce_day) ·
`breakout` 5 (B_breakout_day · BM1_momentum_burst_scalp · BM2_vol_contraction_scalp · BM3_day5m_transition_day · C1_topping_reversal_swing) ·
`failed_auction` 2 (L1_fvg_reclaim_day · S_sweep_reversal_swing) ·
`mean_reversion` 4 (L2_naked_poc_magnet_scalp · L4_scalp3m_mr_scalp · R_gex_reversal_scalp · RF1_band_fade_scalp) ·
`crowding` 3 (RF3_crowd_fade_scalp · RF4_funding_fade_scalp · RF6_lsr_flat_funding_scalp) = 19.

`git status --short` 820줄: rename 591건(R 82 + RM 509) · 순수 수정 207건 · 신규 22건
(shim 10개 디렉터리 · `_legacy_paths.py` · `app/{scan,watch}.py` · 새 `__init__.py` 8개 ·
`scripts/ops/refactor_move_packages.py` · 이 보고서). 대용량 bundle 산출물 추가 없음.

**`shared/` 는 만들지 않았다.** 매핑 표의 `shared/`(time·ids·errors 등)는 R0 가 이미
`storage/README.md` 에 "일부는 `shared/`로 분리 예정" 으로 적어 뒀고, `infra/` 37개 모듈 중
순수 교차관심사 유틸(time/ids/errors)로 단독 분리할 만한 파일이 없다(모두 저장소·엔드포인트·
알림·프로세스 락). R2 판단 사항으로 남긴다.

## 2. shim 목록 (옛 경로 = **동일 객체** 별칭, 복사본 아님)

공통 구현 = `00_auto_trade/src/auto_trade/_legacy_paths.py` (`alias_package` / `alias_module` /
`alias_children`). 옛 패키지 `__init__.py` 가 import 되는 순간 새 패키지 하위 전 모듈을
`sys.modules` 에 **같은 객체로** 등록하고, 마지막에 자기 자신을 새 패키지로 치환한다.

| shim 파일 | → 새 경로 |
|---|---|
| `auto_trade/observe/__init__.py` | `auto_trade.market_data` |
| `auto_trade/levels/__init__.py` | `auto_trade.structure` |
| `auto_trade/scenario/__init__.py` | `auto_trade.setup` |
| `auto_trade/execute/__init__.py` | `auto_trade.execution` |
| `auto_trade/manage/__init__.py` | `auto_trade.position` |
| `auto_trade/learn/__init__.py` | `auto_trade.research.learn` |
| `auto_trade/replay/__init__.py` | `auto_trade.research.replay` |
| `auto_trade/infra/__init__.py` | `auto_trade.storage` |
| `auto_trade/strategy/__init__.py` | `auto_trade.strategies` (계열 폴더 5개 제외) |
| `auto_trade/weapons/__init__.py` | 무기 19개 → `auto_trade.strategies.<family>.<id>` (id별 매핑) |
| `auto_trade/app/scan.py` | `auto_trade.app.loops.scan_loop` |
| `auto_trade/app/watch.py` | `auto_trade.app.loops.watch_loop` |

동일성 실측(`PYTHONPATH=00_auto_trade/src` 로 1회 실행, 전부 `True`):

```
manage.evaluations identical: True            class identical: True
observe.sources.binance_rest identical: True
weapons.A_pullback_swing.manifest identical: True True
learn.attribution identical: True
app.scan identical: True
infra.kill.KillPolicy is storage.kill.KillPolicy: True
strategy.models.StrategyOpinion is strategies.models.StrategyOpinion: True
weapons discovered: 19 / assembled active: 19
```

## 3. import 재작성

- 스크립트 재작성: **717 파일**(`00_auto_trade` `tests` `scripts` `dashboard` `utils` `ops`
  `viz` `config` `desktop` `docs` `.claude/{rules,hooks,workflows}` + `AGENTS.md`
  `ARCHITECTURE.md` `CLAUDE.md` `README.md` `ctl*` `01_flow_V3/PLAN.md` `01_flow_V3/*/plan.md`).
  `pipeline/` `flow_V2/` `project_brain/` `whitepaper/` `.claude/agents` `.claude/commands` 는
  이력·지침이라 손대지 않았다(§6 남은 위험).
- 정규식은 `auto_trade.<옛>` / `auto_trade/<옛>` 형태에만 걸리는 `\b` 경계 규칙이라 멱등이다
  (`auto_trade\.strategy\b` 는 `auto_trade.strategies` 를 매치하지 않는다).

## 4. 모듈 경로가 저장소·설정에 박히는 곳 (브리프 "사전 실측")

| 위치 | 처리 |
|---|---|
| `position/evaluations.py` `_REPLAY_TYPE_PREFIXES` | 새 5개 + **옛 5개**(`auto_trade.levels.` `manage.` `observe.` `scenario.` `strategy.`) 병기 — 과거 durable 행이 옛 경로를 담고 있고, shim 이 같은 클래스 객체를 돌려주므로 디코드 결과가 동일하다 |
| `position/evaluations.py` `_manage_semantic_source_paths()` | 상대 경로 16개 + `glob("manage/*.py")` → 새 경로(`position/` `structure/` `execution/` `market_data/` `setup/` `research/learn/` `strategies/`)로 갱신. **미갱신이면 `RuntimeError: semantic replay source unavailable`** 로 죽는다 |
| `strategies/confluence.py:107` `"__type__"` | 인코더 전용(디코더 없음) — 경로 재작성만, 다이제스트 값은 바뀐다(§6) |
| `app/composition.py` `discover_weapon_manifests` | 무기가 두 겹이 돼 **계열 패키지 단위 인구조사**로 배선 변경(`weapon_family_packages()` 신설). fail-closed 불변식(중복 디렉터리·미발견 디렉터리·manifest id≠폴더명) 전부 유지 |
| `strategies/promoted_parameters.py` | `_weapons_root()` → `_weapon_directory(strategy_id)`·`_weapon_module(strategy_id)` |
| `research/replay/batch.py` | `_weapons_root()` → `_weapon_source_dir(strategy_id)` |
| `storage/passive_measurement_store.py:214` | 코드 미변경. `cls.__module__` 이 digest 재료라 **새 revision 으로 기록**된다(설계상 "구현 변경 감지" — 허용, §6) |

무기 루트 전제를 갖고 있던 나머지 소비자도 계열 2겹으로 갱신:
`dashboard/shadow_analytics.py` `_family_by_strategy` · `dashboard/crypto_reader.py`
`_implementation_status` · `scripts/ops/desk_data.py` `strategy_roster`.

새 배선의 SSOT = `auto_trade/strategies/__init__.py` 의 `WEAPON_FAMILY_PACKAGES` ·
`weapon_family_roots()` · `weapon_directory()` · `weapon_package_name()` (계열 폴더 이름이
박히는 유일한 곳).

브리프가 "설정 문자열(`config/`·manifest·JSON)의 모듈명" 으로 적은 축은 **실제로는 없었다** —
`app/composition.py:110` 과 `strategies/promoted_parameters.py:111` 은 둘 다 config 값이 아니라
패키지 워킹으로 모듈명을 조립한다(확인 범위: `config/**` grep 결과 모듈명 문자열 0건).

## 5. 경로 문자열 갱신 파일

- 훅·진단: `scripts/diagnostics/safety_invariant_check.py`(**옛·새 이름 둘 다 인식** —
  `V3_EXECUTION_PREFIXES` 에 `execution/`+`execute/`, `V3_ORDER_VALUE_PREFIXES`·`V3_LLM_PREFIXES`
  에 `position/`+`manage/`, 공개 마켓데이터 allowlist 에 `storage/endpoints.py`+`infra/endpoints.py`;
  kill 게이트 앵커는 실존 파일이어야 하므로 새 경로만) ·
  `scripts/diagnostics/impact_scope.py`(신·구 접두어 병기) ·
  `.claude/hooks/posttooluse_pycheck.py`(R0 가 이미 신·구 튜플로 작성 — 변경 없음) ·
  `.claude/hooks/pretooluse_safety_gate.py`(**변경 불필요** — `auto_trade` 경로 키 0건, V2 경로만 감시)
- 운영: `ctl`(변경 없음 — 경로 키 없음) · `scripts/ops/crypto_ctl.py` · `scripts/ops/crypto_desk.py` ·
  `scripts/ops/desk_data.py` · `scripts/ops/daily_retro_notify.py` · `scripts/ops/prune_dead_scenarios.py` ·
  `dashboard/{crypto_reader,shadow_analytics,desk_interpretation,rejected_journal,trade_journal}.py`
- 문서: `AGENTS.md` §4 흐름 줄·의존 방향·파일명 예시·§1·§11·§12 경로(14,854 bytes ≤ 16KB) ·
  `ARCHITECTURE.md` 디렉터리 표 · 계층 `README.md` 8개(`market_data structure strategies setup
  execution position research storage` — "현재 `옛/`" 어투 → 이동 완료 + 핵심 파일 경로) ·
  `.claude/rules/review_stack.md`(3,320 bytes ≤ 6KB) · `.claude/workflows/deep-review.js` ·
  `01_flow_V3/*/plan.md` 12개 + `01_flow_V3/PLAN.md` · `docs/local_ai/LOCAL_AI_TRADING_DESK_PLAN.md`
- `pyproject.toml` 변경 없음(`include = ["auto_trade*"]` · `pythonpath = [".", "00_auto_trade/src"]` 그대로)

## 6. 검증 (실행 출력 원문)

```
$ .venv-win/Scripts/python.exe -m compileall 00_auto_trade/src/auto_trade -q
rc=0            (dashboard scripts utils config / tests 도 각각 rc=0)

$ .venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --self-test
safety invariant check self-test: PASS

$ .venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths \
    00_auto_trade/src/auto_trade/{risk,execution,app,position,storage,research}
safety invariant check: PASS

$ .venv-win/Scripts/python.exe scripts/diagnostics/prompt_drift_audit.py
prompt drift audit: PASS

$ pytest -q tests/test_safety_invariant_check.py tests/test_impact_scope_and_task_packet.py \
    tests/auto_trade/strategies/test_architecture.py tests/test_prompt_drift_audit.py
23 passed in 2.11s

$ pytest -q tests/test_shadow_analytics.py tests/test_crypto_dashboard_app.py \
    tests/test_crypto_ctl_lock.py tests/test_daily_self_review.py \
    tests/test_replay_windows_runner.py tests/test_universe_builder.py
277 passed, 1 skipped in 36.96s
```

```
$ pytest -q -p no:cacheprovider --collect-only tests/auto_trade tests/test_crypto_desk.py     --basetemp=C:/pt/r1col
10544 tests collected in 7.31s          (수집 오류 0 = 전 테스트 모듈이 새 경로로 import 됨)

$ python - <<'PY'   # 옛 경로 shim 동일-객체 확인 12쌍 + durable 디코드
auto_trade.manage.evaluations       -> module=True ResolverReplayInputsV1 attr=True
auto_trade.observe.models           -> module=True SymbolSnapshot         attr=True
auto_trade.levels.models            -> module=True LevelBook              attr=True
auto_trade.scenario.models          -> module=True ScenarioCandidate      attr=True
auto_trade.execute.models           -> module=True ApprovedOrder          attr=True
auto_trade.strategy.models          -> module=True StrategyOpinion        attr=True
auto_trade.infra.kill               -> module=True KillPolicy             attr=True
auto_trade.learn.attribution        -> module=True                        attr=True
auto_trade.replay.driver            -> module=True                        attr=True
auto_trade.weapons.A_pullback_swing.manifest -> module=True WEAPON        attr=True
auto_trade.app.scan                 -> module=True ScanPipeline           attr=True
auto_trade.app.watch                -> module=True                        attr=True
legacy $dataclass decode identical: True
semantic source cohort: 45 files, sample: execution/models.py
ALL SHIM IDENTITY CHECKS: PASS
```

**전체 회귀 미실행 (lead 지시).** 2026-09-14 호스트 디스크 포화(봇 520 MB/s 읽기, 데스크 응답
88 s)로 lead 가 회귀를 중단시켰고, 내 `lowprio` 래퍼도 지시대로 종료했다(PID 61836·34100 및
자식 pytest 51492·18556 `Stop-Process`). 대신 위 (a) compileall · (b) safety_invariant_check ·
(c) `--collect-only` import 스모크 · (d) shim 동일-객체 확인으로 대체했다. 전체 회귀는 lead 가
조용한 시간대에 1회 돌린다.

부분 회귀로 실제 실행된 것은 §6 의 위 블록(테스트 300건 + 1,140건대 아키텍처/무기 계약)까지다:
`tests/auto_trade/{app/test_composition,app/test_loops_architecture,strategies,structure,
market_data/test_architecture,market_data/test_horizon_gate}` 991 passed / 4 failed(§7-6 선행 red),
`tests/auto_trade/strategies` 784 passed / 4 failed(같은 선행 red), 루트 진단·데스크 6파일
277 passed·1 skipped, 진단 4파일 23 passed.

## 7. 남은 위험

1. **digest revision 이동 2건(설계상 허용, 데이터 삭제 아님)**
   - `storage/passive_measurement_store.py` 의 code digest 는 `cls.__module__` 을 먹는다 →
     개명으로 digest 가 바뀌어 **새 revision 행**이 생긴다. 과거 행은 그대로 남고 비교만
     revision 경계에서 끊긴다.
   - `position/evaluations.py` 의 semantic-replay identity 는 소스 **상대 경로 문자열**을
     먹는다(`manage/...` → `position/...`) → 같은 이유로 identity 가 바뀐다. 과거 결정
     저널의 재현은 옛 identity 로 남고, 새 틱부터 새 identity 로 기록된다.
   - `strategies/confluence.py` 의 `__type__` 다이제스트도 같은 축(탐지 사실 payload 해시).
2. **역방향 import 잔존 0건 확인 안 함** — R0 훅(`posttooluse_pycheck.py`)은 편집 시점에만
   경고하는 tripwire다. 이번 작업에서 전 파일 역방향 스캔을 따로 돌리지 않았다(범위 밖).
3. **옛 경로 shim 은 한 릴리스용** — `auto_trade/{observe,levels,strategy,weapons,scenario,
   execute,manage,learn,replay,infra}/__init__.py` + `app/{scan,watch}.py` 12개. 제거 시점에
   `_REPLAY_TYPE_PREFIXES` 의 옛 접두어와 `safety_invariant_check.py` 의 옛 접두어도 함께 지워야
   한다. shim import 는 새 패키지 하위 **전 모듈을 eager import** 하므로 옛 경로 진입은
   느리다(정상 경로는 영향 없음).
4. **`tests/auto_trade/research/{learn,replay}/` 는 한 겹 깊어졌다** — `parents[N]` 두 곳을
   손으로 +1 했다(`test_cli_console.py` 3→4, `test_transport.py` 1→2). 새 테스트가 같은 관용구를
   쓰면 같은 함정에 걸린다.
5. **미갱신 문서** — `pipeline/**`(이력) · `01_flow_V3/**/{Goal,research,CODEX_DESIGN,*DESIGN*}.md` ·
   `.claude/agents/*.md` · `.claude/commands/*.md` 에는 옛 경로가 남아 있다. 지침 파일(§7-1)과
   이력 기록이라 대표님 지시 없이 손대지 않았다.
6. **선행 red 4건(내 변경 원인 아님)** — `tests/auto_trade/strategies/test_promoted_parameters.py`
   가 `L1_fvg_reclaim_day:fvg_ladder_add_wait_seconds` 다이얼을 요구하지만 L1 manifest 에 그
   다이얼이 없다. **HEAD(af139dad)에서 이미 red**:
   `git show HEAD:00_auto_trade/src/auto_trade/weapons/L1_fvg_reclaim_day/manifest.py`
   에 그 문자열이 0건, `git show HEAD:tests/auto_trade/strategy/test_promoted_parameters.py`
   72·349·379행에 요구가 있다. 영향 테스트:
   `test_promoted_parameter_is_declared_with_its_legacy_value[L1_fvg_reclaim_day:fvg_ladder_add_wait_seconds]` ·
   `test_the_construction_census_sees_exactly_the_four_live_key_consumptions` ·
   `test_the_known_construction_bound_dials_are_exactly_the_wait_seconds_pair` ·
   `test_promoted_blueprint_wait_dials_reach_the_blueprint_instance`.
   R1 범위 밖이라 고치지 않았다(별건 보고 권고).
7. **`app/loops.py` → `app/loops/cadence.py`** — `app/loops/` 패키지를 만들려면 같은 이름의
   모듈이 비켜야 했다. `app/loops/__init__.py` 가 `CadencedLoop`·`LoopPolicy`·`LoopEscalation`·
   `DEFAULT_CONSECUTIVE_FAILURE_BUDGET` 를 re-export 해 기존 import 는 그대로지만,
   `monkeypatch.setattr("auto_trade.app.loops.time", ...)` 처럼 **모듈 속성**을 찌르던 곳은
   `...loops.cadence.time` 으로 바꿔야 했다(테스트 1곳 수정).
8. `app/` 의 entry/manage/kill 루프 파일은 **별도 모듈로 존재하지 않는다**(틱은 `app/ticks.py`,
   루프 조립은 `app/worker_group.py`) — 브리프의 "있는 것만" 에 따라 scan·watch 2개만 정렬했다.
