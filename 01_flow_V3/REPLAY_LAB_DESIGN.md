---
type: design
status: discussion_draft
updated: 2026-07-29
author: Grok (independent design; absorbs Codex PROPOSAL-REPLAY + Claude 07-29 replay needs)
scope: production-parity V3 full-path replay / backtest lab
authority: non-SSOT until owner adoption into PLAN.md / layer plans
code_target: scripts/v3_replay.py (thin CLI) + auto_trade.app replay composition + auto_trade.infra historical + execute fill simulator + learn trial/report
does_not_create: 11th domain layer, parallel order path, mainnet/order capability
---

# V3 Replay Lab — 심층 설계 (토론본)

> **한 줄:** 캔들에 전략 함수만 돌리는 백테가 아니라, **production과 같은 `WeaponManifest → 01…09` 경로**를
> 과거 시점에서 재생하고, **비용 이후 손익·차단 사유·관리 액션·기회비용**을 한 거래 단위로 역추적하는 터미널 프로그램.
>
> 이 문서는 구현 착수 전 **계약 설계**다. 채택 시 `01_flow_V3/PLAN.md`와 소유 계층 plan에 흡수한다.

---

## 0. 왜 이 프로그램이 필요한가

### 0.1 대표님/제품 요구 (실측·문서에서 확인된 것)

| 출처 | 요구 |
|---|---|
| Claude `DESIGN_GROUND_UP` | 품질 게이트 신설의 **선행조건 = 리플레이**. 임계를 추측으로 못 박지 않음 |
| Claude 기회 전수 | “생성 → 과거 검증” — 무엇을 놓쳤는지 커버리지 갭으로 답함 |
| Codex `OWNER_INTENT-05` | 전략 발화부터 최종 net-R까지 **한 번에 보이는** 전용 백테스터 |
| 수익 주장 | 진입 1건이 왕복 수수료(~0.10R)를 넘는 순이익을 남기는지 **전 시스템 비용 포함**으로 검증 |
| cascade_backtest 교훈 | 축약 하니스는 같은-봉 관통 미검사·gross/net 미분해로 **가짜 양수**를 만든다 |

### 0.2 현재 자산 vs 구멍 (inspected scope)

**이미 있다 (재사용, 복제 금지):**

| 자산 | 위치 | Replay Lab에서의 역할 |
|---|---|---|
| `WeaponManifest` | `strategy/manifest.py` | 원자 입력 단위 (strategy+detectors+blueprint+trigger/invalidation) |
| `build_runtime(transport=, clock=)` | `app/bootstrap.py:431+` | production composition 이음새 — 주석이 이미 historical replay를 전제 |
| `PublicRestTransport` | `observe/sources/base.py` | 네트워크 I/O 주입 포트 |
| `ExchangeClock` 대체 가능 clock | bootstrap 주석 | 과거 timeline 공급 (live offset 1.0s 거부 문제 해결) |
| Shadow fill / book | `execute/shadow.py` | aggressive fill, fee, slippage_bps, book `as_of` lookahead fail-closed |
| Fee SSOT | `infra/config.py` `execution.taker_fee_rate` / `maker_fee_rate` | 라이브와 동일 다이얼 |
| Manage reducers / lifecycle | `manage/*`, `entry/lifecycle.py` | pure/replayable 조각 |
| `AcceptanceSpec` · `Campaign` · `TrialRecord` | `learn/acceptance.py`, `learn/trials.py` | 승격 계약 (현재 TrialLedger는 **in-memory**) |
| 연구 스크립트 | `scripts/analysis/cascade_backtest.py`, `scripts/research/*` | **가설 스크리닝** 전용 — 전 시스템 결과와 동일하다고 표시 금지 |

**없다 (이 설계가 닫는 것):**

