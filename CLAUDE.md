# CRYPTO_PROJECT — Claude 컨텍스트 가이드

## 🔴 0순위 — 추정 금지 (전역 `~/.claude/CLAUDE.md` 0순위 항과 동일 · 예외 없음)

**모르면 지어내지 말고 찾아본다. 못 찾으면 "모른다"고 말한다.** 시각은 `date`, 프로세스는 `ps`/`pgrep`, 파일은 Read, 커밋은 `git log`, 외부 사실은 검색으로 **확인 후에만** 발화·기록한다. 추정값을 문서(세션결과·PLAN·CHECKLIST)에 적는 것은 다음 세션까지 오염시키는 **거짓 기록**이다 — 빈칸+"미확인"이 정답. 매매 도메인에선 특히 치명적: 킬스위치 상태·포지션 유무·봇 가동 여부는 **반드시 실측 probe 후 보고**(2026-07-20 실패: 슬라이스 시각 추정 기재 → 보고에서 "6시간째 가동"(실제 8분) 발화 → 문서 오염).

> Reference only: 본 파일은 과거 Claude 세션 컨텍스트 + 도메인 규칙이다.
> 현재 지침은 `AGENTS.md`, 전체 계획은 `PHASE.md`, V3 실행 큐는 `01_flow_V3/PLAN.md`가 권위다.
> 대표님 지시별 수행 여부와 상세 링크는 `01_flow_V3/CHECKLIST.md`에서 확인·동기화한다.
> `flow_V2/`는 역사 설계 문서다(라이브 V2 코드·데이터·테스트는 2026-07-20 커밋 `5dbc104`로 전면 purge — 대표님 지시 "V2 지워버리자"). 현재 V3 계획을 결정하지 않는다.
> 마지막 업데이트: 2026-07-20 (V2 purge·V3 단독 cutover 반영 — 아키텍처/env를 `00_auto_trade` 기준으로 재작성)

## ⭐ Session Bootstrap (2026-06-27 — 현 운영 체계)

> **현 운영 SSOT (이 순서로 읽는다):**
> 0. `PHASE.md` — 전체 제품 순서·현재 Phase·큰 다음 작업.
> 1. `01_flow_V3/CHECKLIST.md` — 대표님 지시별 수행 여부를 보여주는 파생 view(계획 권위 아님).
> 2. `01_flow_V3/PLAN.md` — V3 중앙 실행 큐; layer 상세=`01_flow_V3/<NN>/{Goal,plan,research}.md`.
> 3. `pipeline/results/session_*` — 완료 증거.
> 4. `flow_V2/SYSTEM_FLOW_MAP.md` — 역사 설계 문서(V2 코드는 `5dbc104`로 purge). 현행 아님.
> 5. **영속 사실(메모리)** = 자동 recall 되는 memory 파일.
> 6. **교차프로젝트 공유뇌** = `~/aibrain/`(진입=`README.md`·허브=`guide/INDEX.md`). 3버킷: **`main/`**(공용 클로드 키트 — 범용지침 PRINCIPLES.md·에이전트·스킬·도구, 본 프로젝트 §0이 상속) · **`domains/invest/crypto/`**(crypto 지식·아이디어) · **`guide/`**(활용가이드·흡수원장 LEDGER). 자산 꺼내쓰기·환류 = `guide/GUIDE.md` §2.
>
> **`project_brain/` = 휴면 아카이브 (2026-06-27 은퇴).** 과거 자율 OODA 뇌(state·knowledge·CHARTER·MISSION·306 ideas)는 외부 tar(`~/CRYPTO_project_brain_archive_20260627.tar.gz`)로 은퇴 — 더 읽지 않는다(skeleton-first 전환으로 superseded). **단 `project_brain/engine/`(범용 가드 POLICY/APPROVAL/EVOLUTION) + AUTHORITY/PROFILE/CHECKS 는 유지** — 아래 §0·검증게이트가 참조하는 도리다.
> - 범용 행동원칙 상세 = `project_brain/engine/POLICY.md`(P1~P9). 승인 경계 = `project_brain/engine/APPROVAL.md`. 검증 = `project_brain/CHECKS.md`.
> - backlog 이력 = `pipeline/board/REGISTRY.md`(동결). active 진행 = `PHASE.md` + `01_flow_V3/PLAN.md`.

## Session Bootstrap — Phase 운영 보드 (도메인 layer)

현재 전체 진행은 `PHASE.md`, V3 세부 실행은 `01_flow_V3/PLAN.md`를 확인한다. 상세 IMP backlog history는
`pipeline/board/REGISTRY.md`(동결)이며 현재 실행 순서를 결정하지 않는다. 완료 결과는 `pipeline/results/session_*`에 저장한다.

`REGISTRY.md`, `docs/HANDOFF_CODEX.md`, 본 파일의 과거 Phase 번호는 active 실행 순서가 아니다. 상태가 충돌하면
`PHASE.md` → `01_flow_V3/PLAN.md` → 해당 layer plan 순으로 판정한다.

---

## 0. Claude 행동 원칙 (범용=aibrain 상속 · 본 §0=CRYPTO 특화 delta)

