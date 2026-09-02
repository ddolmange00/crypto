# session_20260818 — F축 F-1 완료 + N5 Route-A 첫 수직 슬라이스

## 결과

- **F-1/D4 완료:** parameterless Binance `fundingInfo`를 source 공용 5분 success cache + 15초
  negative cache + lock singleflight로 수렴했다. raw top-LSR `limit=1` 무소비 요청은 제거하고
  divergence용 top/global `limit=288` history는 유지했다. replay는 `fundingInfo=[]`를
  `replay_static_default_8h` provenance로 서빙한다.
- **F-1/D3 완료:** `premiumIndex`에 이미 포함된 valid `index_price`를 append-only
  `observation_snapshots.index_price` nullable REAL로 저장한다. basis 계산·임계·전략 판단은 만들지 않았다.
- **F-2/N5 부분 완료:** Finnhub/FRED 자격증명 결박을 공급자별로 분리해 production keyless
  Yahoo(`^VIX/^TNX`)·Deribit lane을 항상 조립한다. raw `MacroAlignmentFact`를 한 scan tick당 한 번
  투영해 모든 심볼의 `DetectionContext`에 동일 revision으로 전달하고, macro 의존 전략만 선언하는
  `MacroRequirement`를 추가했다. active macro weapon은 추가하지 않았다.
- **allocation seam 완료:** `CROSS_ASSET_MACRO`가 새 group score로 붙는 것만으로 기존 LEG1/ADD
  confidence가 바뀌지 않도록 geometry allocation 참여 group을 명시했다.

전체 F축 완료가 아니다. 다음은 N5 rolling relation fact/detector, 그 뒤 N4/N6·D6/D8·이월 #8이다.

## 목표·경계

- 목표: 캠페인 동질성 때문에 동결했던 수집→판단 경로를 다시 열되, 미국 지수 관계를 고정 부호
  veto나 평행 주문경로가 아니라 공통 typed evidence 계약으로 복원한다.
- 권위: `PHASE.md → 01_flow_V3/PLAN.md → 01_flow_V3/{01_observe,03_strategy}/plan.md`.
- 보조 인계: `docs/HANDOFF_CODEX.md` commit `c36ce216`을 읽고 현 실코드에 대조했다. 해당 문서는
  Phase 권위가 아니라 F-1 stash 상태와 F-2 lead 판정의 인계 증거로만 사용했다.
- 안전 경계: mainnet 공개 market-data GET만, paper-shadow 내부 효과만. 주문·서명·broker·kill·SL/TP
  경로 변경 0. 앱/collector/실브라우저 기동 0, `.env`·credential 변경 0.

## 근본원인과 변경

### F-1 요청·basis

1. `fundingInfo`는 symbol parameter가 없는 전체 목록인데 `build_symbol_frame`의 심볼 병렬 호출마다
   반복됐다. 단순 cold-cache만으로는 동시 첫 호출을 막지 못하므로 source-wide lock singleflight와
   success/failure TTL을 함께 배치했다.
2. replay `HistoricalTransport`가 `fundingInfo` route를 서빙하지 않아 매 tick 구조적 dataset gap이
   발생했다. 역사 주기를 안다고 가장하지 않고 빈 adjustment 목록 + 명시 provenance를 반환한다.
3. capture가 top-LSR을 raw `limit=1`과 divergence `limit=288`로 중복 호출했지만 inspected scope에서
   raw 생산 소비자를 찾지 못했다. raw 호출만 제거했다.
4. `index_price`는 source→capture→builder→`SymbolSnapshot`까지 살아 있었으나 scan observation store
   추출과 schema에 없었다. 판단을 만들지 않고 원값 보존부터 추가했다.

### N5

1. `EvidenceGroup.CROSS_ASSET_MACRO`는 enum만 있었고 inspected scope
   (`00_auto_trade/src/auto_trade`, `tests/auto_trade`)의 detector/requirement/manifest 소비는 0이었다.
2. macro collector 전체가 Finnhub/FRED key 존재 조건에 묶여 keyless Yahoo/Deribit까지 꺼졌다.
   source capability별 조립으로 분리했다. injected transport가 있는 replay/test composition은 외부 I/O
   격리를 위해 명시 collector가 없으면 자동 조립하지 않는다.
3. `MacroAlignmentFact`는 field value/change/event_time/freshness와 content revision·고정 universe
   coverage만 보존한다. `side`, `risk_score`, `alignment_score`는 타입에 없다. 관계/방향은 detector 소유다.
4. `MacroRequirement`는 required fields·minimum coverage·session-closed 수용 철학·context age를
   선언한다. `CROSS_ASSET_MACRO` required evidence와 동시 선언을 강제하고, 미선언 기존 전략은 검사 0이다.
5. `ladder.opinion_confidence`의 전 group 평균을 allowlist 평균으로 바꿨다. 현재 사용 중인 5개 group은
   그대로 포함해 기존 거동을 보존하고, 검증 전 macro group만 제외한다.

## 자료 조사

- 로컬: 기존 US macro collection/store/manage prior, `GammaPinFact` 8단 Route-A, strategy requirement,
  scan composition, scenario allocation 소비를 producer→consumer로 추적했다.
- 외부 1차 출처: NBER crypto 공통요인, BIS Bitcoin determinant/달러·VIX 연구, 고빈도 lead-lag 논문을
  교차했다. 결론은 미국 자산을 crypto-native factor의 대체 총점으로 쓰지 않고, rolling 관계와 abstain을
  별도 supporting evidence로 두는 것이다. 상세 URL과 채택/기각은 `01_flow_V3/03_strategy/research.md`.