- weapon 1개를 production과 같은 경로로 `01→…→09` 재생하는 **durable 범용 CLI**
- PIT historical dataset manifest + fidelity 등급
- run 격리 store (live `data/auto_trade_runtime` 오염 0)
- decision stream 공유 capital profiles (BASE/AGGRESSIVE/STRESS)
- 단건 `inspect` (opinion→risk→fill→manage→net-R 시간순)
- trial ledger의 durable 착지와 replay run → Campaign 참조 조인

### 0.3 절대 하지 않는 것

1. **11번 도메인 계층 신설** — replay는 00의 **대체 composition**, 성과 권위는 09.
2. **스크립트 안에 strategy/scenario/manage 로직 복제** — cascade_backtest가 남긴 함정.
3. **live runtime store 읽기/쓰기** — paper 봇과 파일 공유 금지.
4. **mainnet 주문·서명·private endpoint** — public historical GET 또는 로컬 캐시만.
5. **백테 고성과 → 자동 시드/레버리지/전략 승격** — 제안만, 승격은 AcceptanceSpec + 사람/계약.
6. **SYNTHETIC/MISSING 필수로 돌린 결과를 “실전 검증됨”으로 표시**.

---

## 1. 제품 정의

### 1.1 사용자가 보는 질문

대표님이 터미널에서 답할 수 있어야 하는 질문:

1. 이 무기(또는 roster)가 **기간 T·심볼 S**에서 언제 발화했는가?
2. 시나리오·트리거·무효화·**risk deny 사유**는 무엇이었는가?
3. 체결·부분체결·미스·보호주문·manage 액션 후 **net-R 구성**은?
4. 수수료/스프레드/슬리피지/funding을 빼면 남는가? (**gross vs net**)
5. 같은 decision stream에 **자본을 키우면** 수익만 커지나, 파산 경로인가? (profiles)
6. 품질 게이트 후보 임계를 **과거에서 검증**하면 통과 빈도·기회손실은?
7. 이 결과는 **미래 누설·같은-봉 모호·합성 데이터** 없이 재현 가능한가?

### 1.2 한 실행의 의미

```text
ReplayRun
  = frozen (code_digest × config_digest × weapon_roster_digest
            × dataset_manifest_digest × fidelity_policy
            × capital_profile_set × AcceptanceSpec? )
  + event-time 진행
  + isolated stores
  + production domain reducers
  → sealed artifact (metrics + trade index + event digests)
```

동일 digest 재실행 → **byte-stable** 메트릭·trade id 목록 (완료 기준 §9).

### 1.3 모드 (CLI 표면)

| 명령 | 목적 |
|---|---|
| `dataset build \| validate \| show` | 역사 데이터 수집·검증·fidelity 고정 |
| `run` | 단일 weapon 또는 roster 전 경로 재생 |
| `compare` | 여러 weapon/config를 같은 dataset·기간에 병렬 비교 |
| `inspect` | trade-id 또는 time 구간 단건 시간순 복기 |
| `funnel` | frames→opinions→scenarios→trigger→risk→fill→close 깔때기 |
| `coverage` | 기회 정의 대비 무기 탐지 커버리지 (Claude 방법론) |
| `promote-check` | frozen AcceptanceSpec 대비 메트릭 (holdout 1회 개봉 규칙) |
| `doctor` | seam/import/digest/isolation 자가진단 |

얇은 CLI만 `scripts/v3_replay.py` (또는 `python -m auto_trade.app replay …`).  
도메인 로직은 패키지 안.

---

## 2. 아키텍처

### 2.1 핵심 원리: Production-parity virtual runtime

```text
                    ┌─────────────────────────────────────┐
                    │  production domain (공유, 복제 금지)   │
                    │  01 observe · 02 levels · 03 strategy │
                    │  04 scenario · 05 entry · 06 risk     │
                    │  07 execute models · 08 manage        │
                    │  09 learn attribution/acceptance       │
                    └─────────────────────────────────────┘
                                      ▲
                                      │ typed ports only
          ┌───────────────────────────┴───────────────────────────┐
          │              Replay Composition Root (00 계열)          │
          │  VirtualClock · HistoricalTransport · IsolatedStores    │
          │  ReplayFillAdapter · TraceSink · CapitalProfileDriver   │
          └───────────────────────────┬───────────────────────────┘
                                      │
                    ┌─────────────────┴─────────────────┐
                    │  live paper                         │
                    │  Urllib transport · ExchangeClock   │
                    │  data/auto_trade_runtime            │
                    └─────────────────────────────────────┘
```

