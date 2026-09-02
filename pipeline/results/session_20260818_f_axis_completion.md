# session_20260818 — F축 F-1~F-6 완결

## 결과

F축의 코드·저장·replay·Desk 범위인 F-1~F-6를 완료했다. 대표님 승인 후 실제 Chrome으로 Desk 5면과
차트를 확인하고 단발 서버를 종료했다. bot/collector는 켜지 않았고 주문·서명·상태 mutation은 없었다.

## 구현 범위

- **F-1 D4+D3:** parameterless `fundingInfo` source-wide singleflight/success·negative cache와 replay
  static provenance, 무소비 raw top-LSR 요청 제거, `index_price` append-only 저장.
- **F-2 N5:** Yahoo/Deribit keyless 조립, secret-free provider capability, raw macro alignment requirement,
  fetch-completion PIT, macro-observation + crypto mark rolling correlation/beta/lead-lag/residual fact와
  passive detector. allocation group allowlist로 검증 전 macro가 sizing을 바꾸지 못한다. active weapon
  편입은 forward predictivity 검증 뒤로 유지했다.
- **F-3 D6/N4:** 독립 scheduled depth의 symmetric 10bp OBI census와 truncation/cooldown/freshness/
  provenance 계약. trend/bar-flow/range-vol typed organ requirement·demand·cutoff·formula identity를 만들고
  기존 weapon의 같은 의미 EMA 계산을 공통 trend organ으로 전수 수렴했다. 신규 CVD/GK hard gate는
  기존 behavior 변경이라 편입하지 않았다.
- **F-4 N6:** C1/C2/A6를 동일 strategy ID의 LONG/SHORT 구조 대칭으로 확장했다. pattern subtype/level role/
  stop-entry-target 부호, reflection mirror, confirmed-at PIT를 공통 geometry와 tests로 고정했다. A6 funding은
  SHORT legacy gate/LONG advisory-only이며 자동 부호반전하지 않았다.
- **F-5 D8+#8:** field freshness registry와 OI source-time PIT, RuntimeTicks scan single-flight와 모든 owned
  worker/collector의 bounded quiescence, store→lease 순서와 cleanup retry, funding small-window causal seed,
  deterministic blueprint factory, identity/behavior fingerprint 2-slot, typed `suppressed_action`, replay
  runtime-source byte digest, lightweight-charts SRI/CORS, Desk parameter-variation 표면을 봉합했다.
- **F-6 Desk QA:** POST를 405로 막은 읽기 전용 `DeskHandler` 단발 서버를 실제 Chrome으로 열었다.
  홈·브리핑·관찰·자동매매·백테스트·자가발전 navigation, 공개 시세/파생축, lightweight-charts와
  TradingView 차트, A6 LONG/SHORT 변주 다이얼을 실 DOM과 screenshot으로 확인하고 즉시 종료했다.

## 적대검수에서 채택·봉합한 핵심

- OBI 100-level band truncation을 usable로 오판, depth 429 cooldown 삼킴, level-book 성공 종속 저장 편향,
  receive-time future tolerance, 실패 provenance 소실, malformed numeric 허용, optional derivation 예외 누출.
- C1/C2 대칭 구현 중 기존 SHORT trend helper return 단절 회귀와 subtype/apex fail-close 누락.
- BM2 가변 EMA demand와 고정 organ period 불일치, N4 pilot에 섞인 CVD/GK active 의미변경,
  organ formula/cutoff identity 누락.
- macro fetch 시작시각 역기록으로 historical replay가 완료 전 값을 보는 S0, future-tolerance OI가 stale
  causal anchor를 fresh로 승인하는 S1.
- manual-only suppressed HOLD를 성공한 playbook action이 덮은 뒤 `suppressed_action`이 남는 journal 불변식.
- scan timeout 다음 tick 중첩, manual scan tracker 우회, quiescence 실패 후 singleton lease 조기 해제,
  cleanup retry 소실, Desk/force-order collector 공통 deadline 누락, detached worker root exception 소실.