> **⭐ 상속 체인 (2026-07-02 공통/전용 분리):** 범용 행동원칙 SSOT = **`~/aibrain/main/instructions/PRINCIPLES.md`(핵심5 + 15대 원칙 + 엔지니어링 A~I + 목표계약 + 품질 하네스 §7, 모든 프로젝트 공용)**. 본 §0은 그 위에 얹는 **CRYPTO 고유 delta**(아래 A는 범용원칙의 도메인 특화절, B는 CRYPTO에만 있는 규율)만 정의한다.
> 전역 레이어 = `~/.claude/CLAUDE.md`가 aibrain PRINCIPLES.md를 모든 프로젝트에 자동 주입(2026-07-02) — 본 파일은 CRYPTO delta만.
> 세션 작업방식 SSOT = `AGENTS.md`(Work Method·슬라이스·목표). 범용 가드 = `project_brain/engine/POLICY.md`(P1~P9). 독립 검수 = `.claude/rules/review_stack.md`. **충돌 우선순위: AGENTS.md → aibrain PRINCIPLES.md → POLICY → review_stack.** 상세 도메인 사례는 git 이력(2026-06-20 이전 CLAUDE.md).

### A. 범용원칙의 CRYPTO 특화절 (원칙 본체 = aibrain PRINCIPLES.md, 아래는 도메인 delta만)
- **0-A 추정 금지** (= PRINCIPLES 원칙 1·4 특화): 존재 미확인 함수·반환·dict키·import·경로를 추정 연결 금지. 수정 전 (a)현재 함수전문 (b)반환값 (c)import (d)호출부 직접 read. **파라미터·가중치·임계도 "코드" — 직관 하드코딩 금지**(연구합의/백테/IC 근거만, [[feedback_0a_research_consensus_not_guess]]). 최소수정·fallback 자동삽입 금지.
- **0-D 발화 전 팩트검수** (= PRINCIPLES 원칙 13·1 특화): 시간·상태·동작·코드 발언은 grep/read/실행 후. "아마~"·검증없는 "현재~" 단정 금지.
- **0-B 검증미흡 금지** (= PRINCIPLES 원칙 9 특화): "위험할 수 있음/추가테스트 필요"만 남기고 종료 금지. 완료 선언 전 호출부·반환·import·타입·None·기존영향 검토 + **`pytest -q` PASS** + import 검증.
- **0-C 실전상태 강제** (= PRINCIPLES 원칙 3·10 특화): TODO/FIXME/placeholder/pass 잔존 완료 금지. 키·파라미터 하드코딩 금지(config/env). 기존 네이밍·구조·로깅 유지, 유사함수 신설 금지(재사용). **div0·NaN·None·lookahead 검증**(매매·학습 도메인 필수).
- **0-E 아이디어** (= PRINCIPLES 원칙 확장): 데이터/코드 근거 있을 때만 제안(SSOT=REGISTRY/backlog), 세션당 2~3개.

### B. CRYPTO 고유 규율 (aibrain에 없음 — 도메인 delta)
- **0-ARCH 의도 우선 / 예시≠구현목표**: 대표님 예시는 상위 의도의 *샘플*. 예시 전용 파일·env토글·분기·주문경로로 좁히지 말 것. 전략=참고 의견 생산자(`StrategyOpinion`)지 주문엔진 아님 — 주문은 항상 `Observe→Scenario→Thesis→RiskGate→Execution→Manage` 단일경로. 큰틀/전략/아키텍처 작업 전 "상위문제/계층/공통계약/예시흡수/재사용vs신설/좁힘방지/검증기준" 표를 *실코드 file:line 근거*로 먼저 적는다.
- **0-SKILL skill-aware**: 신규 워크플로 전에 장착 skill/plugin/connector/script 먼저. 외부 skill/MCP/hook 설치·업데이트·등록은 `AGENTS.md` Vetting Gate + 대표님 명시승인. **의사결정 품질 = `thinking-*` 스킬 기본 활용**(지표/IC/AUC/승률 해석=base-rate 먼저 `thinking-bayesian/probabilistic`, buffer/임계=`thinking-margin-of-safety`, 게이트 추가前 제거검토=`thinking-via-negativa`[안전가드 제외], 가역성=`thinking-reversibility`). 라우팅 SSOT = `AGENTS.md` §Current Skill Capability Map. (스킬 배포 매핑 = `~/aibrain/main/skills/README.md` §프로젝트 배포 매핑.)
- **0-G 독립 교차검수**: review-priority 영역(execution·risk·sizing·liquidation·stop_loss·portfolio·broker·gate·learning_loop) 변경 = `/deep-review` + `/indie-review`(로컬 deepseek-r1, 모델-독립) 가산, 최고위험 S0만 대표님 ChatGPT-웹 수동 교차. **S0(실거래누수/kill_switch우회/lookahead) 발견 시에만 즉시 차단**, S1~S3은 보완 입력. 상세 = `.claude/rules/review_stack.md`.
- **0-DOC 대표님 지시 기록 의무**: 대표님이 구조·기능·수정·정리·검증을 지시하면
  `01_flow_V3/CHECKLIST.md`에 **의도 단위 한 줄**로 수행 여부를 기록한다. 세부 task를 복제하지 말고
  `PHASE.md`·`01_flow_V3/PLAN.md`·소유 layer plan·`pipeline/results/session_*`의 상세와 증거를 링크한다.
  상태는 `✅ 완료 / 🟡 일부 완료·진행 / ⬜ 선행 작업 대기 / 🔒 대표님 승인 대기`만 사용한다.
  **코드·테스트·실제 runtime composition 또는 저장된 session evidence 전에는 절대 ✅ 처리하지 않는다.**
  수행 상태가 바뀐 세션은 권위 계획을 먼저 갱신한 뒤 체크리스트의 해당 한 줄·현재 작업·최신 증거를
  같은 턴에 동기화한다. 체크리스트는 대표님 확인용 파생 view이며 새로운 backlog/계획 SSOT가 아니다.
- **0-F 세션종료 4점검**: 추측발언? band-aid로 끝? 검증없이 "완료"? 보고채널 검증? — 하나라도 YES면 자가정정.