**live와 replay에서 달라지는 것 = 시간 · 입력 source · store 경로 · effect adapter · notifier.**  
전략/도면/워처/리스크/관리 **구현체는 동일 import**.

기존 이음새 (실코드):

```text
build_runtime(config, base_path=..., transport=..., clock=...)
```

- `transport`: 테스트/리플레이 fake 주입 이미 문서화 (`bootstrap.py:440+`)
- `clock`: historical `event_time`이 host now보다 며칠 과거여도 `ExchangeClock` 1.0s 거부를 피하려면 **timeline 객체 주입 필수** (같은 주석)

Replay composition은 이 함수를 확장하거나 병렬 `build_replay_runtime(...)`을 두되, **도메인 조립 로직을 복제하지 않고** shared assembler를 호출한다.

### 2.2 소유권 (계층 귀속)

| 책임 | 소유 | 비소유 |
|---|---|---|
| CLI 파싱·exit code | `scripts/v3_replay.py` 또는 `app` CLI | 도메인 수식 |
| runtime 조립·use-case cadence | `app` replay composition | strategy 판단 |
| PIT 데이터·cache·digest·결측 | `infra` historical source | 진입 승인 |
| fill/protection/cost 시뮬 (historical book 해상도 제약 포함) | `execute` | 시나리오 좌표 |
| folds·trial·metrics·attribution·AcceptanceSpec·report | `learn` | 주문 제출 |
| weapon 정의 | `weapons/<id>/` | 백테 전용 분기 |

**새 11번 레이어 없음.**

### 2.3 패키지 착지 (제안)

```text
00_auto_trade/src/auto_trade/
  app/
    replay/
      composition.py      # build_replay_runtime
      driver.py           # event loop / cadence over virtual time
      inspect.py          # trade timeline assembly
  infra/
    historical/
      dataset.py          # DatasetManifest load/validate
      transport.py        # PublicRestTransport over local cache
      clock.py            # VirtualExchangeClock
      fidelity.py         # field-class tags
      digests.py
  execute/
    historical_book.py    # bar/trade/depth → ShadowBook (fidelity-tagged)
    # existing shadow.py fill sims reused
  learn/
    replay_metrics.py
    replay_report.py
    trial_store.py        # durable TrialLedger (today: InMemory only)
scripts/v3_replay.py      # thin argparse only
data/replay/
  datasets/<name>/
  runs/<run_id>/
```

live `data/auto_trade_runtime/**` 와 path 분리 강제 (composition assert).

---

## 3. 시간 · 이벤트 · PIT 불변식

### 3.1 시계

```text
VirtualClock
  now() / now_with_monotonic() / refresh()
  advance_to(event_time)
  # live ExchangeClock surface 호환 (bootstrap 주석 계약)
```

- wall clock 금지 (report timestamp 제외).
- `refresh()`는 no-op 또는 가상 offset 0 — host drift 보정 없음.
- monotonic은 event 순번 기반 합성 (재현 가능).

### 3.2 이벤트 스트림 (우선순위 고정)

한 심볼·전 심볼 병합 시 **동일 timestamp 우선순위**를 manifest에 고정·digest에 포함:

```text
1. exchange time / funding settlement markers
2. bar CLOSE (closed bar만; forming bar 노출 금지)
3. trade/aggTrade buckets (있으면)
4. bookTicker / depth snapshots (해상도 허용 시)
5. OI / LSR / taker ratio prints (available_at 적용)
6. macro / calendar (발표·수신 지연 보존)
7. scheduled app ticks (scan/watch/manage) as_of ≤ now
```

**금지:**