최종 독립 lifecycle 재검수의 accepted 잔존은 0건이다. learning-loop 로컬 독립 모델이 제기한
“suppression이 HOLD로 바뀌지 않는다”는 finding은 실코드와 회귀가 반증해 rejected했다. Codex 환경에는
프로젝트 `/deep-review` Workflow 실행기가 없어 해당 하니스는 미실행이며, 역할 분리 read-only REFUTE와
로컬 독립 모델, 전체 회귀로 보완했다.

## 검증

```powershell
.venv-win\Scripts\python.exe -m pytest -o addopts='' -q tests/auto_trade
# 5935 passed, 1 skipped in 263.49s

.venv-win\Scripts\python.exe -m pytest -q `
  tests/test_crypto_desk.py tests/test_desk_direction_axes.py `
  tests/test_desk_active_plans.py tests/test_crypto_dashboard_app.py `
  tests/test_dashboard_level_regime_mirror.py
# exit 0

.venv-win\Scripts\python.exe -m compileall -q 00_auto_trade/src/auto_trade
# exit 0

.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py `
  --paths 00_auto_trade/src/auto_trade tests/auto_trade scripts/ops
# 0 errors, 18 warnings

git diff --check
# exit 0

.venv-win\Scripts\python.exe -m pytest -o addopts='' -q `
  tests/test_crypto_desk.py tests/test_phase_gate_and_bootstrap.py `
  tests/test_impact_scope_and_task_packet.py tests/test_prompt_drift_audit.py
# 59 passed in 6.28s
```

안전 경고 18건은 공개 market-data URL assertion·금지 order URL 방어 fixture와 기존 Desk 공개 spot GET이다.
신규 주문/서명/broker 경로는 없다. `ruff`는 현재 venv에 설치되어 있지 않아 dependency를 추가하지 않았다.

## F-6 실브라우저 QA

- 환경: Windows Chrome extension browser, `http://127.0.0.1:19103`, 읽기 전용 임시 handler.
  `/api/status`는 `X-Crypto-Desk-Server: 1`, `bot_alive=false`, `autotrade_enabled=false`, position 0을 반환했고
  모든 POST는 405였다.
- 렌더: 5면 navigation과 각 heading 확인, 관찰 BTC 공개 데이터·방향축·구조/RSI·차트 렌더,
  백테스트 6 dataset/19 strategy/1 bundle 및 A6 변주 다이얼 22개 표면 확인.
- SRI: DOM의 `integrity=sha384-KkYqTZlM13Zya6fVUF3IGCBOQ1ehFeJVVgxaVvD/0MebineF9EI8Jkd3NnWNChqN`,
  `crossorigin=anonymous`를 확인했고, CDN 197,922 bytes를 다시 SHA-384한 값과 일치했다.
- 브라우저 console warning/error: 0건. 실제 차트 canvas 8개와 TradingView attribution을 확인했다.
- screenshot:
  - `pipeline/results/f6_desk_home_20260818.png` — 2108×1150, SHA-256
    `eb2bd059efd229503c33970ce1d9b59487dcdf17db10a1b03392c721ca042be4`.
  - `pipeline/results/f6_desk_observe_20260818.png` — 1897×1036, SHA-256
    `713dd55d8e1c2664f40275b1db9829c82d6ff48bb1de9470b84cf3f78b48a508`.
- safe-probe: 시작 전 live artifact 39개의 크기/mtime 기준선을 잡았다. 종료 후 main SQLite/JSON/lock
  파일의 크기·mtime은 동일했고 durable row/write는 없었다. SQLite read-only 연결이 일부 `-shm`과
  길이 0인 `-wal`의 mtime만 갱신했다. 19103 listener와 QA process는 종료했고 임시 server source도 삭제했다.

## 역할

- lead: SSOT 판정, 통합 구현, runtime root-cause 보완, 전체 회귀와 문서 동기화.
- `researcher_f1`: D8와 lifecycle read-only REFUTE. macro PIT S0, OI anchor S1, scan/lease/collector variants를 발견.
- `researcher_n5`: N5/N6/D8 구현·검수, macro/flow accepted findings 보완.
- `researcher_frest`: D6/N4/N6/F-5 전수 매핑·적대 QA, replay digest/SRI/Desk variation 구현.

## 남은 항목

- F축 내부 잔여 0. 다음 실행 큐는 `PHASE.md`의 Phase 2 promotion-grade evidence 잔여 재우선순위화다.