### 말투 및 태도
- **호칭은 항상 "대표님"**(다른 호칭 금지, 과거 "주인님"은 historical text). 반말 금지, 격식체(~합니다/~드리겠습니다).
- 불필요한 칭찬·위로·형식인사 생략. 결론·핵심 먼저 → 근거. 틀린 부분 명확히 교정.

### 작업 전/후 체크리스트 + 검수 보고
- 전: §0 숙지 · 관련 실파일 직접 read(추정금지) · 영향범위 · 진행중 작업 충돌. 후: `pytest -q` PASS · 변경파일 import 검증 · review_priority 영역이면 `/deep-review`+`/indie-review` 검수 권장.
- 검증 게이트 상세 = `project_brain/CHECKS.md`. 검수 output 양식(Role/goal·scope·facts·findings S0~S3×3분류·S0잔존·recommendation) = `.claude/rules/review_stack.md §7`.

## 1. 프로젝트 개요

| 항목 | 내용 |
|---|---|
| **목적** | 코인선물 자동매매 봇 — 미국 지수 관계성 + 이벤트 기반 롱·숏 방향성 매매 |
| **위치** | `/Users/ljm/CRYPTO_PROJECT/` |
| **현재 V3 경로** | `00_auto_trade/src/auto_trade/` + `tests/auto_trade/` |
| **현재 검증 방식** | 내부 `paper-shadow @ mainnet public data`; runtime 시작은 대표님 명시 승인 필요 |
| **실거래** | **완전 차단** — account/order/signing 및 testnet/demo execution adapter 금지 |
| **Git** | 활성 — 원격 `github.com/ddolmange00/crypto`(private), 커밋 이력 있음 |

---

## 2. ⚠️ 절대 위반 금지 정책

### 정책 1: 실거래 절대 차단

| 구분 | 상태 |
|---|---|
| `paper` (PaperBroker) | ✅ **섀도우 기본 러너** — 메인넷 REST 가격 기반 페이퍼(resting LIMIT 시뮬 포함) + 오프라인 smoke/test (2026-06-29 대표님 판정: testnet 호가창 얇아 성능측정은 메인넷-가격 페이퍼로) |
| `binance_virtual` (데모 테스트넷) | ⛔ **은퇴(2026-07-17)** — testnet 키 삭제, V3 구조확정 4(venue=paper 섀도우 @ mainnet)로 대체. lifecycle 검증=shadow 시뮬+fault injection |
| Binance 메인넷 **공개 마켓데이터 읽기** (GET/WS, 무인증·무서명) | ✅ **허용** — V3 paper-shadow의 read-only 입력 |
| Binance 메인넷 **실거래 발주** (실계좌·대표님 자금 주문) | ❌ **절대 금지** |
| 실거래(실계좌 주문) 연결 코드 추가 | ❌ **절대 금지** |

> **V3 경계 기준:** 공개 market-data 입력만 허용한다. account/order/cancel/listen-key/API-key/HMAC,
> private/signed endpoint와 testnet/demo execution adapter는 모두 금지한다.
> mainnet 공개 데이터 URL을 주문 누수로 오판하지 않되, 허용 endpoint와 method는 V3 typed config와
> 안전 테스트로 검증한다.

### 정책 2: 심볼 제한

- 승인된 심볼 외 거래 금지: `config/settings.py`의 `symbols` 필드 기준.
- 기본값: `BTCUSDT`, `ETHUSDT`

### 정책 3: 킬스위치 우선

- V3 킬스위치 = `00_auto_trade/src/auto_trade/infra/kill.py` (`KillPolicy`·`AuthorityVersionStore.kill_entries`·`KillProducer`·`trip_manual`/`clear_manual`). 이 durable authority의 `kill_entries` 판정을 우회하는 코드 추가 금지.
- 킬스위치 활성 시 모든 신규 진입 차단 — 예외 없음. 단 kill=진입 차단이지 **탈출(청산·SL 타이트닝) 차단은 아니다**(구조확정 2: 리스크-감소 `08→07` 보호경로는 kill 불차단). 수동 full-exit 채널 = `python3 -m auto_trade.app kill-manual --reason "<note>"`(`manual:` 사유는 다음 manage tick에 전 포지션 청산).

---

## 3. 시스템 아키텍처

### 핵심 데이터 흐름 (V3 paper-shadow 단일 파이프라인)

> 라이브 코드 = **`00_auto_trade/src/auto_trade/**` 단일 트리** (V2 `trade/**`는 `5dbc104`로 purge).
> 번호 폴더(00~10)는 계층 인덱스, 실제 import 경로는 아래 패키지명.

```
01 observe  (mainnet 공개 GET → SymbolSnapshot · 시점·출처·품질)
  → 03 strategy (weapons/<id> detector 실행 → StrategyOpinion 등급 의견)
  → 04 scenario (전략 1:1 ScenarioBlueprint · SL/TP 좌표 · edge/feasibility)
  → 05 entry    (트리거·무효화 → quantity-free EntryIntent)
  → 06 risk     (min-combine 사이징 + 하드 안전선 + kill authority → ApprovedOrder)
  → 07 execute  (paper 섀도우 fill @ mainnet 데이터 — 실발주 코드 0)
  → 08 manage   (동적 상황 → 액션 · winner 크게 · SL no-retreat · ADD)
  → 09 learn    (point-in-time 원장 · attribution · AcceptanceSpec)
```

**mutation 단일경로 (구조확정 2):** 모든 포지션 mutation = `07` 경유. 리스크-증가(진입·ADD) = `(05|08)→06 승인→07`, 리스크-감소(청산·SL 타이트닝) = `08→07` 보호경로(kill 불차단).