- close 전 closed-bar 지표 사용
- `available_at > replay_as_of` feature
- gap을 인접 index로 압축해 정상 시간처럼 취급
- 같은 setup 유지 중 임의 간격 독립 기회 중복 생성 (idempotency = production 동일)

### 3.3 같은-봉 모호성 (cascade 교훈 흡수)

진입과 stop/target이 **같은 bar에서 경로 불명**이면:

```text
path_class = AMBIGUOUS
```

- 기본 메트릭에서 **제외하거나** 보수 경로(worst fill)만 집계 — 정책은 run config에 고정
- “WR 90% 가짜 양수” 경로를 기본값으로 절대 채택하지 않음
- report에 ambiguous 건수·영향 R을 별도 표기

### 3.4 Decision / claim 시간 분리

production과 동일 의미:

| 시각 | 의미 |
|---|---|
| `event_time` | 시장 사실 발생 |
| `available_at` | 시스템이 알 수 있게 된 시점 |
| `observed_at` / `received_at` | 관측·수신 |
| `decided_at` | 판단 고정 |
| `claim_at` | effect CAS 직전 |
| `filled_at` | 시뮬 체결 |

lookahead 증거는 `available_at <= decided_at` hard fail (learn `point_in_time` 정신 계승).

---

## 4. 데이터셋 · Fidelity

### 4.1 DatasetManifest

```text
DatasetManifest
  dataset_id / version
  symbols[] / time_start / time_end (UTC, inclusive policy explicit)
  sources:
    klines: { tf, path, digest, fidelity }
    trades?: ...
    depth?: ...
    oi?: ...
    funding?: ...
    lsr_taker?: ...
    macro?: ...
  missingness_report_digest
  build_tool_version / built_at
```

저장 예: `data/replay/datasets/<dataset_id>/manifest.json` + 파티션 parquet/jsonl.

### 4.2 Fidelity 등급 (필드 단위)

| 등급 | 뜻 | 성과 집계 |
|---|---|---|
| `HISTORICAL_EXACT` | 당시 실제 관측/거래소 공개 아카이브 | 기본 집계 포함 |
| `HISTORICAL_DERIVED` | 당시 데이터만으로 계산 (예: kline taker buy → ratio) | 포함, 라벨 명시 |
| `SYNTHETIC` | 모형 생성 (예: bar only → 가짜 L2) | **조건부 집계**, 기본 승격 제외 |
| `MISSING` | 없음 | 해당 weapon 필수면 런 거부 또는 weapon 스킵 |

**규칙:** weapon이 선언한 required evidence가 SYNTHETIC/MISSING이면:

- fail-closed skip, 또는
- `conditional_result=true` 로 분리 표시  

전체 roster 성과에 조용히 섞지 않음.

### 4.3 현실적 데이터 한계 (정직)

| 입력 | 공개 역사 | 설계 함의 |
|---|---|---|
| klines (+ taker buy volume) | 장기 가능 (Binance public) | 1차 기본 축 |
| funding / mark / index | 비교적 가능 | 비용·청산 버퍼 |
| OI history REST | **짧은 창** (실측 한계 문서화됨) | 장기 OI 의존 무기 = conditional |
| full L2 depth | 로컬 수집분만 | 없으면 book 합성 = SYNTHETIC, capacity 과신 금지 |
| forceOrder cascade | 공개 장기 아카이브 없음 | cascade_backtest처럼 twin 시그니처는 **연구 모드** |

`dataset validate`가 심볼×필드×구간 coverage 표를 출력한다.

### 4.4 데이터 소모 규율 (Claude 5년 규율)

| 구간 역할 | 규칙 |
|---|---|
| research / train | 자유 탐색 가능, trial 기록 의무 |
| validation | purged / embargo 적용 |
| holdout | **1회 개봉**, `TrialLedger.open_final_holdout` 기록(계보 행 + 열람이 한 트랜잭션) |
| already burned | manifest에 `burned_by_trial_ids[]` — 재사용 시 promotion 등급 박탈 |