- Exa MCP 4개 쿼리는 HTTP 429 free-tier rate limit으로 실패했다. credential/설정은 바꾸지 않고 공식·논문
  검색으로 폴백했다.

## 역할·에이전트

- lead/coder: 전체 설계 판정, 구현, 통합, 테스트, 문서/Phase 동기화.
- `researcher_n5` (read-only): macro producer→strategy consumer 부재, replay global frame 부재,
  allocation 평균 seam을 확인. 채택했다.
- `researcher_f1` (read-only 조사 결과): index_price store 누락, fundingInfo 심볼 병렬 중복과 replay
  미서빙, top-LSR 중복을 확인. 조사 사실을 lead가 재대조해 채택했다.
- `researcher_frest`: 겹치는 구현 출력은 통합하지 않았다. 공용 워킹트리 충돌 가능성 때문에 모든 실제
  변경은 lead가 diff를 다시 확인한 뒤 재적용했다.

## RED → GREEN 검증

RED:

- macro fact 테스트: `ModuleNotFoundError: auto_trade.observe.macro_alignment`.
- allocation 테스트: macro score 추가 시 기존 평균이 변하는 계약 공백.
- F-1 RED는 funding constants import 실패, top LSR `[1, 288] != [288]`, observation schema/row의
  `index_price` 부재, replay `HistoricalDatasetGap`으로 각각 재현했다.

GREEN(최종):

```powershell
.venv-win\Scripts\python.exe -m pytest -o addopts='' -q tests/auto_trade
# 5863 passed, 1 skipped

.venv-win\Scripts\python.exe -m compileall -q 00_auto_trade/src/auto_trade
# exit 0

$env:PYTHONIOENCODING='utf-8'
.venv-win\Scripts\python.exe scripts/diagnostics/safety_invariant_check.py --paths `
  00_auto_trade/src/auto_trade/observe/market_context.py `
  00_auto_trade/src/auto_trade/observe/latest_context.py `
  00_auto_trade/src/auto_trade/observe/macro_alignment.py `
  00_auto_trade/src/auto_trade/observe/macro_collector.py `
  00_auto_trade/src/auto_trade/strategy/detector.py `
  00_auto_trade/src/auto_trade/strategy/spec.py `
  00_auto_trade/src/auto_trade/strategy/requirements.py `
  00_auto_trade/src/auto_trade/app/scan.py `
  00_auto_trade/src/auto_trade/app/bootstrap.py `
  00_auto_trade/src/auto_trade/app/worker_group.py `
  00_auto_trade/src/auto_trade/scenario/geometry_primitives/ladder.py `
  00_auto_trade/src/auto_trade/infra/observation_snapshots.py `
  00_auto_trade/src/auto_trade/observe/capture.py `
  00_auto_trade/src/auto_trade/observe/sources/binance_rest.py `
  00_auto_trade/src/auto_trade/replay/transport.py tests/auto_trade
# WARNING: 0 errors, 16 warnings

git diff --check
# exit 0
```

안전 경고 16건은 전부 방어 테스트가 의도적으로 포함한 mainnet 공개 URL/금지 order URL fixture이며,
production 변경 파일의 신규 order/signing endpoint 경고는 0이다.

선택적 `ruff`는 현재 venv에 설치돼 있지 않아 실행하지 못했다. dependency는 설치하지 않았고,
`compileall`·전체 pytest·저장소 safety checker·`git diff --check`로 검증했다.

## 독립 검수 판정

- 로컬 `deepseek-r1:14b`, signal-side, `strategy/requirements.py`: 중대 finding/S0 없음.
- 같은 모델의 `observe/macro_alignment.py` S2 2건(“missing universe symbol을 coverage에서 빼서
  coverage를 과대평가”)은 **rejected**. 실코드는 분자가 healthy-present 수, 분모가 고정
  `MACRO_ALIGNMENT_UNIVERSE` 9개라 missing symbol은 0으로 계산되어 coverage를 낮춘다. 회귀 테스트도
  2개 healthy / 9개 universe를 명시 검증한다.
- full diff Qwen 출력은 존재하지 않는 enum/fixture를 생성한 코드 조각 또는 빈 결과여서 전부
  **rejected(환각/비판정)**.
- `/deep-review`는 현재 Codex 세션에 Workflow 실행기가 없고 JS 직접 실행은 top-level `return`
  `SyntaxError`가 나므로 실행 불가. 이 변경은 order/risk/learning review_priority는 아니며, 전체 회귀와
  safety invariant + 로컬 모델 파일별 검수로 보완했다.
- accepted S0/S1: **0**. S0 잔존: **없음**.

## 남은 일

1. durable `macro_observations`와 `observation_snapshots`를 PIT join해 symbol별 rolling
   correlation/beta/lead-lag/residual strength fact를 만든다. closed-session 중복 row는 source
   `event_time` 기준으로 접어야 한다.
2. 위 관계 fact의 최소 표본·coverage·freshness 미달은 macro detector만 abstain하게 하고,
   replay에 global frame이 없으면 live fetch/neutral 합성을 금지한다.
3. 예측력 검증 뒤에만 `CROSS_ASSET_MACRO` detector/active weapon을 편입한다. 전역 방향 veto는 금지다.
4. F축 다음 순서: D6+N4 → N6 → D8+#8. desk screenshot QA는 다음 승인된 앱 기동 때 1회 수행한다.
5. `stash@{0}`의 과거 F-1 partial은 현재 검증된 워킹트리에 이미 대체된 중복 자산이다. 데이터 보존을
   위해 이번 세션에서 drop하지 않았으며, 그대로 pop하면 충돌하므로 사용하지 않는다.