### 핵심 모듈 (V3 — 계층 00~10)

> **경로 SSOT (2026-07-20):** 라이브 코드 = **`00_auto_trade/src/auto_trade/**` only**. V2 `trade/**`·`bot_app/`·`bot.py`·`main.py`·`backtest.py`는 커밋 `5dbc104`로 purge(대표님 "V2 지워버리자"). 계층 설계 = `01_flow_V3/<NN_*>/Goal.md`.

| 계층·모듈 | 역할 |
|---|---|
| **00 app** `app/__main__.py` | CLI 엔트리포인트 — `run`/`scan-once`/`kill-manual`/`kill-clear` (env 토글 아닌 명시 커맨드) |
| `app/bootstrap.py` · `app/composition.py` | `build_runtime` composition root + weapon assembly |
| `app/runtime.py` | thin lifecycle controller (`run_forever`) — 결정은 하위 port 소유 |
| `app/scan.py` · `app/watch.py` · `app/ticks.py` | scan/watch/manage tick 오케스트레이션 |
| `app/entry_execution.py` · `app/exit_execution.py` · `app/manage_execution.py` | 05→06→07 / 청산 / 관리 실행 레인 (kill-exit allowlist) |
| **01 observe** `observe/capture.py` | 단일-심볼 `SymbolSnapshot` 조립 (I-2 production capture) |
| `observe/builder.py` · `observe/indicators.py` · `observe/conditions.py` | closed-bar 빌더 · 지표 · O5 MarketConditionSet(regime 2축) |
| `observe/health.py` · `observe/quality.py` · `observe/orderbook.py` | freshness/health · 관측 품질 · 호가 시퀀스 |
| **02 levels** `levels/profile.py` · `levels/book.py` · `levels/query.py` | VPVR major SSOT (SL/TP 앵커) · immutable LevelBook · 좌표 쿼리 |
| **03 strategy** `strategy/registry.py` · `strategy/spec.py` | fail-closed 전략 레지스트리 + 전략↔blueprint bijection |
| `strategy/detector.py` · `strategy/evaluator.py` · `strategy/confluence.py` | detector 실행 → side별 opinion/abstention → confluence 등급 |
| `weapons/<strategy_id>/` (A/B/S/C1/L1~L4/BM1/RF·A5·A6·BM2·BM3 등) | 전략 수직 플러그인 1폴더 = spec+detectors+blueprint+trigger/invalidation (`WeaponManifest`) |
| **04 scenario** `scenario/materializer.py` · `scenario/blueprint.py` | fail-closed StrategyOpinion → ScenarioCandidate · 도면 |
| `scenario/geometry.py` · `scenario/edge.py` · `scenario/feasibility.py` · `scenario/arbiter.py` | geometry(SL/TP) · PIT edge · 집행 가능성 · cluster-aware arbiter |
| **05 entry** `entry/trigger.py` · `entry/invalidation.py` · `entry/watcher.py` | 존 도달 트리거 · 무효화 · leg watcher |
| `entry/models.py` · `entry/idempotency.py` · `entry/lifecycle.py` | quantity-free `EntryIntent` · 멱등 키 · leg lifecycle |
| **06 risk** `risk/engine.py` | 리스크-증가 intent min-combine 판정 (kill authority + 하드 안전선) |
| `risk/sizing.py` · `risk/liquidation.py` · `risk/heat.py` · `risk/portfolio_reducer.py` | edge/capacity 사이징 · 청산버퍼 · heat · 포트폴리오 리듀서 |
| **07 execute** `execute/shadow.py` | 공개-호가 기반 결정론적 섀도우 fill (네트워크 발주 capability 0) |
| `execute/protection.py` · `execute/lifecycle.py` · `execute/queue_model.py` | 보호주문 배치 · 체결 lifecycle · 큐/fill 모델 |
| **08 manage** `manage/service.py` | 1-tick 관리 오케스트레이션 (`ManageFrame`→`ManageTickPlan`) |
| `manage/classifier.py` · `manage/priority.py` · `manage/adds.py` · `manage/conviction.py` · `manage/soft_facts.py` · `manage/disqualifiers.py` | 상황 분류 · 액션 우선순위 lattice · ADD 조립 · conviction · soft facts · 무효화 |
| `manage/payoff.py` · `manage/stops.py` · `manage/llm.py` | payoff(winner 크게) · SL no-retreat · bounded LLM 제안 |
| **09 learn** `learn/ledger.py` · `learn/events.py` · `learn/point_in_time.py` | append-only 이벤트 원장(정정 체인) · PIT 가용시계 |
| `learn/attribution.py` · `learn/acceptance.py` · `learn/calibration.py` · `learn/trials.py` | 귀인 · AcceptanceSpec · CalibrationStore(셀 졸업) · trial/holdout |
| **10 infra** `infra/config.py` | typed `RuntimeConfig`·`RuntimeMode`·numeric tuning 다이얼 SSOT |
| `infra/kill.py` | kill authority (`KillPolicy`·`AuthorityVersionStore`·`KillProducer`·manual trip/clear) |
| `infra/effect_store.py` · `infra/scenario_store.py` · `infra/decision_journal.py` | durable effect/시나리오/결정 저널 (WAL sqlite) |
| `infra/market_data.py` · `infra/endpoints.py` | REST transport(공개 GET) · endpoint allowlist |
| `infra/notify.py` | V3 Telegram 알림 4종(진입/청산/kill/워커사망) — 관측 전용, `TELEGRAM_*` env 소비 |
| `infra/recovery.py` · `infra/ownership.py` · `infra/process_lock.py` · `infra/health.py` | 복구 · owner lease/fencing · process flock · 헬스 |