데이터가 볼 때마다 소모된다는 사실을 **제품 기능**으로 넣는다.

---

## 5. 실행 루프 (driver)

### 5.1 두 가지 진행 방식 (둘 다 지원, 기본 명시)

| 모드 | 동작 | 쓰임 |
|---|---|---|
| `EVENT_DRIVEN` (기본) | 시장 이벤트마다 clock advance → 필요 use-case만 | 정밀·비용 효율 |
| `CADENCE` | production interval로 scan/watch/manage 스케줄 | live parity 스트레스 |

기본 권장: **EVENT_DRIVEN + closed-bar scan boundary + 가격 근접 시 watch 고해상도**.  
(Claude pre-armed watcher 철학과 정합: 싼 근접 검사 vs 비싼 판정.)

### 5.2 Use-case 호출 순서 (production 의미 보존)

```text
on market facts available:
  maybe RunScanCycle          # 01→02→03→04
  maybe RunScenarioWatch      # 05 trigger/invalidation → intent
  maybe RunEntryCycle         # 06→07 fill→protection
  always eligible:
    RunProtectiveExitCycle    # stop/target/gap
    RunManageCycle            # 08 → (ADD? 06→07) / reduce / protection
  on uncertainty:
    RunRuntimeReconcile       # terminal truth only; no new risk invent
```

- 신규 위험 = 항상 06
- 보호/감축 = kill로 막지 않음 (production 구조확정 2)
- journal/learning projection 실패가 보호를 지연시키지 않음 (fail-soft 보존)

### 5.3 격리 store

```text
data/replay/runs/<run_id>/
  runtime.sqlite3
  learning.sqlite3
  observations.sqlite3
  ...
  run_manifest.json
  metrics.json
  trades/index.jsonl
  events/ (optional full trace)
```

- process lock은 run 디렉터리 한정
- 종료 시 `SEALED` + digests
- 재실행 same run_id = 거부 또는 explicit `--force-new`

### 5.4 Roster vs single weapon

- `--weapon A` : 해당 manifest만 레지스트리 조립 (다른 무기 발화 0)
- `--roster active` : production discovery와 동일 집합
- **불변:** 동일 weapon이 single-run과 roster-run에서 **같은 event trace** (다른 무기 간섭이 portfolio/heat로 미치는 영향은 roster 모드에서만, 리포트에 interference 표기)

---

## 6. 체결 · 비용 · 보호

### 6.1 Fill adapter 계층

production `simulate_aggressive_fill` / maker path **재사용**.

Historical book 구성 정책 (fidelity에 묶음):

| 데이터 | ShadowBook 구성 | fidelity |
|---|---|---|
| depth snapshot 있음 | 실호가 levels | EXACT/DERIVED |
| bookTicker only | top-of-book 1 level | DERIVED |
| bar only | mid±half-spread 모형, size = 바 volume 일부 | SYNTHETIC |

SYNTHETIC book으로 낸 capacity/partial fill 주장은 승격 메트릭에서 제외 가능 플래그.

### 6.2 비용 분해 (필수 리포트 축)

모든 closed trade:

```text
gross_R
- fee_R
- spread_R
- slippage_R
- funding_R
- gap_penalty_R (optional stressed)
= net_R
```

- fee rate = `RuntimeConfig` 동일 키 (`execution.taker_fee_rate` 등)
- cascade 교훈: **gross/net 없이 “신호 없음 vs 비용이 먹음” 구분 불가** → UI/CLI 기본 표시

### 6.3 보호 · gap · 부분체결

- stop gap-through: bar low/high가 stop을 관통하면 fill@worse, `path_class` 기록
- partial: book qty 부족 시 production과 동일 unfilled
- protection re-arm 실패 시 run health DEGRADED + 해당 구간 메트릭 quarantine 가능

### 6.4 Capital profiles (같은 decision stream)

```text
BASE        검증 기준 R 예산 / 현재 paper 정책
AGGRESSIVE  성숙 가정 배율 (decision 동일, sizing only)
STRESS      슬리피지·연속손실·상관·gap 가중
```

- **의사결정(진입 여부)은 BASE에서 한 번** 고정 후, sizing/liquidation/heat만 프로필별 재계산  
  또는 프로필별 full re-sim을 명시적 옵션으로 (기본은 decision-fixed — 전략 edge vs 배율 효과 분리)
- 레버만 키워 표시 수익 증가 ≠ 전략 개선

---

## 7. 관측 산출물

### 7.1 Funnel

```text
frames
 → opinions (side/abstain)
 → scenarios enqueued
 → triggered / invalidated / expired
 → risk allowed / denied (reason codes)
 → fill / partial / miss
 → manage ADD/REDUCE/EXIT/HOLD counts
 → closed / open-at-end / censored
```

### 7.2 Economics

- net/gross PnL, R, expectancy + CI
- win rate, payoff, capture ratio (MFE→realized)
- max DD, losing streak, ES
- turnover, margin util, min liq buffer
- fee share of loss (실측 71% 같은 분해를 자동)

### 7.3 Attribution

strategy × symbol × side × regime × style  
scenario kind / anchor  
entry-stop width  
manage situation/action  
exit reason / deny reason / miss reason / opportunity cost

### 7.4 `inspect` 한 거래

시간순 블록:

```text
1. observation facts (as_of, fidelity tags)
2. detector hits / opinion
3. scenario geometry (entry, SL, TP, invalidation)
4. trigger / invalidation events
5. risk trace (approval or deny codes, size)
6. fill (book fidelity, fee, slip)
7. each manage tick: elected vs suppressed situations
8. protection revisions
9. exit + net-R bridge
```

사람 읽기 요약 + raw event id / digest 링크.

### 7.5 Coverage mode (기회 전수 연동)

```text
opportunity definition (e.g. ≥1.5R swing, pivot rules)
  → ground-truth opportunities
  → weapon detection window match?
  → failure class: design_absent | threshold | gate | observe_missing | detect_delay
  → prescription
```

이건 “전략 마이닝”이 아니라 **커버리지 감사**. 과적합 스크리닝 스크립트와 모드를 분리.

---

## 8. 과적합 · 승격 · Trial

### 8.1 파이프라인

```text
hypothesis registered (Campaign + frozen AcceptanceSpec digest)
  → research trials on research window (all logged)
  → purged train/validation (embargo gap ≥ label horizon)
  → select at most K candidates (pre-registered)
  → ONE holdout open (ledger access record)
  → promote-check vs AcceptanceSpec
  → paper-shadow compare (optional Stage)
  → human/contract promotion proposal
  → NEVER auto-write strategy code or risk caps
```

기존 타입 재사용:

- `AcceptanceSpec` (`learn/acceptance.py`) — net_r_lcb, PF, DSR, PBO, BH-q, n_eff, DD, ES…
- `Campaign` / `TrialRecord` / `HoldoutAccess`
- 확장: **durable** `trial_store` (현재 `InMemoryTrialLedger` 한계 해소)

### 8.2 ReplayRun vs Campaign

| identity | 역할 |
|---|---|
| `ReplayRun` / segment | 한 번의 재생 실행·artifact |
| `Campaign` / `TrialRecord` | 연구 가설·holdout 규율 |

Campaign이 VERIFIED run artifact를 **참조**하지, 두 identity를 합치지 않음 (Codex D00-08A-4와 정합).

### 8.3 품질 게이트 실험 모드

진입 품질 게이트 후보를 넣을 때:

```text
--gate-plugin path  또는  config overlay
```

- production 코드 분기 복제 금지: gate는 **typed port**로 주입하거나 risk/entry 정책 overlay
- 출력: pass rate, blocked trades’ **counterfactual** net-R (가능하면), opportunity cost
- 게이트 임계 스윕은 validation 창에서만; holdout은 최종 1회

---

## 9. 완료 기준 (Done = 검증 가능)

구조