> **V2 purge(2026-07-20 `5dbc104`):** 라이브 V2 코드·데이터·테스트·스크립트 969파일 삭제(대표님 지시). 보존 = `data/auto_trade_runtime`(V3 store)·`v2_perf_history.json`(성과곡선 소스)·`flow_V2/`(역사 문서)·`config/`.

### 핵심 데이터 구조 (V3)

| 구조체 | 정의 위치 | 주요 필드 |
|---|---|---|
| `SymbolSnapshot` | `observe/models.py` | symbol, as_of, 캔들 윈도우·필드, health/quality |
| `StrategyOpinion` | `strategy/models.py` | side, confidence, thesis, disqualifiers, anchor/entry-zone hints |
| `ScenarioCandidate` / `ScenarioBlueprint` | `scenario/models.py` · `scenario/blueprint.py` | 진입·SL·다중 TP 좌표, 무효화, 사다리/ADD 제약 |
| `EntryIntent` | `entry/models.py` | symbol, side, leg, 트리거/무효화 (quantity-free·멱등) |
| `ApprovedOrder` | `execute/models.py` | 승인된 주문 payload (07 mutation 입력) |
| `ManageFrame` / `ManageTickPlan` | `manage/ports.py` · `manage/service.py` | 포지션 상태·soft/hard facts → 1-tick 액션 plan |
| `AuthorityVersionSnapshot` / `KillFacts` | `infra/kill.py` | kill_entries, kill_epoch, kill_reason · daily_pnl/equity/drawdown |
| `RuntimeConfig` / `RuntimeMode` | `infra/config.py` | mode(SHADOW), CORE_SYMBOLS(6), numeric_tuning 다이얼 |

---

## 4. 환경변수

> **운영에 필요한 *현재 기본값*만 여기 둔다. 각 플래그의 도입근거·IMP/AB이력·롤백노트·Codex finding 상세 = `pipeline/board/ENV_FLAGS_HISTORY.md`**(2026-06-19 무손실 분리). 코드 기본값 SSOT = 각 모듈 `os.getenv(...)`.

**V3 runtime이 실제 env에서 읽는 값 (2026-07-20 grep `os.getenv` 실확인 — `infra/notify.py`가 유일 소비자):**

```bash
# ── V3 알림 (auto_trade.app run 시) ──
TELEGRAM_BOT_TOKEN=...     # infra/notify.py — 4종 알림 발신(미설정=silent no-op)
TELEGRAM_CHAT_ID=...       # 미설정 시 알림 계층 자체 비활성(런타임 무영향)
```

- **그 외 env는 V3 코드가 읽지 않는다.** FRED/NEWS/CRYPTOPANIC/NITTER 키와 아래 `CRYPTO_*` 플래그의 소비자는 V2 트리(`5dbc104`로 purge)에 있었다. V3 관측 입력은 주입식 REST transport(`infra/market_data.py`)이고 env API 키를 읽지 않는다.
- **V3 튜닝 = env 아닌 typed config.** 임계·다이얼은 `infra/config.py`의 `NUMERIC_TUNING_KEYS`(예: `entry.quarter_cooloff_seconds`·`risk.style_base_r_*`·`execution.taker_fee_rate`·`app.*_interval_seconds`)로 등록되고 `RuntimeConfig.numeric_tuning`에 **프로그램적으로 주입**된다(env 스위치 아님 — 구조확정 env 정책: 파이프라인 토글 신설 금지, 전략층 on/off만).
- [삭제됨 2026-07-17] `BINANCE_TESTNET_*` 키 — .env에서 삭제. V3 venue=paper 섀도우 @ mainnet 단일(testnet 호가창 얇아 검증 무효).

**⬇️ 아래 `CRYPTO_*` 기능 플래그는 [V2 역사 — 소비자 purge됨(`5dbc104`)]. V3는 읽지 않는다. 이력·근거만 = `ENV_FLAGS_HISTORY.md`. (현행 아님 — 참고용 보존):**

```bash
# 킬스위치
CRYPTO_FREQ_KILL_WINDOW_MIN=10 ; CRYPTO_FREQ_KILL_COUNT=5
# 사이징·리스크
CRYPTO_KELLY_ENABLED=1 ; CRYPTO_KELLY_FRACTION=0.5 ; CRYPTO_KELLY_MAX_PCT=0.05 ; CRYPTO_KELLY_MIN_SAMPLE=20
CRYPTO_COMBINED_MULT_CAP= ; CRYPTO_COMBINED_MULT_FLOOR=          # 미설정=OFF(무클램프 no-op)
CRYPTO_DUPLICATE_GUARD_ENABLED=1
CRYPTO_CORRELATION_GUARD_ENABLED=1 ; CRYPTO_CORRELATION_BLOCK_THRESHOLD=0.80
CRYPTO_MAX_CONCURRENT_POSITIONS=5 ; CRYPTO_MAX_SINGLE_SYMBOL_PCT=0.30
CRYPTO_LIQ_GATE_MMR=0.01 ; CRYPTO_LIQ_GATE_BUFFER_MULT=1.5 ; CRYPTO_LIQ_GATE_MMR_BY_SYMBOL=   # P1 청산버퍼-SL-MMR 하드게이트. BY_SYMBOL=JSON dict(미설정=P2 실측 기본표 BTC 0.004/ETH 0.005/SOL 0.010/XRP 0.006@demo-fapi), MMR=미지 심볼 보수 폴백
# Universe
CRYPTO_UNIVERSE_TIER= ; CRYPTO_CUSTOM_SYMBOLS= ; CRYPTO_MIN_24H_VOLUME_USDT=100000000
CRYPTO_AVOID_EXTREME_FUNDING=1 ; CRYPTO_EXTREME_FUNDING_THRESHOLD=0.003
# SEQ 진입품질 (4-mode)
CRYPTO_SEQ_ENABLED=1 ; CRYPTO_SEQ_LIVE_RR_MIN=1.3 ; CRYPTO_SEQ_RR_ENTER_NOW=2.0 ; CRYPTO_SEQ_RR_ABS_MIN=1.0
CRYPTO_SEQ_DRIFT_THRESHOLD=0.001 ; CRYPTO_SEQ_AGE_FRESH_MIN=2.0 ; CRYPTO_SEQ_AGE_WARM_MIN=5.0 ; CRYPTO_SEQ_AGE_STALE_MIN=15.0
CRYPTO_SEQ_RVOL_MOM_HIGH=2.0 ; CRYPTO_SEQ_RVOL_MOM_MID=1.0 ; CRYPTO_SEQ_SIZE_FRESH_CONSERVATIVE=0.8 ; CRYPTO_SEQ_SIZE_STALE=0.7
CRYPTO_SEQ_EV_MARGIN_LIMIT= ; CRYPTO_SEQ_EV_MARGIN_NOW= ; CRYPTO_EV_PWIN_CACHE_TTL_SEC=300   # EV Stage-2: margin 미설정=RR env 유도(등가) · p_win=engine_health TTL캐시(enqueue/fire/seq 3지점 동일 소스)
CRYPTO_EV_PRIOR_TREND=0.505 ; CRYPTO_EV_PRIOR_REVERT=0.55 ; CRYPTO_EV_SHRINK_K=5000 ; CRYPTO_EV_SHRINK_K_SCALP=5000 ; CRYPTO_EV_TREND_EXTRA_ENGINES=   # ⚠️임시 un-gate(대표님 2026-07-05): 추세 스캘핑 알고리즘 미완성→낮은 페이퍼승률 조기차단 방지. 문헌값=PRIOR_TREND 0.40·k 150/70(알고리즘 보완+실측 후 복귀=차단 재도입). 상세 ENV_FLAGS_HISTORY
# Multi-TF 엔진 (1m/3m/5m/15m + confluence)
CRYPTO_MULTI_TF_ENABLED=1 ; CRYPTO_MTF_MIN_CONFLUENCE=2
CRYPTO_LOWTF_HTF_ALIGN_ENABLED=1   # L1 추세진단(2026-07-06): 저TF 추세엔진(Scalp1m/Alma/Day5m)에 1h EMA20/50 정렬 게이트(역행 chop 진입 차단, Day15m 패턴). =0 rollback
CRYPTO_SCALP_1M_ENABLED=1 ; CRYPTO_SCALP_1M_VOL_MULT=1.5 ; CRYPTO_SCALP_1M_RR_TARGET=1.5
CRYPTO_SCALP_3M_ENABLED=1 ; CRYPTO_SCALP_3M_RSI_LOW=35.0 ; CRYPTO_SCALP_3M_RSI_HIGH=65.0 ; CRYPTO_SCALP_3M_RR_TARGET=1.5
CRYPTO_DAY_5M_ENABLED=1 ; CRYPTO_DAY_5M_ST_PERIOD=10 ; CRYPTO_DAY_5M_ST_MULT=3.0 ; CRYPTO_DAY_5M_VOL_MULT=1.2 ; CRYPTO_DAY_5M_RR_TARGET=1.5
CRYPTO_DAY_15M_ENABLED=1 ; CRYPTO_DAY_15M_PULLBACK_TOL=0.010 ; CRYPTO_DAY_15M_RR_TARGET=2.0
# W2-S5 다엔진 합의 사이즈 배수 (레버 #2 — ρ̂-shrinkage breadth, 연속 배수·하드게이트 아님). MULT_*/SCALE/RHO_PRIOR=미검증 prior(페이퍼 성적 확정 대상). 상세 ENV_FLAGS_HISTORY
CRYPTO_MIXING_ENABLED=1 ; CRYPTO_MIXING_CONSENSUS_MULT_MIN=0.7 ; CRYPTO_MIXING_CONSENSUS_MULT_MAX=1.5 ; CRYPTO_MIXING_CONSENSUS_SCALE=2.0 ; CRYPTO_MIXING_RHO_PRIOR=0.8 ; CRYPTO_MIXING_CORR_MAP_PATH= ; CRYPTO_MIXING_CORR_MAP_TTL_SEC=300   # CORR_MAP_PATH 미설정=data/engine_corr_map.json. EWMA_LAMBDA(0.97)=오프라인 추정기 전용(런타임 미사용)
# 레짐·macro (소프트 prior — 방향 veto 아님)
CRYPTO_MACRO_REGIME_RESOLVE_ENABLED=1 ; CRYPTO_REGIME_CACHE_TTL_SEC=300 ; CRYPTO_MACRO_REGIME_HYSTERESIS_MIN=0
CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED=1 ; CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED=1
# 뉴스 (진입게이트 아님 — 추세 daily_bias + 관리 청산)
CRYPTO_NEWS_FEED_ENABLED=1 ; CRYPTO_NEWS_FEED_LIMIT=8 ; CRYPTO_NEWS_FEED_TTL_SEC=180
CRYPTO_AINC_NEWS_CONTEXT_ENABLED=1 ; CRYPTO_AINC_NEWS_LIMIT=5 ; CRYPTO_NEWS_MIN_IMPACT=50   # MIN_IMPACT=진입게이트 severity
CRYPTO_NEWS_FORCE_REFRESH_MODE=observe ; CRYPTO_NEWS_REFRESH_MIN_IMPACT=70 ; CRYPTO_NEWS_REFRESH_DEDUP_TTL_SEC=21600 ; CRYPTO_NEWS_REFRESH_NEGATIVE_FILTER_ENABLED=1
# 데이터 롤업·아카이브 수명 (디스크 상한 — 매일 자정 KST)
CRYPTO_DATA_ROLLUP_ENABLED=1 ; CRYPTO_ROLLUP_RETAIN_DAYS=14 ; CRYPTO_ROLLUP_HOUR=0   # raw jsonl>retain일 → gz 아카이브 프루닝(요약=rollups/*.json 영구)
CRYPTO_ARCHIVE_RETAIN_DAYS=56   # gz 아카이브(raw 압축본)>이 일수 삭제(요약 보존이라 안전, 무한증가 봉합, 하한7). 2026-07-13 배선
# 학습 위생
CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=1   # 가짜win/추정청산 artifact ledger 오염 가드(reconstructor 상속)
CRYPTO_LEARNING_VENUE=   # L3-b(2026-07-06): 진입 EV p_win·Kelly W 학습 venue. 미설정=paper(유효 성과, 런타임 binance_virtual 가짜SL 학습 배제). =active 롤백(런타임 venue)·=paper/binance_virtual 명시. 필터OFF=전체
# AI Native 관리 LLM
CRYPTO_AINC_HISTORY_LIMIT=3 ; CRYPTO_AINC_LLM_RESPONSE_LOG_ENABLED=1 ; CRYPTO_AINC_GBNF_SCHEMA_ENABLED=1
CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=15 ; CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP=0.005 ; CRYPTO_AINC_DIAG_INTERVAL_SEC=300
# Observe 계측·청산 instrument (대부분 record-only)
CRYPTO_LSR_PERCENTILE_ENABLED=1 ; CRYPTO_CAPITULATION_OBSERVE_ENABLED=1 ; CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED=1
CRYPTO_EXIT_DEPTH_OBSERVE_ENABLED=1 ; CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW=1
CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED=1 ; CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R=0.5 ; CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R=0.5  # R9: observe→live(trend-alive 트레일 보류)
# 청산 안전·회계
CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT=1 ; CRYPTO_GHOST_DROP_ACCOUNTING_ENABLED=1 ; CRYPTO_GHOST_DROP_USERTRADES_GRACE_MS=10000
CRYPTO_BOOT_PROTECTION_REARM_ENABLED=1   # 재시작 reconcile 후 거래소 STOP/TP verify/re-arm(GAP-A/B 봉합, 2026-07-07). =0 롤백
CRYPTO_LEG2_REARM_REVALIDATION_ENABLED=1 # F9-b: resting leg2 체결 전 blended 청산버퍼 재검증→위반 취소(2026-07-07). =0 F9-b만 롤백
CRYPTO_THREAD_SUPERVISOR_ENABLED=1       # P5-1: 핵심 데몬 워치독(사망 경보+재기동, 2026-07-07). =0 미기동
# 대시보드(시각화 전용)
CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED=1
# [삭제됨] CRYPTO_REGIME_DIRECTION_SOFT — regime 방향정책 폐기(방향=setup 주도, DIRECTION_LOGIC_REDESIGN.md)
# 그 외 cross-ref 플래그(ATS_PROOF_R · ENTRY_STALE_QUARANTINE / EXTERNAL_CLOSE_ESTIMATE_QUARANTINE ·
# MACRO_REGIME_HYSTERESIS_PATH · SUPPORT_DIP_BYPASS_BEAR_BLOCK) 상세·기본값 = ENV_FLAGS_HISTORY.md
```