- [ ] production weapon manifest + domain reducers 공유 (로직 복제 0)
- [ ] live runtime path와 store 완전 격리
- [ ] mainnet order/signing 코드 경로 0
- [ ] 하위 도메인이 `app.replay`에 역의존 0

시간·PIT

- [ ] forming bar / future available_at 사용 0 (적대 테스트)
- [ ] gap 압축 없음
- [ ] ambiguous same-bar 정책이 메트릭을 오염시키지 않음

재현

- [ ] 동일 digests → byte-stable metrics + trade id set
- [ ] single weapon trace ≡ roster 내 동일 weapon (interference 라벨 제외 시)

정직성

- [ ] SYNTHETIC/MISSING 필수 증거 결과가 기본 승격 집계에 섞이지 않음
- [ ] gross/net/fee 분해 필수
- [ ] fill·manage·cost 생략 run을 “full system backtest”로 표시 불가 (모드 플래그)

승격

- [ ] holdout 2회 개봉 시도 차단 + audit
- [ ] AcceptanceSpec fail 시 ACCEPT disposition 불가

운영

- [ ] `doctor`가 seam·digest·isolation 실패를 non-zero exit로 표시

---

## 10. 구현 슬라이스 (skeleton-first, 권장 순서)

> Stage 1 = 이론·배선 완결. 성능 숫자로 설계를 틀지 않음.  
> 각 슬라이스: 자료조사 → plan 흡수 → 구현 → 검수 → 보완.

| Slice | 내용 | 완료 증거 |
|---|---|---|
| **R0** | 문서 채택·PLAN 흡수·금지 목록 arch test | plan 체크 + import lint |
| **R1** | `VirtualClock` + `HistoricalTransport` (klines cache only) + isolated `build_replay_runtime` | unit: clock surface, transport fixture, path isolation |
| **R2** | DatasetManifest build/validate (6 symbols, multi-TF klines) | `dataset validate` exit 0 + digest stable |
| **R3** | Scan-only replay: 01→02→03→04 funnel counts (no orders) | funnel report; matches known fixture weapon |
| **R4** | Entry path: 05→06→07 shadow fill on DERIVED/SYNTHETIC book policy | 1 weapon closed-loop smoke |
| **R5** | Manage + protective exit full path | multi-trade inspect dump |
| **R6** | Metrics + gross/net + ambiguous policy + byte-stable seal | golden run hash |
| **R7** | `inspect` / `compare` / capital profiles | CLI acceptance |
| **R8** | Durable trial ledger + promote-check + holdout gate | trials persist across process |
| **R9** | Coverage mode (opportunity harness 연결) | coverage report schema |
| **R10** | Fidelity upgrades (funding, depth if collected) + STRESS profile | fidelity matrix in report |

**첫 수직 슬라이스 추천:** R1→R3→R4 on **one liquid weapon + BTCUSDT 30d** — 전체 roster 전에 seam 증명.

---

## 11. CLI 스케치 (규범)

```bash
# 데이터
python3 scripts/v3_replay.py dataset build \
  --dataset-id binance_um_6s_2025H1 \
  --symbols BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT,BNBUSDT \
  --start 2025-01-01 --end 2025-06-30 \
  --tfs 1m,3m,5m,15m,1h,4h,1d

python3 scripts/v3_replay.py dataset validate --dataset-id binance_um_6s_2025H1

# 전 경로 실행
python3 scripts/v3_replay.py run \
  --weapon 00_auto_trade/src/auto_trade/weapons/<id>/manifest.py \
  --dataset binance_um_6s_2025H1 \
  --start 2025-03-01 --end 2025-03-31 \
  --profiles BASE,STRESS \
  --out data/replay/runs/

# 복기
python3 scripts/v3_replay.py inspect --run-id <id> --trade <trade_id>

# 승격 검사 (holdout 창은 campaign에 사전 등록)
python3 scripts/v3_replay.py promote-check \
  --run-id <id> --campaign <campaign_id>
```