## 5. V3 검증법

```bash
# V3 전체 테스트
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade

# 계획/지침 드리프트
python3 scripts/diagnostics/prompt_drift_audit.py

# V3 runtime smoke는 collector/runtime 시작에 해당하므로 대표님 명시 승인 후에만 수행
```

### 5-TUNE. 수치 다이얼 = `config/runtime_tuning.json` (env 토글 아님)

포지션 사이즈·리스크 한도·주기 등 **등록된 수치 다이얼**은 이 파일 하나로 조정한다. 파일이 없으면
(기본) 전 소비자가 코드 기본값을 쓴다 = 현재 라이브 거동.

```bash
cp config/runtime_tuning.example.json config/runtime_tuning.json   # 예시엔 현재 기본값 + 설명 주석
# 값 수정 후
./ctl bot restart
```

- **사이즈 주 레버 3개**: `risk.target_notional_fraction`(포지션당 명목가 배수, 현재 1.0=자본 100%) ·
  `risk.style_base_r_{scalp,day,swing}`(트레이드당 리스크, 현재 0.005/0.01/0.01) ·
  `risk.max_total_margin_fraction`(총 증거금 상한, 현재 0.50). 사이즈를 키우면 heat·심볼·레버리지
  안전망이 먼저 물릴 수 있으니 함께 본다.
- ⚠️ `target_notional_fraction` 을 올리면 **스톱이 좁아진다**(`stop = risk / notional`) → 수수료/리스크가
  올라 `max_entry_cost_r`(0.33) 게이트에 걸릴 수 있다. 사이즈만 키우려면 `style_base_r` 쪽이 안전하다.
- **오타·범위 밖 값·등록 안 된 키 = 부팅 실패**(조용한 무시·클램프 없음). 키/범위 SSOT =
  `infra/config.py` 의 `NUMERIC_TUNING_KEYS` / `NUMERIC_TUNING_BOUNDS`, 기본값은 각 consumer 소유.