exit codes: `0` ok · `2` validation/fidelity fail · `3` PIT/invariant · `4` promote reject · `5` isolation/doctor.

---

## 12. 테스트 전략

| 종류 | 내용 |
|---|---|
| Unit | VirtualClock, fidelity classifier, ambiguous bar, digest |
| Contract | transport inject == live parse path; shadow fill lookahead refuse |
| Golden | tiny fixture dataset (days) → fixed metrics hash |
| Adversarial | inject future bar / available_at → hard fail |
| Isolation | replay cannot open live runtime.sqlite3 (path allowlist) |
| Parity | same synthetic stream: detector opinion sequence vs unit harness |
| Promotion | second holdout access raises |

pytest 위치: `tests/auto_trade/replay/` (신규).

---

## 13. 위험 · 오용 방지

| 위험 | 가드 |
|---|---|
| 축약 백테를 full-system으로 오인 | 모드 배지 `FULL_PATH` vs `RESEARCH_SCREEN`; 후자는 promote-check 입력 거부 |
| 과적합 쇼핑 | trial ledger + holdout 1회 + pre-registered K |
| 비용 무시 양수 | net 기본 정렬, require_base_cost_pass |
| 합성 호가 과신 | SYNTHETIC capacity 승격 제외 |
| live 봇 오염 | base_path hard separate + doctor |
| 학습 오염 | 검증 안 된 gate를 calibration 자동 주입 금지 |
| 시간 누설 | PIT tests + sealed digests |

---

## 14. 기존 설계와의 관계

| 문서 | 관계 |
|---|---|
| Codex `PROPOSAL-REPLAY-*` | 본 설계가 **제품·구현 슬라이스·실코드 이음새**로 구체화. 충돌 시 실코드 seam 우선 |
| Claude `DESIGN_GROUND_UP` | 리플레이 선행·데이터 소모·기회 커버리지·수수료 산술을 **필수 모드**로 흡수 |
| `09_learn` AcceptanceSpec/Trials | 타입 재사용, durable 저장만 확장 |
| `cascade_backtest.py` | RESEARCH_SCREEN 선례·교훈 유지. FULL_PATH로 승격하지 않음 |
| `00` Codex RuntimeDecision 등 | replay driver는 장기적으로 동일 capability 모델을 따를 수 있으나, **R1–R4는 clock/transport 격리로 충분** — 00 전면 개편을 백테 선행 조건으로 묶지 않음 |

---

## 15. 대표님 결정 필요 (OPEN)

| ID | 질문 | 권고 |
|---|---|---|
| O-R1 | CLI 엔트리: `scripts/v3_replay.py` vs `python -m auto_trade.app replay` | 둘 다 가능, **scripts 얇은 래퍼 + app 서브커맨드** |
| O-R2 | 기본 book fidelity: bar-only SYNTHETIC 허용 범위 | 연구 OK, **promote-check 기본 거부** |
| O-R3 | Capital profile 기본: decision-fixed vs full re-sim | **decision-fixed** (edge vs 배율 분리) |
| O-R4 | Ambiguous bar 기본 | **보수(worst) + 별도 집계**, 낙관 제외 |
| O-R5 | 첫 타겟 weapon | 유동성 큰 1개 + BTC 30d smoke (대표님 지정) |
| O-R6 | 데이터 보관 위치/용량 상한 | `data/replay/` + 기존 rollup 정책 정렬 |

---

## 16. 요약

Replay Lab은 **새 전략 엔진이 아니라 production V3의 시간 여행 composition**이다.

- **입력 원자** = `WeaponManifest`
- **이음새** = 이미 있는 `transport` + `clock` injection
- **정직성** = fidelity · ambiguous · gross/net · holdout burn
- **목적** = 품질 게이트·무기·관리를 **추측이 아니라 재생 증거**로 결정
- **승격** = `AcceptanceSpec`이 판결, 학습기는 제안만

채택하시면 다음 작업은 O-R* 결정 후 **R0–R1 구현 슬라이스**부터입니다.