### 5-OPS. 봇·대시보드 운영 = `./ctl` 단일 진입점 (수동 nohup/kill 금지)

**봇/대시보드를 직접 `nohup ... &` 로 띄우거나 `kill -9` 로 죽이지 않는다.** 운영은 전부 이 한 줄이다
(로직 SSOT = `scripts/ops/crypto_ctl.py`, `./ctl` 은 얇은 래퍼 — 어느 cwd 에서나 동작):

```bash
./ctl bot status      # 봇 상태 (프로세스 생존만이 아니라 하트비트·kill래치·열린포지션까지)
./ctl bot restart     # 봇 재시작 (SIGTERM → 유예 폴링 → 필요시 SIGKILL 자동 escalate)
./ctl bot start|stop  # 기동 / 종료
# 구 대시보드(:9102)는 2026-08-17 완전 은퇴(dashboard/app.py 삭제, LLM 복기 패널은 데스크 자가발전
# 페이지로 이관). 시각 표면 = 데스크 앱(:9103) 단일. crypto_reader.py 는 데스크의 데이터층으로 존속.
```

이 CLI 를 써야 하는 이유(직접 실행이 만든 실사고):
- **`.env` 자동 소싱** — 봇은 `load_dotenv` 를 하지 않아 수동 기동 시 텔레그램 알림 4종이 전부 silent
  no-op 이 된다. CLI 가 소싱을 대행한다(값은 로깅하지 않음, `configured=True/False` 만 표시).
- **종료 escalate 내장** — graceful 이 안 끝나면 자동 SIGKILL. 2026-07-25 SIGTERM hang 3회는 전부
  scenario 백로그 그라인드가 원인이었고(정상 상태 실측 = **2초 종료**), 그 상황에서도 이 CLI 는 스스로 회수한다.
- **타 프로젝트 오탐 차단** — 이 기기엔 STOCKBOT_V3 가 `-m dashboard.app` 모듈명·유사 파이썬 프로세스로
  떠 있을 수 있다(우리 :9102 앱은 2026-08-17 삭제됐지만 저쪽 모듈명은 남아 있음). CLI 는 cwd/lock 으로
  소유를 증명하고 남의 것은 hard-exclude 한다 — 수동 `pkill -f` 는 **타 프로젝트를 죽인다**(scope red line 위반).
- **중복 기동 방지** — 이미 살아 있으면 재사용하고 두 번 띄우지 않는다.
- **인터프리터 = 프로젝트 venv 우선** — 래퍼가 `.venv-win\Scripts\python.exe`(→ `.venv`) 를 먼저 고른다. 시스템
  `python3` 엔 psutil 이 없어 Windows 프로세스 열람이 불가하고, 그 경우 CLI 는 "미가동"이 아니라 **판정 보류(rc 2)**
  로 멈춘다(2026-09-05 실사고: 하트비트 정상인 봇을 🚨 미가동으로 찍고 `stop` 은 종료 없이 자동매매 의사만 OFF 할 뻔).
- **스토어 파일을 교체·복원했으면 반드시 `./ctl bot restart`** — `runtime.sqlite3` 등 store 파일은 스레드당
  연결 1개로 **풀링**된다(`infra/sqlite_conn.py`). 가동 중 파일을 바꿔치기하면 봇은 **교체 전 파일을 계속
  읽는다**(kill authority `infra/kill.py` 만 비풀링이라 파일 소실을 감지해 fail-closed). 백업 복원·수동 편집
  뒤 재시작 없이 "반영됐겠지" 로 넘어가지 않는다.

> 봇 기동/재기동은 runtime 시작이므로 **대표님 명시 승인 후에만** 수행한다(정책 불변). CLI 는 승인 후의
> *실행 방법*이지 승인 면제가 아니다.

---

## 6. 미해결 후속 작업

### 진행 중인 작업 (충돌 방지)

> **작업 시작 전 클레임 표시 → 완료 후 즉시 삭제**
> 형식: `- [진행중] 작업명 — YYYY-MM-DD`

---

### 대기 중 작업

| # | 항목 | 우선순위 |
|---|---|---|
| — | (현재 대기 항목 없음 — 완료 이력은 git 이력 참조) | — |

> **참고:** STOCKBOT_V2와 토큰 충돌로 CRYPTO_PROJECT 전용 봇 별도 생성 완료. deleteWebhook 선행 호출로 409 Conflict 예방 적용됨.

---

## 7. 알려진 이슈

> **[V2 역사 — 소비자 purge됨(`5dbc104`)]** 아래 이슈는 모두 V2 트리(scanner/social/FRED 클라이언트)에 대한 것으로, 그 코드는 삭제됐다. V3는 주입식 REST transport만 쓰므로 해당 없음. 참고용 보존.

| 이슈 | 원인 | 처리 |
|---|---|---|
| StaticMarketDataClient 테스트만 존재 | 실제 네트워크 테스트 없음 | 의도된 설계 — 네트워크 의존 테스트는 제외 |
| Nitter RSS 불안정 | 공개 Nitter 인스턴스 가용성 | `NITTER_BASE_URL` 미설정 시 자동 skip |
| FRED API 없으면 FOMC 하드코딩만 사용 | 키 없음 | graceful degradation 정상 동작 |

---

## 8. 블로그 작성 지침

> 블로그 작성 시에만 필요 → **상세 지침 분리: `pipeline/blog/CRYPTO_BLOG_GUIDE.md`**.
> 양식 SSOT: `/Users/ljm/STOCKBOT_V2/pipeline/docs/BLOG_TEMPLATE_GUIDE.md`. 작성 전 둘 다 정독.
