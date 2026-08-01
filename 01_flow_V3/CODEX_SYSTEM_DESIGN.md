---
type: comparative_system_design
status: discussion_draft
updated: 2026-07-30
author: Codex + owner deliberation
scope: 00_app through 10_infra
authority: non-SSOT comparative proposal until owner adoption
authoritative_plans:
  - ../PHASE.md
  - PLAN.md
---

# V3 자동매매 시스템 설계 — Codex 토론본

> 이 문서는 Claude 설계와 독립적으로 완성도를 비교하기 위한 **단일 Codex 설계파일**이다.
> 토론 중인 제안은 현행 `PHASE.md`, `01_flow_V3/PLAN.md`, 각 계층 `plan.md`의 권위를 바꾸지 않는다.
> 대표님이 최종 채택한 계약만 권위 문서와 구현계획에 별도로 흡수한다.

## 0. 문서 사용법

각 계층은 반드시 아래 순서로 구체화한다.

1. **현행** — 문서가 아니라 실제 코드·런타임·저장 증거를 기준으로 기술한다.
2. **현행 문제점** — 증상과 근본 원인을 분리한다.
3. **개선 방향** — 책임 소유자, 타입, 상태, producer→consumer 경로를 정의한다.
4. **완료 시 작동 방식** — 정상·실패·재시작 경로를 시간 순서대로 설명한다.
5. **검증 기준** — 테스트와 운영 증거로 완료 여부를 판정한다.
6. **대표님 결정** — 제안/채택/수정채택/기각/보류 상태를 명시한다.

### 판정 표기

- `FACT` — 현재 코드·테스트·런타임으로 확인된 사실
- `PROBLEM` — 확인된 현행 결함 또는 구조적 모순
- `OWNER_INTENT` — 대표님이 밝힌 최종 목표와 운용 의도
- `PROPOSAL` — Codex 제안이며 아직 최종 권위가 아님
- `DECIDED` — 대표님과 합의된 최종 설계
- `OPEN` — 추가 토론 또는 검증이 필요한 항목

### 설계 품질 기준

모든 제안은 다음 질문을 통과해야 한다.

- 한 사실·정책·상태에 소유자가 하나뿐인가?
- producer→schema→consumer→effect→journal 경로가 닫혀 있는가?
- 과거시점 재현과 현재시점 실행이 같은 의미를 갖는가?
- 신규 위험 증가는 반드시 05→06→07 단일 경로를 통과하는가?
- 오류를 숨기지 않고 위험 증가를 막으면서 보호·복구는 유지하는가?
- 재시작 후에도 동일 입력과 durable state에서 결정론적으로 복원되는가?
- 수익 개선 아이디어가 거래비용·유동성·부분체결·기회손실을 포함하는가?
- 성능 수치가 train/validation/untouched test를 분리했는가?
- 구현되지 않은 계약을 완료형 현재 사실처럼 서술하지 않는가?

---

# 1. 시스템 북극성과 영구 경계

## 1.1 북극성

이 시스템의 목적은 다음과 같다.

> 공개 시장데이터에서 시장 구조와 불균형을 가장 정교하게 해석하고, 비용 이후 기대값이 있는 기회만
> 일관된 단일 경로로 paper-shadow 실행하며, 모든 결정과 결과를 재현 가능한 증거로 축적하는 자동매매 시스템.

Stage 1의 목표는 성능 임계 튜닝이 아니라 이론적으로 완결된 구조와 단일 실행경로다. Stage 2에서만
실데이터로 수치 임계와 자본 효율을 조정한다.

## 1.2 영구 안전 경계

- mainnet 공개 market-data 읽기만 허용한다.
- mainnet 주문·서명 capability는 타입·adapter·설정에 존재하지 않는다.
- 체결은 내부 paper-shadow effect만 사용한다.
- 신규 위험 증가는 05 Entry → 06 Risk → 07 Execute를 우회할 수 없다.
- 전략은 주문자가 아니라 구조화된 의견 생산자다.
- UI·Telegram·WS fast path는 직접 주문하거나 trading state를 수정하지 않는다.
- kill, symbol scope, endpoint allowlist, effect ownership/fencing은 해제 가능한 기능 토글이 아니다.

## 1.3 전체 단일 경로

```text
00 App/Use Case
  └─ 01 Observe
      └─ 02 Levels
          └─ 03 Strategy Opinion
              └─ 04 Scenario/Thesis
                  └─ 05 Entry Decision
                      └─ 06 Risk Approval
                          └─ 07 Paper Execution
                              └─ 08 Position Manage
                                  └─ 09 Learn/Calibration

10 Infra는 전 계층에 typed settings, durable stores, clocks, ownership, health를 제공한다.
```

계층 번호는 데이터가 한 번만 흐른다는 뜻이 아니다. 08은 새 01 snapshot과 04 scenario evidence를 읽을 수
있지만, 위험 증가 효과는 반드시 다시 06→07을 통과한다.

## 1.4 전략 성숙과 자본 공격성에 대한 대표님 목표

### OWNER_INTENT-01 — 성숙한 전략에 더 높은 자본 효율을 배정

초기에는 paper-shadow에서 전략·진입·포지션관리·복기·자가개선 체계를 완성한다. 전략별 비용 이후 결과와
실패 분포가 충분히 검증되면, 일률적으로 보수적인 크기를 유지하지 않고 검증된 전략에 더 많은 시드와
필요한 범위의 레버리지를 배정한다.

공격성은 전략 이름이나 주관적 자신감이 아니라 다음 성숙 증거에 연결한다.

```text
전략 의견 품질
  + 진입 품질
  + 포지션관리 품질
  + 비용 이후 결과
  + 매매 복기 완전성
  + calibration 안정성
  + 국면별 재현성
  + 유동성·체결 capacity
  + 포트폴리오 상관 위험
  → 전략별 자본배정·R 예산·레버리지 정책
```

### OWNER_INTENT-02 — self-development는 무제한 자기변경이 아니다

봇은 매매 결과를 스스로 복기하고 개선안을 생성할 수 있다. 그러나 학습 결과가 즉시 전략 코드, 위험한도,
시드 또는 레버리지를 변경하지는 않는다.

```text
Evidence capture
  → Attribution
  → Improvement proposal
  → 재현 replay
  → validation/untouched test
  → 승격 판정
  → 전략·위험 정책 반영
```

학습기는 **제안자**이고 검증기와 승인 계약이 **승격자**다. lookahead, 표본부족, 국면 편향, 비용 누락이
있는 개선안은 채택하지 않는다.

### OWNER_INTENT-03 — shadow에서도 공격적 운용 결과를 볼 수 있어야 함

paper-shadow 단계에서는 자본 손실 없이 전략별 공격성의 효과를 관찰할 수 있어야 한다. 단순히 수익 숫자를
크게 보이게 만들지 않고, 동일한 decision stream에 대해 복수의 자본 프로필을 counterfactual로 병기한다.

```text
BASE       검증 기준 위험예산
AGGRESSIVE 성숙 증거가 충분할 때의 후보 위험예산
STRESS     슬리피지·연속손실·상관폭증·gap을 가중한 생존성 검증
```

각 프로필은 수익금뿐 아니라 net-R, drawdown, liquidation buffer, margin utilization, losing streak,
expected shortfall, turnover, funding, 체결 capacity를 함께 보여준다. 레버리지를 높여 표시상 수익만 커진 것을
전략 개선으로 판정하지 않는다.

### OWNER_INTENT-04 — 실거래 전환 시 전략별 차등 배분

향후 별도의 실거래 capability를 검토하게 되더라도 모든 전략에 같은 시드와 배율을 주지 않는다. 전략별로
검증된 edge 하한, 손실분포, 상관군, 체결 capacity와 성숙등급을 기준으로 시드·거래당 R·최대 명목·레버리지를
각각 결정한다. 해당 실거래 배선 결정은 현재 paper-shadow 설계와 분리된 별도 승인 대상이다.

## 1.5 전용 V3 Replay Lab에 대한 대표님 목표

### OWNER_INTENT-05 — 전략부터 최종 손익까지 보이는 전용 백테스터

전략 함수에 캔들만 넣는 일반 백테스터가 아니라, V3의 실제 전 과정을 과거 시점에서 재생하는 터미널
프로그램을 제공한다.

```text
Historical public facts
  → 전략 detector 발화
  → StrategyOpinion
  → ScenarioCandidate 생성
  → trigger/invalidation
  → EntryIntent
  → RiskDecision
  → shadow fill/protection
  → position Manage
  → ADD/REDUCE/EXIT
  → 비용 이후 최종 손익과 복기
```

대표님은 특정 전략이 언제·왜 발화했고, 어떤 시나리오가 만들어졌으며, 위험 계층에서 왜 허용 또는
거부됐고, 포지션관리가 무엇을 했으며, 최종 손익이 어떻게 구성됐는지 한 번에 볼 수 있어야 한다.

### OWNER_INTENT-06 — 코인 자동매매에 집중

본 시스템의 자동매매·replay·자가발전 역량은 코인 선물에 집중한다. 주식은 별도 제품 경계에서 시장 분석,
관심 종목 분석, 보유 포지션 관리 질의에 대한 의사결정 보조를 우선하며, 주식 요구를 이유로 코인 runtime,
전략 roster, 위험·체결 계약을 일반화하거나 복잡하게 만들지 않는다.

### FACT-REPLAY-01 — 현재 자산은 있으나 통합 프로그램은 없음

현재 typed `WeaponManifest`, 전략별 replay test, lifecycle reducer, shadow fill, manage journal,
attribution/calibration과 cascade·maker 연구 스크립트는 존재한다. 하지만 하나의 weapon을 production과 같은
경로로 `01→02→03→04→05→06→07→08→09` 재생하는 durable 범용 CLI는 현재 inspected scope에서 찾지 못했다.
기존 연구 스크립트는 특정 전략이나 체결 질문을 위해 로직을 자체 구현하므로 전 시스템 결과와 동일하지 않다.

### PROPOSAL-REPLAY-01 — 입력 단위는 파일 두 개가 아니라 WeaponManifest

기본 입력은 `strategy.py`와 `scenario.py`를 임의로 결합하지 않는다. 현재 V3의 `WeaponManifest`가
`StrategySpec + Detectors + ScenarioBlueprint + Trigger/Invalidation evaluators`를 검증된 원자 단위로
묶기 때문이다.

```bash
python3 scripts/v3_backtest.py run \
  --weapon 00_auto_trade/src/auto_trade/weapons/<weapon>/manifest.py \
  --dataset data/replay/<dataset-manifest>.json \
  --start 2025-01-01 --end 2025-06-30 \
  --symbols BTCUSDT,ETHUSDT

python3 scripts/v3_backtest.py run --roster active --dataset <manifest>
python3 scripts/v3_backtest.py compare --weapons A,B,C --dataset <manifest>
python3 scripts/v3_backtest.py inspect --run-id <run-id> --trade <trade-id>
```

CLI `.py`는 얇은 실행점이다. 전략·시나리오·관리·체결 로직을 스크립트 안에 복제하지 않는다.

### PROPOSAL-REPLAY-02 — production-parity virtual runtime

전용 백테스터는 축약 알고리즘 대신 production application use case를 다음 adapter로 실행한다.

- wall clock → deterministic virtual clock
- live public source → point-in-time historical source
- runtime store → run별 격리된 replay store
- shadow effect → historical execution simulator
- live notifier/UI → trace/report sink

전략, scenario blueprint, entry watcher, risk engine, position manage reducer는 production과 같은 구현을 쓴다.
live와 replay에서 달라지는 것은 시간·입력 source·effect adapter뿐이다.

### PROPOSAL-REPLAY-03 — historical fidelity manifest

각 입력을 실행 전에 다음 중 하나로 분류하고 artifact에 고정한다.

```text
HISTORICAL_EXACT   당시 실제 관측값
HISTORICAL_DERIVED 당시 데이터만으로 계산한 값
SYNTHETIC          명시적 모형으로 생성한 값
MISSING            사용할 수 없는 값
```

candles, trades, order book, OI, funding, ratios, mark/index, liquidation, macro, GEX를 각각 분류한다. 필수
evidence가 `SYNTHETIC` 또는 `MISSING`인 weapon은 전체 전략 성과에 섞지 않고 조건부 결과로 표시한다.

### PROPOSAL-REPLAY-04 — event-time와 PIT 불변식

- 당시 `available_at` 이전에 알려진 사실만 노출한다.
- closed bar는 close event 이후에만 사용한다.
- funding·macro·ratio의 발표/수신 지연을 보존한다.
- 같은 timestamp 이벤트 우선순위를 고정해 기록한다.
- 진입과 stop/target이 같은 bar에서 경로가 불명확하면 `AMBIGUOUS`로 분리한다.
- gap을 인접 배열 index로 압축해 정상 시간처럼 취급하지 않는다.
- 같은 setup이 유지되는 동안 임의 시간 간격으로 독립 기회를 중복 생성하지 않는다.

### PROPOSAL-REPLAY-05 — 체결·비용 현실성

최소 maker/taker 수수료, spread, slippage, partial/no fill, queue와 adverse selection, 보호·긴급청산 taker 비용,
funding, tick/step/min-notional, latency, gap-through-stop, depth capacity와 market impact를 포함한다. 데이터
해상도가 지원하지 않는 정밀도는 낙관 추정으로 숨기지 않고 fidelity 제한으로 표시한다.

### PROPOSAL-REPLAY-06 — 터미널 결과

#### Funnel

```text
frames → opinions → scenarios → triggered → risk allowed/denied
→ filled/missed/partial → ADD/REDUCE/EXIT → closed/open/censored
```

#### Economics

- gross/net PnL과 R
- fee, spread, slippage, funding 분해
- win rate, payoff, expectancy와 신뢰구간
- drawdown, losing streak, expected shortfall
- turnover, margin utilization, 최소 liquidation buffer

#### Attribution

- strategy, symbol, side, regime, style
- scenario kind와 anchor
- entry/stop width
- manage situation/action
- exit·deny·miss·opportunity-cost reason

#### Capital profiles

- BASE
- AGGRESSIVE
- STRESS

세 프로필은 같은 decision stream을 사용해 전략 edge와 단순 배율 효과를 분리한다.

### PROPOSAL-REPLAY-07 — 단일 거래 복기

`inspect`는 `관측 근거 → detector → opinion → scenario → trigger → risk trace → fill → 각 manage tick의
elected/suppressed situation → protection 변화 → 종료와 net-R`를 시간순으로 보여준다. 사람이 읽는 설명과
원본 event/digest 링크를 함께 제공한다.

### PROPOSAL-REPLAY-08 — 과적합 방지와 승격

```text
research period
→ purged train/validation
→ frozen AcceptanceSpec
→ untouched holdout 1회 개봉
→ paper-shadow 비교
→ promotion proposal
```

모든 실행을 trial ledger에 남기며 DSR/PBO/FDR, block bootstrap 또는 HAC를 데이터 구조에 맞게 적용한다.
백테스트 고성과만으로 전략·시드·레버리지가 자동 승격되지 않는다.

### PROPOSAL-REPLAY-09 — 소유권

```text
scripts/v3_backtest.py               얇은 CLI
auto_trade.app replay composition    production use-case와 virtual adapter 조립
auto_trade.infra historical source   PIT dataset·결측·digest·cache
auto_trade.execute                   fill/protection/cost simulator
auto_trade.learn                     folds·trial·metrics·attribution·AcceptanceSpec·report
```

새 11번 도메인이나 평행 매매경로를 만들지 않는다. replay는 00의 대체 runtime composition이고 성과 검증
권위는 09가 소유한다.

### PROPOSAL-REPLAY-10 — 완료 기준

- 동일 data/config/code digest의 결과가 byte-stable하다.
- production과 replay가 동일 weapon manifest와 domain reducer를 사용한다.
- 미래 데이터, forming bar, gap 압축 사용이 0건이다.
- run artifact에 code/config/data/fidelity/trial digest가 남는다.
- 전략 발화부터 최종 net-R까지 모든 거래가 역추적된다.
- fill·관리·비용을 생략한 결과를 “전 시스템 백테스트”라고 표시하지 않는다.
- 전체 roster와 단일 weapon 실행이 같은 전략에서 같은 event trace를 만든다.
- BASE/AGGRESSIVE/STRESS가 같은 decision stream을 공유한다.

---

# 2. 계층별 설계 진행표

| 계층 | 설계 대상 | 상태 |
|---|---|---|
| 00 App | 런타임·유스케이스·복구·동시성·조립 | 토론 시작 |
| 01 Observe | PIT 시장사실·freshness·coherence·데이터 품질 | 대기 |
| 02 Levels | 구조 좌표·존 identity·provenance·신뢰도 분리 | 대기 |
| 03 Strategy | 의견 생산·무기 roster·RS 후보와의 관계 | 대기 |
| 04 Scenario | thesis·좌표·allocation·add acceptance·수명주기 | 대기 |
| 05 Entry | trigger·invalidation·intent·post-exit re-arm | 대기 |
| 06 Risk | R 예산·portfolio slot·claim-time 재검증 | 대기 |
| 07 Execute | paper effect·fill·protection·reconcile | 대기 |
| 08 Manage | 상황 격자·ADD/REDUCE/EXIT·no-retreat | 대기 |
| 09 Learn | 불변 evidence·counterfactual·졸업·holdout | 대기 |
| 10 Infra | 설정·store·clock·ownership·health·watchdog | 대기 |

---

# 3. 00_app — Runtime Kernel + Application Use Cases

## 3.1 현행

### FACT-00-01 — 문서상 책임

`00_app/Goal.md`는 00을 프로세스 수명주기와 루프 스케줄을 소유하는 얇은 오케스트레이터로 정의한다.
시장 해석, 시나리오, 사이징, 발주 정책은 하위 도메인 계층 소유다.

### FACT-00-02 — 실제 구현 규모

현재 `00_auto_trade/src/auto_trade/app/`는 약 15,000줄이며 다음 두 종류가 함께 들어 있다.

1. 비교적 얇은 runtime kernel
   - `runtime.py`
   - `loops.py`
   - `supervisor.py`
   - `boot.py`
   - `worker_group.py`
2. 큰 횡단 application pipeline
   - `bootstrap.py`
   - `scan.py`
   - `entry_execution.py`
   - `manage_execution.py`
   - `exit_execution.py`

특히 `manage_execution.py`는 약 5,800줄이며 Observe, Levels, Entry, Risk, Execute, Manage, Learn, Infra의
입력 조립과 효과 적용을 한 파일에서 연결한다.

### FACT-00-03 — 현재 런타임 상태

2026-07-29 감사 시점의 장기 실행 PID는 현재 소스보다 오래된 코드를 실행하고 있었고, 해당 PID 로그에서
decision journal divergence, observation snapshot write failure, SQLite lock, macro feed DEAD가 확인됐다.
따라서 프로세스가 살아 있다는 사실과 런타임이 현재 코드로 정상이라는 판정은 분리해야 한다.

### FACT-00-04 — 필요한 구성요소는 일부 존재하지만 하나의 권위로 닫히지 않았다

현재 구현에는 다음 재사용 가능한 기반이 이미 있다.

- `app/runtime.py`의 `RuntimePhase` 전이
- `infra/recovery.py`의 `RecoveryDecision(state, actions, health_revision)`
- `app/ticks.py`의 entry/exit/manage/kill 공용 reducer guard와 단일 executor
- `execute/approval.py`와 `infra/effect_store.py`의 portfolio/bracket/health/kill revision claim-time 검증

문제는 부재가 아니라 **분리된 권위**다. boot 시점의 `RuntimePhase`, tick 시점의 `RecoveryDecision`, effect
claim 시점의 authority 검증이 서로 다른 객체와 경로에 머물러 있다. 개선은 새 평행 체계를 만드는 일이 아니라
이 기반을 하나의 결정·증거 사슬로 승격하는 일이어야 한다.

### FACT-00-05 — system-wide runtime evidence identity는 아직 없다

scan disposition에는 config/code/arsenal digest와 process-local `capture_session_id`가 있지만 effect, fill,
position, manage decision, kill, calibration 전체를 묶는 `EvidenceRun/Segment` identity는 없다. `09_learn`의
`Campaign/TrialRecord`는 frozen hypothesis·holdout용 연구 계약이며 현재 ledger도 in-memory다. runtime 증거
수집 identity로 대체 사용할 수 없다.

또한 제품 SSOT의 P2-D1 evidence 준비 게이트가 아직 열려 있으므로 현재 누적분은 diagnostic/provisional이다.
첫 promotion candidate segment를 `ACTIVE`로 선언하려면 P2-D1 activation proof가 먼저 필요하다.

## 3.2 현행 문제점

### PROBLEM-00-01 — “비즈니스 로직 0” 문구가 횡단 책임을 숨긴다

05→06→07, 08→06→07처럼 여러 계층을 하나의 원자적 유스케이스로 연결하는 책임은 반드시 존재한다.
이를 00에서 완전히 제거하면 어느 한 도메인 계층이 다른 계층을 조립하거나 숨은 평행 오케스트레이터가
생긴다.

근본 문제는 00에 로직이 있다는 것이 아니라 **도메인 판단과 application coordination의 경계가 명확하지
않다는 것**이다.

### PROBLEM-00-02 — 거대 실행 파일이 계약 경계를 지운다

`manage_execution.py`와 `entry_execution.py`는 다음을 한 파일에서 처리한다.

- 현재 사실 수집
- 도메인 판단 호출
- 위험 재승인
- effect 준비·적용
- 보호주문 갱신
- durable journal
- 복구·오류 분류

그 결과 작은 변경도 넓은 회귀 범위를 만들고, 어떤 계산을 어느 계층이 소유하는지 추적하기 어렵다.

### PROBLEM-00-03 — runtime health와 trading authority가 완전히 합성되지 않았다

관측 stale, recovery state, kill authority, worker crash, queue pressure가 각각 따로 존재하면 서로 다른 경로가
동시에 RUNNING/DEGRADED/FAILED를 주장할 수 있다. 최종 신규위험 허용 여부를 결정하는 단일 reducer가 필요하다.

### PROBLEM-00-04 — 움직이는 런타임 증거에 code identity가 없다

PID가 어떤 git SHA, dirty digest, config digest, schema version으로 시작했는지 health artifact에서 즉시
증명하지 못하면 DB 성과와 현재 소스를 잘못 연결하게 된다.

### PROBLEM-00-05 — shutdown과 SQLite writer 경합이 운영 계약으로 닫히지 않았다

장기 실행에서 journal divergence와 SQLite lock이 반복됐다. 단순 retry 횟수 증가는 근본 해결이 아니다.
각 store의 writer ownership, transaction 범위, commit 순서, projection 재생 규칙이 boot/shutdown 계약과
함께 정의돼야 한다.

## 3.3 Codex 개선 방향

### DECIDED-00-01·02 — 00의 정의와 금지 경계

> 00_app은 **Runtime Kernel + Application Use Cases**다. 도메인 판단을 소유하지 않지만,
> 횡단 유스케이스의 순서·시점·권한 pin·멱등성 전달·실패 방향·복구 연결을 소유한다.

“비즈니스 로직 0” 대신 다음 경계를 사용한다.

- 00이 소유: coordination, unit-of-work 경계, idempotency propagation, authority pinning, failure direction
- 00이 소유하지 않음: market interpretation, strategy decision, geometry, sizing formula, manage policy

00은 원자적 작업 단위를 선택하지만 SQL transaction 자체를 직접 열지 않는다. 실제 atomicity는 해당 store/effect
port 구현이 소유한다. 다음 행위는 00에서 금지한다.

- 조건식을 추가해 LONG/SHORT를 재판정
- stop/target/quantity를 직접 계산하거나 하위 결과를 임의 보정
- strategy score와 disqualifier를 재해석
- ADD/REDUCE/EXIT 우선순위를 자체 결정
- 하위 계층의 private state나 raw SQL을 직접 조작

### DECIDED-00-02A — 논리 내부 구조

```text
auto_trade.app
  ├─ Runtime Kernel
  │   ├─ startup coordinator
  │   ├─ phase reducer
  │   ├─ cadence/supervisor
  │   ├─ health publisher
  │   └─ shutdown coordinator
  │
  ├─ Application Use Cases
  │   ├─ RunScanCycle
  │   ├─ RunScenarioWatchCycle
  │   ├─ RunEntryCycle
  │   ├─ RunProtectiveExitCycle
  │   ├─ RunManageCycle
  │   ├─ RunRecoveryAuthorityCycle
  │   ├─ RunBootReconcile
  │   ├─ RunRuntimeReconcile
  │   ├─ RunLearningProjectionCycle
  │   └─ RunAdminExportCycle
  │
  └─ Composition Root
      ├─ construct typed adapters
      ├─ assemble weapon manifests
      ├─ bind stores and clocks
      └─ reject incomplete/unsafe assembly
```

Use case는 typed port를 통한 호출 순서와 결과 합성만 소유한다. 판단 규칙과 계산식은 각 도메인 서비스가
반환하며, 하위 도메인 패키지는 `auto_trade.app`을 import하지 않는다.

### DECIDED-00-03 — capability와 directive를 분리한 단일 runtime authority

입력:

- boot/recovery state
- kill authority health
- data health
- worker health
- queue pressure
- store health
- effect/reconcile uncertainty

기존 `RecoveryAction`은 허용(`ALLOW_NEW`), 금지(`HALT_NEW`), 필수 작업(`RECONCILE`·`REARM_PROTECTION`)을
하나의 enum에 섞고 있으므로 최종 권위 vocabulary로 승격하지 않는다. 기존 reducer의 검증된 판단 의미는
보존하되, 출력 계약을 capability 판정과 멱등 directive로 분리한다.

```text
RuntimeDecision
  revision                         # coherent decision 전체의 단일 semantic revision
  phase                            # 운영자용 요약 projection
  recovery_state                   # 복구 상태
  capabilities
    RuntimeCapability -> CapabilityDecision
      allowed / reasons / supporting_facts
      last_changed_at_decision_revision
  required_directives
    directive_id / kind / subject / expected_revision
    priority / idempotency_key / issued_by_decision_revision / reason
  constraints
  source_revisions                 # coherent 입력 fact들의 aggregate revision vector
  computed_at
  decision_digest
```

`allowed_capabilities`는 두 번째 SSOT로 저장하지 않고 `CapabilityDecision.allowed`에서 파생한다. capability마다
독립적으로 증가하는 authority revision은 두지 않는다. 독립 revision을 조합하면 서로 다른 시점의 판정이 한
결정에 섞일 수 있으므로, 모든 capability는 하나의 `RuntimeDecision.revision`과 동일한 source-revision vector에
귀속한다. capability별로는 결과가 마지막으로 바뀐 전체 decision revision만 기록한다.

```text
RuntimeCapability
  OBSERVE | SCAN | WATCH
  NEW_RISK | ADD_RISK
  REDUCE | PROTECT | RECONCILE
  LEARNING_CAPTURE | ADMIN_READ

RuntimeDirectiveKind
  CANCEL_RISK_INCREASING_RESTING
  REARM_PROTECTION
  RESOLVE_EFFECT_UNKNOWN
  REACQUIRE_OWNER_FENCE
  PUBLISH_ALERT
  REQUEST_SHUTDOWN
```

directive는 단순 enum 알림이 아니라 subject·expected revision·idempotency key를 가진 실행 가능한 command다.
같은 장애가 여러 tick에서 관측되어도 동일 directive가 중복 effect를 만들지 않아야 한다. capability와 이름이
겹치는 경우에도 의미를 분리한다. 예를 들어 `RECONCILE` capability는 reconcile 실행 권한이고,
`RESOLVE_EFFECT_UNKNOWN` directive는 특정 불확실성을 지금 처리하라는 명령이다.

`RuntimePhase`는 다음 상태 표시를 유지한다.

```text
CREATED → STARTING → RECONCILING → RUNNING/DEGRADED → STOPPING → STOPPED
                                           └───────────────→ FAILED
```

단, effect 허용 여부는 phase 문자열이 아니라 `RuntimeDecision.capabilities`가 결정한다. `DEGRADED`라는 이름만
보고 행동을 추정하지 않는다. worker/use case는 phase를 직접 변경하지 않고 health fact 또는 constraint만
제출한다.

```text
CapabilityDecision[NEW_RISK].allowed ⇒
  recovery READY
  ∧ kill authority healthy/current
  ∧ coherent market data
  ∧ store/effect truth known
  ∧ owner fence current
  ∧ portfolio·bracket·health authority current
  ∧ execution adapter healthy
```

신규 위험을 금지하는 장애가 보호·감축·reconcile까지 자동 차단해서는 안 된다. 그러나 보호·감축이라는 이유만으로
무조건 허용하지도 않는다. `PROTECT`는 position/protection truth, owner fence와 durable effect 기록 가능성이,
`REDUCE`는 current residual quantity, position ownership과 durable claim 가능성이 증명될 때만 허용한다.

권한은 deny-dominant 교집합으로 축소하며 두 번 집행한다. dispatch 시 금지된 use case를 시작하지 않고,
dispatch 뒤 상태가 바뀔 수 있으므로 claim transaction에서 같은 coherent revision과 effect-family별 필수
source revision을 다시 CAS 검증한다. heartbeat/proof revision은 측정마다 증가할 수 있지만
`RuntimeDecision.revision`은 capability·directive·constraint 또는 그 권위 근거가 의미 있게 바뀔 때만 증가한다.
동일 의미의 heartbeat 때문에 정상 approval을 stale로 만들지 않는다.

단일 reducer 착지 전 `app/ticks.py`에서 `account_known`, `store_healthy`, `owner_fenced`를 상수 `True`로 넣는
경로를 실제 probe로 교체한다. 거짓 health fact를 중앙 권위로 승격해서는 안 된다.
현재 boot config digest 성격인 `health_version`은 runtime health proof revision과 구분한다. 하나의 범용 global
authority epoch를 추가하지 않고, 단일 semantic decision revision과 각 aggregate owner의 revision vector를
함께 운반한다.

### DECIDED-00-04 — analysis pin과 claim-time 재검증을 분리

판단 당시의 과거 사실과 effect 직전의 현재 권위를 같은 context에 넣지 않는다. 현재 시간 제한만 소유하는
`TickContext`를 억지로 비대하게 만들지 않고 다음 네 계약으로 분리한다.

```text
CycleEnvelope
  cycle_id / cycle_kind / run_id / boot_id / boot_manifest_digest
  started_wall_at / started_monotonic / deadline_monotonic

EntryAnalysisSnapshot | ManageAnalysisSnapshot
  immutable point-in-time analysis evidence

EffectClaimRequirements
  approval이 발급된 전제와 effect-family별 expected revision

ClaimObservation
  effect-store transaction 안에서 직접 읽은 current truth
```

`CycleEnvelope`은 실행 계보와 timeout만 소유한다. 시장·portfolio·claim revision을 넣지 않는다. wall clock은
감사·join, monotonic clock은 deadline 계산에 사용한다.

각 분석 입력은 다음 PIT provenance를 가진다.

```text
AnalysisEvidence
  evidence_id / source_id / source_revision / payload_digest
  observed_at / received_at / available_at

AnalysisSnapshot
  frame_id / frame_digest / market_watermark / knowledge_cutoff
  evidence references / source revision vector

불변식: 모든 evidence.available_at <= snapshot.knowledge_cutoff
```

단일 snapshot-level `available_at`로 여러 입력의 지식 가능 시각을 뭉개지 않는다. `EntryAnalysisSnapshot`은
quote/depth identity, level book, scenario, strategy roster와 risk-policy identity를 담는다.
`ManageAnalysisSnapshot`은 `observed_position_revision`, `observed_protection_revision`, pending-effect revisions,
scenario/frame과 manage-policy identity를 담는다. `observed_*` revision은 분석 재현용이며 current execution
truth를 주장하지 않는다.

분석 결과가 승인되면 다음 기대조건을 immutable effect payload에 결합한다.

```text
EffectClaimRequirements
  approval_id / approval_digest / approval_expires_at
  required_capability
  runtime_decision_revision                 # 전체 판단 provenance
  capability_last_changed_revision          # 실제 capability freshness gate
  expected_kill_epoch
  expected_portfolio_revision
  reservation_id / expected_reservation_revision
  expected_bracket_revision
  expected_position_revision
  expected_protection_revision
  expected_slot_lease_revision
  owner_aggregate_key
```

전체 `RuntimeDecision.revision`이 다른 capability나 directive의 변화로 증가했다는 이유만으로 approval을
무조건 폐기하지 않는다. claim은 required capability가 현재도 allowed인지, 그 capability의
`last_changed_at_decision_revision`이 승인 이후 변하지 않았는지를 확인한다. ALLOW→DENY→ALLOW를 거친 경우에는
현재 다시 허용 상태여도 revision이 달라 기존 approval을 거부한다. portfolio·reservation·position처럼
effect 계산에 직접 쓰인 aggregate revision은 별도로 CAS 검증한다.

현재 `ApprovalContext`의 caller-supplied portfolio/reservation/bracket/health/kill 값은 current authority로
신뢰하지 않는다. 기대값은 `EffectClaimRequirements`에 있고, 실제 현재값은 effect store가 claim transaction
안에서 직접 읽어 다음 내부 observation을 만든다.

```text
ClaimObservation
  claim_at
  current RuntimeDecision/capability state
  current authority and kill epoch
  current reservation/portfolio/bracket revision
  current position/protection/slot revision
  current owner fencing token
  current effect/projection state
```

기존 `ApprovalContext`는 전환 기간에 expected-value DTO로 축소한 뒤 제거한다. `claim_at`도 caller가 권위값으로
주입하지 않고 store가 사용하는 clock port에서 취득한다. 테스트/replay는 같은 clock port에 결정론적 clock을
주입한다.

effect-family별 claim read-set은 다음과 같다.

| Effect | transaction 안에서 재검증할 current truth |
|---|---|
| ENTRY | NEW_RISK capability, kill epoch, portfolio, reservation, bracket, slot, owner fence, expiry |
| ADD | ADD_RISK와 ENTRY 전제, current position, planned-add identity, blended-risk 재승인 |
| REDUCE | REDUCE capability, owner fence, current position/residual, 동일 effect terminal 여부 |
| PROTECT | PROTECT capability, owner fence, position/protection revision, active-leg/coverage identity |
| RECONCILE | RECONCILE capability, uncertain effect identity, terminal truth, projection revision, owner fence |

NEW/ADD용 kill·reservation gate를 REDUCE/PROTECT에 적용하지 않는다. 반대로 risk-reducing이라는 이유로 current
position·ownership·durable-write truth 없이 실행하지도 않는다. 한 tick에 여러 intent를 처리할 때는 앞 intent가
만든 reservation/position을 뒤 intent가 보도록 intent마다 risk snapshot과 claim requirements를 새로 만든다.

claim 실패는 문자열 `False`나 무차별 예외가 아니라 stable persisted code를 가진 typed denial로 반환한다.

```text
ClaimDenial
  code / effect_id
  expected_revisions / observed_revisions
  rewind_to / retry_class

PORTFOLIO_CHANGED            -> RISK_APPROVAL
RESERVATION_CHANGED          -> RESERVATION
POSITION_OR_PROTECTION_CHANGED -> MANAGE_ANALYSIS
CAPABILITY_CHANGED           -> RISK_APPROVAL 또는 intent 폐기
OWNER_FENCE_LOST             -> OWNERSHIP_RECOVERY, 자동 retry 금지
EFFECT_ALREADY_TERMINAL      -> RESULT_PROJECTION, 새 effect 금지
STORE_UNAVAILABLE            -> RUNTIME_RECOVERY
```

analysis freshness와 approval expiry도 분리하며 `approval_expires_at <= analysis_valid_until`을 보장한다.
시장 evidence가 만료되면 분석부터, portfolio/reservation만 바뀌면 RiskGate/예약부터, position/protection이
바뀌면 manage snapshot부터 재생성한다.

분석 증거는 digest만 남기지 않는다. 판단에 직접 쓰인 canonical evidence는 immutable payload 또는 완전 재구성
가능한 reference를 보존한다. 대용량 원천 데이터는 dataset partition/object URI와 content digest·schema version을,
대시보드 summary는 별도 짧은 보존 store를 사용한다. summary store는 replay SSOT가 아니다. 각 reference는
evidence/run 등급에 맞는 retention class를 가진다.

현행 ENTRY/ADD claim→paper-fill 사이의 kill epoch 재검증은 보존한다. 향후 어떤 effect adapter가 생겨도
risk-increasing effect의 최종 irreversible boundary 직전에 같은 검증을 요구한다. claim 이후 실패는 CLAIMED
row를 삭제하지 않고 명시적 disposition과 reconcile 증거로 종결한다.

별도 effect `claim_lease` 권위는 만들지 않는다. 기존 aggregate owner lease·fencing token·`claimed_at`·effect
state·execution projection·reconcile proof가 단일 claim ownership 계약이다. owner lease 만료는 effect 재실행
허가가 아니며, terminal truth를 먼저 확정한 뒤에만 후속 전이를 허용한다.

### DECIDED-00-05 — aggregate별 단일 mutation authority

- 각 aggregate/store에는 mutation command boundary가 하나만 존재한다. 이는 store마다 물리 thread를 하나씩
  둔다는 뜻이 아니다.
- 다른 use case는 store owner의 atomic command API만 호출하고 raw SQL을 직접 실행하지 않는다.
- 권위 event/effect state와 projection은 같은 transaction에서 함께 commit하거나, 권위 원본을 먼저 commit한
  뒤 projection을 replay할 수 있어야 한다. projection-first는 금지한다.
- 현재 entry/exit/manage/kill 공용 reducer 직렬화는 유지하되 scan·learning·macro 등 다른 writer와의
  aggregate 충돌까지 store command boundary로 닫는다.
- SQLite busy retry는 짧고 bounded해야 하며, 초과 시 health degradation과 미완 effect 상태를 노출한다.
- 장기 transaction 안에서 network I/O를 하지 않는다.

모든 mutation 증거에는 최소 `command_id`, `aggregate_id`, `expected_revision`, `resulting_revision`,
`idempotency_key`, `writer_identity`, transaction duration, lock-wait duration을 남긴다. 하나의 전역 이벤트
로그나 전역 writer로 모든 store를 결합하지 않는다.

구현 전에 store별 persistence matrix를 작성한다. 각 행은 canonical source(event/append-only record/mutable
aggregate), projection, atomic boundary, idempotency key, replay 범위, cross-store 실패 복구를 명시한다.
예를 들어 effect event와 projection의 동일 transaction, DecisionJournal 원본과 EventLedger digest reference는
서로 다른 계약이므로 모든 store에 event-first 순서를 일괄 강제하지 않는다. 서로 다른 DB를 걸치는 강한
일관성이 필요하면 순서 암묵규칙이 아니라 durable outbox를 사용한다.

보호 변경은 별도 `protection_revision`을 가진 atomic command로 강화한다. 보호 leg는 position 수량 변화 없이도
교체될 수 있으므로 `position_revision`만으로 충분하지 않다.

```text
ProtectionMutationCommand
  command_id / position_id
  expected_position_revision
  expected_protection_revision
  expected_active_leg_digest
  expected_owner_fence
  mutation_kind / replacement_legs / supersede_scope
```

store transaction 안에서 position·active protection·owner fence를 CAS 확인하고, replacement를 먼저 durable
arm한 뒤 coverage/no-retreat를 검증하고 old legs를 supersede한다. 마지막으로 resulting protection revision과
command/result proof를 함께 기록한다. 현재 pure stop stale check와 in-process reducer 직렬화만으로 이 계약을
완료 처리하지 않는다.

### DECIDED-00-06 — boot identity·runtime proof·trading authority proof

외부 watchdog과 운영 감사는 별도로 versioned·atomic publish된 세 artifact를 함께 읽는다. identity 수집
실패가 매매 판단을 임의 변경하지 않도록 운영 증명과 거래 권위를 객체 수준에서 분리한다.

```text
BootManifest                           # boot마다 1회 immutable
  boot_id / process_start_id / pid / started_at / hostname / runtime_mode
  code_commit / dirty_tree_digest / python_version / platform
  dependency_environment_digest / app_schema_version / store_schema_versions
  config_digest / weapon_roster_digest / strategy_manifest_digest / endpoint_policy_digest
  boot_reconcile_result / initial_source_revisions
RuntimeProofManifest
  boot_manifest_digest
  runtime_phase / recovery_state / allowed_actions / reasons
  last_reconcile_revision / last_durable_effect_sequence
  last_completed_cycle_by_kind / queue_pressure / store_health
  manifest_revision / generated_at / valid_until
TradingAuthoritySnapshot
  boot_manifest_digest / runtime_decision_revision
  kill_epoch / portfolio_version / bracket_version / health_version
  reservation/slot/position/protection revisions when applicable
  recovery_state / allowed_actions / reasons / source_revisions
  config_digest
```

시크릿 값은 절대 포함하지 않는다. lock file이 있는 환경은 그 digest를 사용하고, 없으면 정규화한 runtime
distribution inventory로 `dependency_environment_digest`를 만든다. dirty digest는 매 heartbeat마다 shell을
실행하지 않고 boot 시 변경 파일 목록과 내용으로 계산해 고정한다. 단, secret/untracked data의 내용은 digest
입력에서 제외하거나 redacted canonical form으로 처리한다. publication은 atomic replace하며 watchdog은
supervisor와 다른 process/failure domain에서 TTL과 OS process start identity까지 검증한다.
`BootManifest`에는 current allowed actions를 고정하지 않는다. identity 미증명 run은 promotion-grade에서
fail-closed이며 신규 위험은 HALT_NEW/DEGRADED할 수 있지만, 기존 포지션의 보호·감축·reconcile은 identity 수집
실패 때문에 차단하지 않는다.

### DECIDED-00-07 — pipeline은 책임과 effect 경계로 먼저 분해

현재 `manage_execution.py`는 context 조립, manage 판단, reduce/exit, protection, reverse, boot reconcile,
ADD 재승인·fill을 함께 소유한다. 파일 수가 아니라 다음 유스케이스 경계를 표준으로 확정한다.

```text
RunEntryCycle
  → Load/Reap Ready Intents
  → ProcessEntryIntent
  → FreezeEntryAnalysis                     # intent별 PIT observation/portfolio/bracket/feasibility
  → RequestRiskApproval + Prepare/Claim EntryEffect
  → ClaimTime Authority CAS
  → FetchExecutionBook + FillTimeKillCheck
  → ApplyPaperEntryFill
  → EstablishProtection
  → RecordEntryOutcome

RunProtectiveExitCycle
  → ReadProtectionFillTruth
  → RevalidatePosition/Protection Binding
  → AssertEffectOwnerFence + CurrentResidual
  → ApplyRiskReducingClose
  → RecordExitOutcome

RunManageCycle
  → FreezeManageAnalysis                     # position별 PIT frame
  → EvaluateManageDecision                 # 08 pure decision
  → ExecuteExactlyOneManageIntent
      ├─ ApplyReduceOrExit
      ├─ ApplyAdd                          # 06 재승인 필수
      └─ ApplyProtectionMutation
  → VerifyProtectionInvariant
  → RecordManageOutcome

RunRecoveryAuthorityCycle
  → CollectMeasuredHealthFacts
  → ReduceRuntimeDecision
  → PublishTradingAuthoritySnapshot          # authority/portfolio/bracket/health/kill revisions

RunBootReconcile                       # worker 시작 전 durable truth 복구
  → RecoverPrepared/Pending Effects
  → RestorePosition/Protection Truth
  → ReuseProtectionEffectApplier
  → PublishBootReconcileProof + InitialRuntimeProofManifest

RunRuntimeReconcile                    # 실행 중 UNKNOWN/pending terminal truth 확정
  → DetectEffectUncertainty
  → ResolveTerminalTruth
  → AppendVersionedCorrectionFact
  → BuildAffectedProjectionCandidate
  → VerifyParity/Invariants
  → CAS PublishRepair
  → ReuseProtectionEffectApplier
  → ScheduleLearningCatchUpFromDurableSource
  → PublishReconcileProof
```

boot reconcile과 runtime reconcile은 서로 다른 유스케이스다. 전자는 worker 시작 전 durable truth를 복구하고,
후자는 실행 중 UNKNOWN/pending effect의 terminal truth를 확정한다. 둘 다 별도의 보호주문 구현을 만들지 않고
정상 manage 경로와 같은 effect applier를 재사용한다. 보호·감축 효과는 journal/learning projection 실패로
지연시키지 않는 현재 fail-soft 성질을 보존한다. `helper.py`·`services.py` 같은 새 God Module, 기존 거대
함수를 그대로 옮기는 분할, entry/manage 간 수식 복제를 금지한다.

여기서 `Freeze`는 **판단에 사용한 과거시점 분석 증거를 재현 가능하게 고정한다**는 뜻이다.
portfolio·authority·position·execution book까지 효과 종료 시점까지 얼리는 `FreezeSnapshot`은 금지한다. 현재
entry 경로가 의도적으로 intent마다 portfolio를 다시 읽고 sizing book과 fill book을 분리하는 성질을 보존한다.
움직이는 값은 claim expectation으로 운반하고 effect transaction에서 현재 revision과 비교한다.

Protective Exit의 ownership 검증은 preflight read가 아니라 기존 effect-outbox owner fence, protective order의
parent/position binding, current residual과 신규 protection revision을 effect transaction 안에서 CAS하는
불변식이다.
`authority_epoch`, `portfolio_epoch` 같은 중복 이름을 새로 만들지 않고 현재 `kill_epoch`, `portfolio_version`,
`bracket_version`, `health_version`과 신규 `runtime_decision_revision`을 `TradingAuthoritySnapshot`에 싣는다.

boot reconcile이 성공한 시점에 immutable `BootManifest`를 발행하고, `BootReconcileProof`와 이후
`RuntimeProofManifest`가 그 digest를 참조한다. Runtime reconcile은 모든 projection을 무조건 다시 재생하지
않는다. terminal truth를 full-payload correction fact로 먼저 append한 뒤 영향받은 projection candidate만 만들고,
parity/invariant 확인 후 CAS publish한다. learning은 post-commit catch-up으로 따라오게 한다.

현재 `execution_events`는 event id/client order id/digest/kind만 저장하므로 event payload만으로 projection을
재생할 수 없다. 자동 projection repair의 선행조건은 versioned full event/correction payload, genesis/order
facts, reducer schema version의 durable 저장이다. candidate를 별도 임시 projection에서 비교하기 전에는 자동
overwrite하지 않고 runtime을 DEGRADED/quarantine한다. projection replay, PIT decision replay,
counterfactual replay, terminal-truth reconcile은 서로 다른 API와 증거를 가진다.

#### D00-07D 공통 metadata envelope와 effect-family contract

모든 유스케이스를 하나의 상속형 `Pipeline` base class나 generic executor에 끼워 맞추지 않는다. 공통화하는
것은 실행 순서가 아니라 mutation identity와 결과 증거다.

```text
CommandEnvelope
  command_id / use_case / cycle_id / aggregate_id
  idempotency_key / analysis_identity / expected_revisions
  writer_identity / deadline

UseCaseResult
  disposition / reason_codes / retry_classification
  observed_revisions / resulting_revisions / durable_evidence_ids
  elapsed / transaction_duration / lock_wait
```

실제 권한 계약은 `RiskIncreasingEffectContract`, `ProtectionMutationContract`, `RiskReducingEffectContract`,
`ReconcileRepairContract`, `ProjectionReplayContract`, `RecordOnlyProjectionContract`로 분리한다. 예를 들어
reconcile에는 새 trading decision/entry claim이 없고, 보호·감축에는 kill epoch 변화 때문에 막히는
신규위험 계약을 적용하지 않는다. scan, recovery, admin export에 가짜 Intent나 Effect를 만들어 형식만 맞추지
않는다.

production과 replay가 공유하는 것은 도메인 decision, typed intent, effect state machine과 application use case다.
외부 효과 구현 자체는 공유하지 않는다. paper runtime은 paper effect adapter, replay는 PIT historical execution
simulator를 같은 port에 연결하며 두 adapter의 fill semantics 차이는 fidelity manifest에 명시한다.
replay assembler는 `available_at <= replay_as_of`인 격리 store 사실만 묶으며 live-paper 전용 portfolio reducer나
현재 runtime store를 읽지 않는다.

하위 결정은 다음과 같다.

| ID | 결정 대상 | 상태 |
|---|---|---|
| D00-07A | Entry use-case와 effect 단계 | DECIDED |
| D00-07B | Manage context/decision/effect 단계 | DECIDED |
| D00-07C | Protective Exit와 Recovery Authority 독립 경계 | DECIDED |
| D00-07D | 공통 metadata envelope·effect-family contract·dependency direction | DECIDED |
| D00-07E | Boot/Runtime Reconcile 분리와 정상 effect applier 재사용 | DECIDED |
| D00-07F | 실제 패키지/파일 배치와 점진적 이동 순서 | DECIDED |

### DECIDED-00-07F — 목표 패키지와 점진적 이동 순서

물리 파일은 계산 종류가 아니라 **runtime kernel·공통 계약·application use case·composition root**의
dependency boundary로 나눈다. 목표 구조는 다음과 같다.

```text
00_app/
  kernel/          # lifecycle, RuntimeDecision reducer, worker supervision
  contracts/       # cycle/effect/use-case metadata와 application port
  use_cases/       # entry, manage, protective_exit, recovery, reconcile
  composition/     # bootstrap과 dependency wiring
```

`kernel`은 유스케이스의 내부 구현을 모르고 실행 권한·시점·복구 방향만 소유한다. `use_cases`는 하위 계층의
typed port에 의존하며 `composition`만 concrete adapter를 조립한다. `helper.py`·`services.py`·`common.py` 같은
새 God Module과 기존 거대 함수를 통째로 옮기는 분할은 금지한다.

점진적 이동 순서는 **공통 contract facade → Protection CAS/applier → Protective Exit → Boot/Runtime
Reconcile → Entry → Manage → Kernel → Composition 정리**로 확정한다. 각 단계는 기존 import 호환면을 잠시
유지할 수 있으나 새 구현과 구 구현이 동시에 권위를 갖는 이중 실행 경로는 허용하지 않는다. 다음 단계로
넘어가는 기준은 파일 길이가 아니라 typed input/output, 단일 effect applier, 식별 가능한 transaction boundary,
외부 adapter 없이 가능한 orchestration test, 역방향 import 부재다.

### DECIDED-00-08A — Phase 2 paper runtime의 증거 등급

현재 제품 SSOT는 이미 Phase 2다. 따라서 과거 Stage 1의 “bounded one-shot만 허용”을 현행 정책으로 복원하지
않는다. Phase 2에서는 **대표님이 명시적으로 시작한 경우에만** 장기 paper-shadow를 허용한다. 설계문서 갱신은
runtime 시작·재시작 승인으로 해석하지 않는다.

실행 중 runtime, build 최신성, 증거 수집 구간, 사후 무결성, 저장 수명주기를 하나의 enum으로 합치지 않는다.
기존 `RuntimePhase`와 별도로 다음 다섯 축을 기록한다.

```text
BuildCurrency
  CURRENT | OUTDATED | IDENTITY_UNKNOWN

EvidenceRunLifecycle
  DECLARED → ACTIVE ─┬→ SEALED
                     └→ ABORTED

CaptureGrade
  DIAGNOSTIC | PROMOTION_CANDIDATE

IntegrityStatus
  PENDING | VERIFIED | QUARANTINED | INVALID

RetentionState
  HOT | ARCHIVED
```

`PROMOTION_CANDIDATE + VERIFIED`인 sealed segment만 `PROMOTION_ELIGIBLE`로 파생하며 이것만
promotion-grade 증거로 취급한다. active runtime이 자기 데이터를 스스로 promotion-grade라고 확정하지 못한다.
effective eligibility projection은 `DIAGNOSTIC | CANDIDATE | PROMOTION_ELIGIBLE | QUARANTINED | EXCLUDED`를
사용한다. diagnostic은 runtime/recovery/journal 문제 탐지에는 사용할 수 있지만 성과 승격 근거로 사용하지
않는다. `SEALED`는 수집 종료이지 성공이 아니므로 수익 실패·표본 부족도 각각 FAIL·INCONCLUSIVE 결과를 가진
정상 sealed run이다. 성과가 나쁘다는 이유로 `INVALID`를 사용하지 않는다.

각 `EvidenceRun`은 하나 이상의 immutable identity segment를 가진다. segment는 code/config/schema/weapon,
data-source policy, fee/capital profile, `BootManifest` digest와 시작·종료 시각을 고정한다. 서로 다른 identity
segment의 PnL은 기본 집계에서 합산하지 않는다. `EvidenceRun/Segment`는 runtime 증거 수집 단위이고,
`09_learn`의 기존 `Campaign/TrialRecord`는 frozen hypothesis와 holdout을 검증하는 연구 단위다. Campaign은
VERIFIED promotion segment를 dataset manifest로 참조하며 두 identity를 합치지 않는다.

source/config/schema/roster가 바뀌면 기존 candidate segment를 `SEALED(reason=identity_changed)`하고 process를
`OUTDATED`로 표시한다. controlled restart와 새 `BootManifest`/segment 전까지 이후 데이터는 diagnostic이다.
변경 이전의 sealed segment는 자동 무효화하지 않는다.

`BuildCurrency`는 `RuntimePhase`가 아니다. process는 RUNNING인 동시에 OUTDATED일 수 있고 열린 position은 계속
보호한다. 어떤 build인지 증명할 수 없으면 `IDENTITY_UNKNOWN`이며 promotion eligibility는 fail-closed한다.

#### D00-08A-1 — 사후 무결성 quarantine과 invalidation

사후 proof failure가 발견됐다고 즉시 전체 run을 삭제하거나 `INVALID`로 단정하지 않는다.

```text
suspected proof failure
  → append EvidenceValidityEvent(QUARANTINE, affected interval, reason, proof refs)
  → promotion 집계에서 즉시 제외
  → blast radius 조사
      ├─ 오탐/영향없음 → VERIFIED 복귀 event
      └─ 무결성 파괴 확정 → INVALID event
```

`INVALID`는 journal replay conflict, PIT/lookahead 위반, snapshot/projection parity 파괴, 누락 write의 영향이
증거로 확정된 경우에만 사용한다. 원본 row와 과거 상태를 수정·삭제하지 않고 superseding validity event를
append한다. 의심만 있고 영향 범위를 모르면 QUARANTINED를 유지한다. 결함은 확정됐지만 깨끗한 경계를 증명할
수 없으면 전체 segment를 INVALID/EXCLUDED한다. `ARCHIVED`는 저장 위치일 뿐 VERIFIED/INVALID와 독립이다.

#### D00-08A-2 — promotion candidate abort와 runtime authority 분리

Abort는 **승격용 증거 수집 구간을 닫는 것**이며 항상 process 종료를 의미하지 않는다.

즉시 candidate abort/quarantine 대상:

- identity/manifest digest drift
- conflicting event id 또는 idempotency digest
- PIT/lookahead violation
- journal/projection replay mismatch
- schema/reducer version 불명 또는 필수 join closure 파괴
- 분류되지 않은 durable write gap/corruption

수치 정책이 필요한 abort 대상의 **측정·결정 방법**은 D00-08B, 실제 값은 D00-08C가 소유한다.

- proof heartbeat gap/TTL
- consecutive unhealthy samples
- capture completeness 하한
- SQLite lock/write failure budget
- disk watermark와 restart budget

abort 이후 동일 process가 안전하게 지속 가능하면 새 데이터는 diagnostic으로만 기록한다. 반면 DB/WAL 손상,
effect truth unknown, protection 불확실성처럼 거래 안전에도 영향을 주는 원인은 별도로 `RuntimeDecision`에
health fact를 제출해 NEW/ADD 차단, protective-only, reconcile 또는 process failure를 결정한다. evidence abort가
임의로 보호·감축을 막지 않고, runtime stop이 과거 증거를 자동 INVALID로 만들지도 않는다.

정상 seal과 abort 모두 `last_proven_sequence`, `ended_at`, `termination_reason`, evidence refs를 기록한다. 허용
종료 원인은 사전 선언 시간·표본 목표·sequential stopping rule, 운영/안전 조기 종료, 대표님 명시 종료,
controlled restart다. 사후에 성과를 본 뒤 임의 종료한 구간은 stopping-rule 위반으로 quarantine한다.

최소 durable 계약은 다음과 같다.

```text
EvidenceRunDeclaration
  run_id / protocol_digest / activation_gate_proof
  declared identity digests / fee-capital-source assumptions
  stopping rule / health-missingness thresholds / planned interval

EvidenceRunEvent                       # append-only
  DECLARED | ACTIVATED | SEALED | ABORTED | BUILD_OUTDATED | ARCHIVED
  effective sequence/time / reason / evidence refs / prior_event_digest

EvidenceValidityEvent                  # append-only, bounded scope
  run_id / segment_id / scope start-end
  prior/resulting eligibility / reason_code / evidence refs
  adjudicated_at / adjudicator
```

모든 decision/effect/fill/journal row는 `run_id`, `segment_id`, `boot_id` 또는 `BootManifest` digest,
cycle identity를 연결해야 한다. scan의 `capture_session_id` 하나만으로 PnL 종단까지 join됐다고 보지 않는다.

장기 운용 계약에는 WAL/checkpoint, DB rotation/archive, disk guard, stale PID detection, external watchdog,
log rotation, proof heartbeat, snapshot consistency를 포함한다. 고정 주기 재시작 자체를 목표로 삼지 않고 새
build 채택 또는 health/recovery 정책이 요구할 때 controlled restart한다.

watchdog의 자동 process 재시작을 최초 기동 승인 안의 복구로 볼 범위는 D00-11에서 확정하며, 재시작 횟수·시간창
같은 실제 값은 D00-08C에서 확정한다. paper-only·mainnet 주문 capability 0은 어떤 등급과
재시작에서도 불변이다.

정확한 soak 길이, rotation 크기, health 허용 임계는 실측 전 숫자를 추정하지 않고 `D00-08C`로 남긴다.

| ID | 결정 대상 | 상태 |
|---|---|---|
| D00-08A-1 | runtime/build/run/eligibility/integrity/retention 다축 상태 | DECIDED |
| D00-08A-2 | quarantine 우선·증명 후 invalidation·raw evidence 불변 | DECIDED |
| D00-08A-3 | evidence abort와 runtime authority 분리 | DECIDED |
| D00-08A-4 | EvidenceRun/Segment와 09 Campaign/Trial identity 분리 | DECIDED |
| D00-08B | soak·heartbeat·health·write/disk/restart 수치의 측정·결정 프로토콜 | DECIDED |
| D00-08C | 실제 Operational Policy 값과 근거 manifest | OPEN |

### DECIDED-00-08B — Operational Policy 수치의 측정·결정 프로토콜

수치는 세 종류로 구분한다.

```text
Structural Invariant
  설계 관계상 반드시 지켜야 하며 성능 표본으로 완화할 수 없는 조건

Measured Operational Value
  동일 identity의 진단·장애주입 증거에서 도출하는 cadence/TTL/deadline/budget

Strategy/Performance Parameter
  Stage 2 성과 검증이 소유하는 전략·리스크·관리 수치; D00-08B 범위 밖
```

runtime 안정성 수치와 전략 수익 수치를 같은 튜닝 캠페인에 섞지 않는다. 예를 들어 worker timeout·WAL·pulse TTL은
00/10 인프라 운영정책이고 trigger confidence·stop geometry·sizing fraction은 해당 도메인/Stage 2가 소유한다.

#### D00-08B-1 — 수치보다 먼저 고정하는 구조 불변식

- 모든 duration/deadline 계산은 monotonic clock을 사용하고 wall clock은 감사 시각에만 사용한다.
- outer deadline은 포함하는 inner 단계 budget과 proof/cleanup handoff를 수용해야 한다.
- `LATEST_WINS` loop는 정상 high-tail execution이 cadence를 지속 초과하면 timeout을 무작정 늘리지 않고 workload
  분해·bounded batch·cadence 재설계를 먼저 검토한다.
- `DURABLE_EVERY_ITEM`은 timeout/overload가 발생해도 pending item을 삭제·coalesce하지 않는다.
- watchdog restart cooldown은 이전 process 부재·flock release·unclean classification을 확인하기 전에 끝났다고
  간주하지 않는다.
- rotation/checkpoint/archive는 active mutation transaction과 교차하지 않고 proven checkpoint/segment 경계에서
  수행한다.
- promotion candidate 중 policy 값을 바꾸면 같은 segment를 이어가지 않고 새 policy digest와 segment를 발급한다.
- mainnet signed-order capability, lookahead, duplicate terminal effect, unclassified execution write divergence,
  proof-chain conflict의 허용 budget은 0이다.

#### D00-08B-2 — MeasurementManifest와 동일 identity 표본

모든 측정은 다음 manifest에 귀속한다.

```text
OperationalMeasurementManifest
  measurement_id / protocol_version
  code/config/schema/dependency/arsenal digests
  host hardware / OS / Python / SQLite identity
  dataset/source/endpoint policy
  worker roster and work-class policy
  DB/WAL/checkpoint/retention policy
  start/end / run-attempt/boot/segment ids
  fault-injection schedule
  metric definitions and censoring rules
```

서로 다른 build·hardware·schema·DB policy의 percentile을 합쳐 하나의 threshold 근거로 사용하지 않는다. warm-up,
controlled restart, 외부 API throttle, process pause, fault injection 구간을 라벨하며 실패·timeout 표본을 정상 표본에서
조용히 제외하지 않는다. 측정 불가와 0을 구분하고 clock rollback·suspend/resume 구간을 별도 분류한다.

#### D00-08B-3 — 필수 계측 축

| 축 | 필수 측정 |
|---|---|
| Worker | tick duration p50/p95/p99/high-tail, queue age, deadline miss, consecutive failure, coalesce count |
| Effect latency | signal→intent→approval→claim→fill/protection 각 구간과 end-to-end |
| DB | transaction/lock-wait/WAL checkpoint duration, busy/error class, writer별 rows/bytes |
| Runtime proof | pulse interval/jitter/gap, proof append latency, phase/constraint propagation latency |
| Recovery | failure detection→deny, process exit→recovery boot, reconcile→proof, restore까지의 시간 |
| Shutdown | 단계별 duration, executor drain, final reconcile, proof, close, lease/flock release |
| Storage | DB/WAL/log/evidence 성장률, archive throughput, free-space lead time, rebuild duration |
| Evidence | required join completeness, missingness, proof gap, quarantine/invalid scope, segment continuity |
| External source | request latency/error/throttle/cooldown과 endpoint별 budget consumption |

평균만으로 deadline을 정하지 않는다. high-tail과 실패 분포, 연속 stall, 상관된 다중 worker/DB 장애를 함께 본다.
sample count와 관측 기회가 부족하면 “안전”이 아니라 `INSUFFICIENT_EVIDENCE`다.

#### D00-08B-4 — 장애주입과 recovery coverage matrix

정상 soak만으로 recovery 값을 정하지 않는다. 최소 fault family는 다음과 같다.

```text
worker exception / timeout / hung sync executor
SQLite busy / WAL growth / disk full-near / read-only-corrupt simulation
process SIGTERM / SIGKILL / abrupt exit
stale pulse / scheduler stall / host suspend-resume / clock step
owner fence conflict / stale lock text / PID reuse simulation
claim-before-submit crash / fill-before-projection crash / UNKNOWN effect
protection replacement crash / open-position restart / reconcile non-convergence
external API timeout / throttle / partial market data
learning/projection store failure while protection/reduction continues
```

각 주입은 detection, capability reduction, durable pending truth, recovery directive, proof, restore 또는 operator
escalation까지 종단 판정을 가진다. “exception을 발생시켰다”만으로 coverage를 완료 처리하지 않는다.

#### D00-08B-5 — symbolic derivation rule

실제 숫자는 임의 상수가 아니라 다음 관계를 만족하도록 후보를 만든다.

```text
WorkerTimeout
  := measured high-tail execution + observed scheduler/DB/source margin

PulseStaleTTL
  := pulse cadence + worst proven scheduling/proof jitter + detection margin

InternalShutdownDeadline
  := bounded stage budgets + executor/reconcile/proof handoff margin

ExternalForceDeadline
  > InternalShutdownDeadline + supervisor observation/termination margin

RestartCooldown
  >= previous attempt cleanup/flock-release proof upper bound

DiskGuardLeadTime
  := remaining usable bytes / high-growth-rate estimate
  > operator response + seal/archive/recovery time + margin
```

이 식은 숫자를 자동 생성하는 만능 공식이 아니라 후보가 구조적으로 모순되지 않는지 검증하는 계약이다. high-tail이
지속적으로 cadence/deadline을 침범하면 margin을 줄여 통과시키지 않고 workload·writer contention·외부 timeout의
근본 원인을 수정한 뒤 다시 측정한다.

#### D00-08B-6 — 정책 후보의 동결·검증·승격

```text
Diagnostic measurement
  → 후보 계산 + 원인 분석
  → OperationalPolicyCandidate 동결
  → fault-injection validation
  → fixed-policy soak
  → independent evidence verification
  → OperationalPolicyManifest activation
```

```text
OperationalPolicyManifest
  policy_id / version / digest
  각 값 / 단위 / 적용 scope
  derivation rule / measurement refs / confidence caveat
  structural invariants / abort conditions
  effective_from / supersedes
  approver / verification proofs
```

Diagnostic run에서는 segment 사이에 후보를 바꿀 수 있지만 promotion candidate가 시작된 뒤에는 값을 동적으로
최적화하지 않는다. 학습 시스템은 향후 policy 변경을 **제안**할 수 있으나 validation·새 manifest·새 segment 없이
runtime 값을 직접 활성화하지 않는다.

#### D00-08B-7 — soak 완료는 시간 하나가 아니다

soak 종료는 다음의 교집합으로 판정한다.

- 사전 선언 wall-time/active-time 조건
- 각 critical worker·command·effect family의 최소 관측 기회
- open-position/protection/restart/reconcile lifecycle coverage
- 정해진 fault matrix의 terminal proof
- DB/WAL/disk 성장과 rotation/archive cycle 관측
- proof/journal/projection completeness와 rebuild 검증
- unclassified critical divergence 0

따라서 “72시간 실행됨”만으로 완료하지 않고, 반대로 필요한 lifecycle·fault coverage가 이미 충족돼도 사후 PnL을
보고 임의 종료하지 않는다. 정확한 시간·표본·허용 gap은 D00-08C에서 사전 동결한다.

#### D00-08B-8 — D00-08C가 채워야 할 값 그룹

| 값 그룹 | 상태 |
|---|---|
| worker cadence/timeout·batch·backlog age | OPEN — 실측 필요 |
| in-process/cross-process restart budget·window·cooldown | OPEN — 장애주입 필요 |
| pulse cadence/TTL·proof checkpoint cadence | OPEN — jitter 측정 필요 |
| 단계별/전체 shutdown·force deadline | OPEN — quiescence 주입 필요 |
| reconcile convergence·recovery verification budget | OPEN — crash matrix 필요 |
| SQLite busy/checkpoint/WAL/rotation/archive policy | OPEN — contention·성장 측정 필요 |
| disk guard·log/evidence retention | OPEN — 성장률·복구시간 측정 필요 |
| promotion capture completeness·health/missingness abort | OPEN — 증거 pipeline 측정 필요 |
| soak duration·event opportunity·fault coverage target | OPEN — protocol declaration 필요 |

이 값들이 증거와 함께 `OperationalPolicyManifest`로 동결될 때 D00-08C를 DECIDED로 변경한다.

### DECIDED-00-09 — fact-driven worker scheduling·backpressure·failure containment

현행의 non-overlap cadence와 missed-period coalescing은 보존한다. 다만 worker task가 살아 있다는 사실을
health로 간주하지 않는다. 현재 `CadencedLoop`는 tick timeout/exception을 내부에서 누적한 뒤 계속 실행하므로,
task 종료만 감시하는 supervisor는 영구적인 tick 실패를 restart/escalation 대상으로 보지 못할 수 있다.
또한 `critical: bool`이 worker 전체를 정상/kill 두 등급으로 압축하고 critical 소진 시 kill authority를 직접
trip하는 구조는 D00-03의 단일 capability reducer와 충돌한다.

worker는 runtime authority를 직접 변경하지 않는 **fact producer**로 확정한다.

```text
WorkerProgress
  → WorkerHealthFact
  → RuntimeConstraint(root_cause_id)
  → RuntimeDecision
      ├─ CapabilityDecision
      └─ RecoveryDirective
```

`critical` bool과 worker 내부의 direct kill/recovery mutation은 제거 대상이다. worker는 자신의 진행·오류·
watermark·backlog·의존 사실 품질만 보고하고, reducer만 권한 축소와 필수 복구 작업을 계산한다. 전역 health
score는 만들지 않는다. 서로 대체할 수 없는 `OWNER_FENCE_LOST`, `PROTECTION_UNCERTAIN`, `SCAN_STALE`,
`STORE_WRITE_UNCERTAIN` 같은 typed constraint를 숫자 하나로 상쇄하지 않는다.

#### D00-09A — WorkerContract와 scoped fact dependency

```text
WorkerContract
  worker_id / work_class
  produced_fact_contracts
  required_fact_contracts
  progress_deadline_policy
  backlog_policy / failure_policy / restart_profile
  affected_capabilities / optional_dependency_scope

FactRequirement
  fact_kind / scope
  minimum_quality / max_age / required
```

worker 간 수동 DAG를 별도 SSOT로 두지 않는다. 실제 의존성은 “누가 누구를 호출하는가”가 아니라 consumer가
요구하는 **scope가 맞고 충분히 최신인 fact**로 선언한다. 예를 들어 BTC entry가 요구하는 BTC observation의
age/quality가 부족하면 BTC 신규위험만 막고, ETH나 기존 position 보호까지 전역 전파하지 않는다. 운영 화면용
worker graph는 이 계약에서 파생할 수 있지만 권위는 아니다.

Capability는 family/prerequisite 관계만 명시한다.

```text
RISK_INCREASE
  ├─ NEW_POSITION
  └─ ADD_POSITION

RISK_REDUCTION
  ├─ REDUCE_POSITION
  └─ EXIT_POSITION

PROTECT_POSITION       # RECONCILE과 형제 capability
RECONCILE
```

부모 `RISK_INCREASE` denial은 NEW와 ADD 모두에 전파된다. 반면 특정 NEW pipeline 장애가 ADD까지 자동 차단하지
않으며, PROTECT가 RECONCILE의 자식인 것처럼 모델링하지 않는다. 각 `CapabilityDecision`은 allowed 여부뿐 아니라
직접 constraint, root cause fact, `last_changed_revision`, 복원 조건을 가진다.

#### D00-09B — work class와 durable backpressure

모든 worker에 동일한 queue/cadence 의미를 적용하지 않는다.

| Work class | 대상 예 | backlog 계약 |
|---|---|---|
| `LATEST_WINS` | scan·watch wakeup·market/health refresh | 실행 중 발생한 중간 wakeup은 coalesce하고 최신 coherent revision을 처리 |
| `DURABLE_EVERY_ITEM` | intent·effect·reservation·protective fill·reconcile | durable store가 queue SSOT; bounded batch와 oldest-item age를 health로 발행 |
| `CHECKPOINTED_BATCH` | calibration·exit review·graduation·learning maintenance | durable checkpoint 이후 재개; lag가 매매 truth를 유실시키지 않음 |

무제한 in-memory queue는 금지한다. signal은 latency를 줄이는 wakeup일 뿐 authority가 아니며, signal 유실 시에도
fallback cadence가 durable pending row를 다시 찾는다. `DURABLE_EVERY_ITEM`을 단순 coalesce해 effect를 버리거나,
`LATEST_WINS`를 전건 재생해 stale market work가 현재 판단을 밀어내지 않는다.

#### D00-09C — effect-family priority와 starvation 방지

worker 이름이 아니라 **실행될 effect family**가 우선순위를 소유한다.

```text
P0  authority 축소 / UNKNOWN effect terminal-truth reconcile
P1  protective exit / protection restore
P2  risk-reducing manage
P3  NEW / ADD risk
P4  projection / learning / calibration / maintenance
```

따라서 하나의 manage cycle에서도 EXIT/REDUCE는 ADD보다 앞선다. 우선순위는 동일 executor/DB writer 경합에서
위험 증가가 보호·감축을 밀어내지 않게 하지만, 낮은 우선순위가 영구 굶지 않도록 bounded batch·age promotion·
per-class concurrency budget을 함께 둔다. network I/O를 store transaction 안에 넣지 않는 D00-05는 그대로다.

#### D00-09D — progress health와 incident recovery state machine

worker health는 thread/task 생존이 아니라 유용한 진전으로 판정한다.

```text
WorkerState
  STARTING | HEALTHY | LAGGING | DEGRADED | FAILED
  | GIVEN_UP | RECOVERING | STOPPED

WorkerProgress
  last_attempt / last_success / output_watermark
  consecutive_failures / deadline_misses
  backlog_count / oldest_backlog_age
  last_error_class / dependency_fact_revisions
```

`CadencedLoop`가 tick 오류를 계속 수용하더라도 progress policy가 임계를 넘으면 typed failure fact를 내보내고,
failure policy가 요구할 경우 supervisor에 명시적 restart request를 제출한다. 모든 worker에 현재의 단일
`5 in 60s, 1→30s` restart profile을 강제하지 않고, idempotency·외부 terminal truth·재구축 비용에 따라
worker별 profile을 둔다. 실제 횟수와 시간창은 D00-08B 프로토콜로 측정해 D00-08C에서 확정한다.

복구 incident는 전역 `RuntimePhase`와 별도다.

```text
DETECTED → BACKING_OFF → RESTARTING? → REBUILDING? → VERIFYING → CLOSED
                                               └──────────────→ FAILED/GIVEN_UP
```

process/thread가 다시 떴다는 이유만으로 capability를 복원하지 않는다. `VERIFYING`은 필요한 연속 성공,
현재 output watermark, backlog 정상화, reconcile proof와 owner fence를 확인한다. 권한 축소는 빠르게, 권한
복원은 증명 후 느리게 적용한다. recovery directive는 directive identity와 idempotency key를 가져 중복 worker가
같은 protection/reconcile 작업을 중복 실행하지 않는다.

#### D00-09E — worker failure 영향 행렬

| 실패 lane | 직접 영향 | 보존되는 경로 |
|---|---|---|
| scan | SCAN과 해당 scope의 NEW 차단 | 기존 position PROTECT/REDUCE/RECONCILE |
| watch | watch 기반 fire와 해당 NEW 차단 | 기존 durable position 관리 |
| entry | NEW 차단 | PROTECT/REDUCE/EXIT/RECONCILE |
| exit·manage·kill authority | NEW+ADD 차단, 즉시 복구 directive | 확인 가능한 보호·감축·reconcile |
| clock | last-good offset TTL 이후 time-sensitive NEW+ADD 차단 | 비시간민감 관찰과 확인 가능한 감축 |
| learning·calibration·exit review·graduation | trading capability 불변 | evidence/capture grade만 저하 |
| macro record-only | 현행 trading capability 불변 | future consumer가 생기면 그 weapon scope만 차단 |
| liquidation stream | 이를 필수 fact로 선언한 weapon scope만 차단 | 다른 weapon·기존 position 관리 |
| Telegram/operator surface | trading capability 불변 | 로컬 runtime·durable state |

dependency가 optional인지 required인지 consumer contract가 결정한다. `macro가 죽으면 항상 허용`, `collector가
죽으면 전역 kill` 같은 worker-name 하드코딩을 만들지 않는다.

#### D00-09F — 수치 튜닝 전 계측 계약

현행 cadence/timeout 값은 초기값으로 보존하되 최적값으로 간주하지 않는다. D00-08B 프로토콜에서 다음을 같은 identity
segment별로 측정한 뒤 cadence·timeout·restart budget을 확정한다.

- tick duration p50/p95/p99, deadline miss와 consecutive failure
- signal→claim/effect latency, durable backlog count와 oldest age
- DB lock wait/transaction duration, public API budget과 throttling
- worker failure→constraint 발행→capability 축소 시간
- recovery 시작→proof verified→capability 복원 시간
- protection debt와 UNKNOWN effect 체류시간

| ID | 결정 대상 | 상태 |
|---|---|---|
| D00-09A | worker는 health fact만 발행하고 reducer만 authority를 결정 | DECIDED |
| D00-09B | scoped FactRequirement가 의존성 SSOT; worker DAG는 파생 view | DECIDED |
| D00-09C | LATEST_WINS·DURABLE_EVERY_ITEM·CHECKPOINTED_BATCH 분리 | DECIDED |
| D00-09D | effect-family priority와 starvation 방지 | DECIDED |
| D00-09E | progress health·typed recovery incident·proof-based restore | DECIDED |
| D00-09F | cadence/timeout/restart 수치는 D00-08B로 측정 후 D00-08C에서 확정 | OPEN |

### DECIDED-00-10 — aggregate command authority·journal·state·projection

DB ownership은 파일 수나 repository class 수가 아니라 **하나의 비즈니스 사실을 원자적으로 완성하는
command transaction**으로 정의한다. 같은 SQLite 파일을 쓴다는 사실만으로 같은 aggregate인 것도 아니고,
파일을 나눈다는 사실만으로 ownership이 분리되는 것도 아니다.

현행 `runtime.sqlite3`의 물리 배치는 유지한다. risk reservation·approval·effect command·execution state와
paper account를 서로 다른 DB로 분리하면 fill 도중 한쪽만 commit되는 상태를 SQLite 단일 transaction으로 막을
수 없다. 반대로 observation·learning의 고빈도 또는 fail-soft write를 execution truth DB에 합치면 보호·감축
경로의 write lock과 경합한다. 따라서 **물리 DB 재편이 아니라 table family별 command authority와 transaction
경계 명시**가 개선의 중심이다.

#### D00-10A — 현행에서 보존할 원자성

- scenario leg CAS와 READY `EntryIntent` 발행은 같은 transaction을 유지한다. 이것이 scenario→entry의
  transactional outbox다.
- risk-increasing prepare는 reservation·approval·effect command·initial execution state·binding evidence를
  같은 transaction으로 유지한다.
- execution/protection event 적용, paper fill, position/account 갱신은 같은 main-DB transaction을 유지한다.
- claim은 ownership fence·runtime authority·reservation·position/effect current truth를 같은 transaction에서
  관찰하고 전이한다.
- learning/notification/운영 UI 실패가 execution/protection transaction을 rollback시키지 않는 fail-soft 경계를
  유지한다.

`effect_outbox`는 일반 메시지 발송 outbox가 아니라 effect command/claim lifecycle state다. 이름만 보고 generic
outbox와 통합하지 않는다. 별도 외부 비동기 consumer가 없는 곳에 generic inbox 테이블도 만들지 않는다.

#### D00-10B — aggregate command ownership 표

| 논리 소유권 | 허용 command | mutation authority |
|---|---|---|
| Runtime Authority | `PublishAuthority`, `TripConstraint`, `Set/ClearManualKill` | `AuthorityVersionStore` |
| Ownership | `Acquire/Renew/ReleaseLease` | `OwnershipStore` |
| Scenario | `MaterializeScenario`, `ApplyLegEvent`, `ConsumeIntent`, `ReapScenario` | `ScenarioStore` |
| Execution Book | `PrepareRiskEffect`, `PrepareManageEffect`, `ClaimEffect`, `ApplyExecution`, `ApplyProtection`, `TerminalizeEffect` | main-DB execution command facade |
| Paper Account | `ApplyFill`, `AccrueFunding`, `AdvanceProtectionWatermark`, `RecordSignalArrival`, `AdvancePortfolioCheckpoint` | Execution Book 내부 account command |
| Reverse | `Open/Advance/ExpireProposal`, `ObserveAndAdvanceTerminal` | reverse command facade + 좁은 main-DB transaction port |
| Decision Attribution | `RecordManageDecisionWithPublication`, `PublishReferenceEvent`, `ReconcileCompleteness` | learning command facade |
| Observation Capture | `AppendFlow/Snapshot/Disposition`, `Prune` | 각 observation projection owner |
| Learning Projection | `RecordRiskVerdict`, `RebuildCalibration`, `AppendExitReview/GraduationProposal` | 각 projector |

한 table family에는 command writer가 하나만 존재한다. application/domain 계층의 raw SQL을 금지하고 typed
command/read port만 허용한다. 여러 논리 책임을 같은 transaction에서 바꿔야 하는 command는 facade 내부의
좁은 전용 SQL을 사용한다. `GenericRepository[T]`, 전역 `UnitOfWork`, `GenericAggregateStore` 같은 범용 God
abstraction을 만들지 않는다.

#### D00-10C — portfolio query에서 숨은 mutation 제거

현행 `PortfolioRiskSnapshot.current()`는 read model처럼 호출되지만 `BEGIN IMMEDIATE` 아래에서
`shadow_account_state`의 equity peak·KST day boundary·last equity를 갱신한다. Entry·Manage·Kill의 query 호출
순서가 account checkpoint mutation 순서가 되는 ownership 위반이다.

이를 다음 두 계약으로 분리한다.

```text
ReadPortfolioSnapshot
  → durable checkpoint와 current market facts를 읽는 순수 query
  → UPDATE/DELETE/INSERT 0

AdvancePortfolioCheckpoint
  → 지정된 portfolio/account authority만 coherent revision당 실행
  → peak·KST day boundary·last equity·account revision을 원자 갱신
  → resulting snapshot과 revision 반환
```

Entry·Manage·Kill은 임의로 checkpoint를 진전시키지 않고 published portfolio snapshot/revision을 소비한다.
claim-time에는 D00-04에 따라 해당 approval이 기대한 portfolio/account revision을 main-DB transaction 안에서
다시 검증한다.

#### D00-10D — journal·operational state·projection·outbox 분류

```text
Immutable Journal
  수정하지 않는 full typed fact/event payload

Operational State
  현재 command/effect/account/position 상태; command로만 전이

Replayable Projection
  명시된 journal + reducer version + watermark에서 재생 가능한 조회 상태

Transactional Outbox
  aggregate 전이와 같은 transaction에서 발행된 durable 후속 작업
```

각 projection은 최소한 다음 manifest를 가진다.

```text
ProjectionManifest
  projection_name / schema_version / reducer_version
  source_journals_or_tables / source_identity_policy
  applied_through_watermark / rebuildable_from
  retention_policy / completeness_status / last_rebuild_proof
```

observation snapshot·flow history·scan disposition처럼 retention으로 원본이 사라지는 plane은 보존 구간 밖까지
replayable하다고 표시하지 않는다. `calibration_observations`는 fill/source event에서 재구축되는 materialized
projection이지 immutable raw truth가 아니다. `risk_decisions`는 fail-soft verdict evidence이며 execution 승인
truth는 main DB의 reservation/approval이다. `binding_telemetry`와 risk verdict evidence는 동일 grain이나 1:1
truth로 간주하지 않고, migration 시 legacy projection 또는 통합 projection으로 disposition을 확정한다.

#### D00-10E — execution full-event journal과 baseline

현행 `execution_events`는 event id·client order id·digest·kind만 보존하므로 idempotency ledger이지 full replay
journal이 아니다. 목표 구조에서는 typed execution/protection event의 전체 versioned payload를 immutable append하고
같은 transaction에서 operational state와 paper account를 갱신한다.

```text
BEGIN IMMEDIATE
  validate event identity/source sequence/fence/current revisions
  append FullExecutionEvent
  advance Effect/ExecutionOrderState
  apply Fill/Position/Account/Fee/Funding mutation
  advance aggregate revisions and projection watermark
COMMIT
```

기존 digest-only row로 과거 payload를 복원했다고 주장하지 않는다. migration 시 proven operational snapshot,
open effect/position/protection closure와 digest를 `ExecutionBaselineCheckpoint`로 봉인하고, **그 checkpoint 이후의
full event부터 replayable**로 선언한다. baseline 이전 구간은 원본 증거가 허용하는 범위만 조회한다.

`execution_projections`는 현재 위험·보호 판단이 직접 소비하는 operational reduced state이므로 migration 전에는
rebuildable cache로 취급하지 않는다. 목표 이름/계약은 `ExecutionOrderState`와 replay-only projection을 구분한다.

#### D00-10F — manage attribution의 transactional publication

`manage_decisions`는 decision content SSOT이고 `evidence_events`의 manage event는 digest reference다. 둘을 별도
best-effort transaction으로 쓰면 decision은 존재하지만 reference event가 영구 누락되는 창이 있다.

같은 `learning.sqlite3` transaction에서 다음을 함께 기록한다.

```text
ManageDecisionRecord
+ DecisionReferencePublication(READY, deterministic event identity)
```

publisher는 READY publication을 event ledger에 멱등 반영한 뒤 terminalize한다. 동일 DB에서 직접 atomic append가
가능하면 facade가 한 transaction으로 처리할 수 있지만, repository를 합치기 위한 generic UoW는 만들지 않는다.

learning DB 실패를 execution DB와 2-phase commit으로 묶지 않는다. 특히 보호·감축 effect는 우선 완료하며
attribution 실패는 explicit completeness gap, capture-grade 저하와 replay directive로 복구한다. UI/감사 query는
decision과 reference event가 항상 1:1이라고 가정하지 않고 completeness proof를 확인한다.

#### D00-10G — reverse terminal truth의 단일 command

같은 main DB 파일을 사용해도 protective legs·UNKNOWN effect·position residual을 별도 connection/read로 관찰한 뒤
reverse CAS를 따로 commit하면 하나의 point-in-time proof가 아니다. 다음 좁은 command가 동일 connection에서
관찰과 전이를 완결한다.

```text
ObserveAndAdvanceReverseTerminal(
  proposal_identity,
  expected_proposal_version,
  expected_position_version,
  observed_at
)
  → read live protective legs
  → read UNKNOWN/nonterminal effects
  → read current residual and causal exit effect
  → verify versions and terminal predicate
  → CAS reverse proposal
  → append reverse transition
  → commit or typed denial
```

판단 재료를 app에서 읽어 DTO로 넘기지 않는다. main-DB transaction이 current truth를 직접 읽는다. proof가
불완전하면 `PENDING/UNPROVEN`을 반환하고 다음 reconcile에서 재평가하며, flat을 추정해 reverse permission을
열지 않는다.

#### D00-10H — concurrency token·CAS·typed rewind

모든 mutable row에 generic `revision`을 붙이지 않는다. **과거 관찰값을 근거로 후속 mutation을 실행하는
aggregate**만 의미가 명확한 monotonic concurrency token을 가진다.

| Token | 의미 | 대표 대상 |
|---|---|---|
| `aggregate_revision` | 도메인 aggregate 상태 변경 세대 | Account·Position·Scenario·Effect |
| `authority_epoch` / `last_changed_revision` | 허용·금지 권위 변경 이력과 ABA 방지 | Kill·Capability |
| `fencing_token` | 현재 mutation owner 세대 | process/worker ownership |
| `source_sequence` | 외부 또는 simulator event 순서 | Execution·Protection event |
| `projection_watermark` | journal 반영 진행도 | Calibration·operator/read projection |
| `schema_version` / `reducer_version` | payload 해석·파생 규격 | journal/projection manifest |

state-changing command는 필요한 expected token을 제출하고 상태 변경과 token 증가를 같은 transaction에서
commit한다. 동일 command의 멱등 replay와 진짜 no-op은 token을 불필요하게 올리지 않고 기존 outcome을 반환한다.
성공적으로 다른 상태로 전이한 token은 이전 값으로 돌아가지 않아 `ALLOW→DENY→ALLOW`, balance/position
값 복귀 같은 ABA에서 오래된 승인을 폐기한다.

CAS 실패는 generic exception이나 blind retry가 아니라 typed outcome이다.

```text
STALE_ACCOUNT | STALE_POSITION | STALE_PROTECTION | STALE_EFFECT
AUTHORITY_CHANGED | OWNER_FENCE_LOST | ALREADY_TERMINAL
SOURCE_SEQUENCE_GAP | PROJECTION_BEHIND
```

effect family별 rewind는 다음과 같다.

| 실패 대상 | rewind/recovery |
|---|---|
| NEW | stale approval 폐기 → current portfolio에서 risk 재승인 |
| ADD | position·scenario·planned rung·blended risk부터 재승인 |
| REDUCE | current residual에서 manage intent 재생성; 과다청산 방지 |
| EXIT | current position과 terminal effect 확인; 중복 exit 금지 |
| PROTECT | position/protection revision 재조회 → replacement command 재생성 |
| RECONCILE | 외부/adapter terminal truth와 current effect identity 재확인 |
| Projection | durable watermark부터 멱등 replay |
| Owner fence | 자동 거래 재시도 금지 → ownership recovery |

`while cas_failed: reread_and_retry_same_command()` 패턴을 금지한다. Immutable journal에는 aggregate revision을
강제하지 않고 event identity/source sequence를, rebuildable projection에는 watermark를 사용한다.

| ID | 결정 대상 | 상태 |
|---|---|---|
| D00-10A | 현행 runtime/learning/observation 물리 DB 분리와 main-DB 원자성 보존 | DECIDED |
| D00-10B | table family별 typed command mutation authority 하나 | DECIDED |
| D00-10C | portfolio query의 숨은 account mutation 제거·명시적 checkpoint command | DECIDED |
| D00-10D | journal·operational state·projection·outbox 구분과 manifest | DECIDED |
| D00-10E | full execution event + operational/account state 원자 반영·baseline 이후 replay | DECIDED |
| D00-10F | manage decision + publication outbox 원자 기록·fail-soft completeness 복구 | DECIDED |
| D00-10G | reverse terminal observation + CAS + transition 단일 transaction | DECIDED |
| D00-10H | 용도별 concurrency token·CAS·effect-family typed rewind | DECIDED |

### DECIDED-00-11 — RunGrant·shutdown·watchdog·durable health proof

운영 권위를 세 축으로 분리한다.

```text
RunGrant
  → 이 identity의 process가 존재·재기동해도 되는가

RuntimeDecision / Boot Reconcile Proof
  → 현재 어떤 trading capability를 허용하는가

Durable Kill Authority
  → 신규위험 차단·감축·flatten 요구가 무엇인가
```

RunGrant가 유효하다고 NEW/ADD를 허용하지 않고, health가 회복됐다고 취소된 RunGrant를 되살리지 않으며,
watchdog이 kill을 임의 해제하지 않는다.

현행은 phase publication이 durable proof가 아니라 로그 한 줄이고, 외부 status는 최신 market observation 시각을
전체 heartbeat로 대신한다. 또한 critical worker가 restart budget을 소진해도 production hook은 kill만 trip한 뒤
`run_forever()`의 OS signal wait를 깨우지 않아 PID가 살아 있는 fatal zombie가 될 수 있다. watchdog 추가 전에
내부 fatal propagation·proof publication·shutdown quiescence를 먼저 완성한다.

#### D00-11A — immutable RunGrant와 identity 계보

대표님이 CLI Control Center에서 `봇 시작`을 승인하면 다음 immutable grant가 발급된다.

```text
RunGrant
  schema_version / grant_id / generation
  issued_by / approval_record / issued_at / not_before / expires_at
  mode = PAPER_SHADOW

  project_root_identity / data_dir_identity
  code_revision / dirty_tree_digest
  config_digest / tuning_digest / schema_digest
  weapon_arsenal_digest / dependency_lock_digest

  allowed_control_commands
  restart_policy_id
  revoked_at / revoked_reason
  content_digest

  state
    ACTIVE | SUSPENDED | REVOKED | EXHAUSTED | COMPLETED
```

RunGrant는 control-plane의 durable SSOT에 보관하며 runtime execution DB의 kill/account 상태와 분리한다. main DB가
불확실할 때도 watchdog이 “process를 시작해도 되는가”를 판정할 수 있어야 하기 때문이다. tamper threat model이
필요한 배치에서는 digest에 더해 MAC/signature를 사용하되 같은 host의 단순 digest를 인증으로 과장하지 않는다.

identity 계보는 다음과 같다.

```text
RunGrant                         # 운영 승인
  → RuntimeAttempt              # 한 process 시도
      → BootManifest / boot_id  # 실제 build·config·process identity
          → Evidence Segment    # 그 boot에서 나온 성과 증거 구간
```

controlled restart는 같은 유효 grant 아래 새 `RuntimeAttempt`와 `boot_id`를 만들 수 있지만 이전 evidence segment를
닫고 새 segment를 연다. code/config/schema/arsenal identity가 grant와 다르면 자동 채택하지 않는다.

runtime은 composition/startup notification 전에 grant를 검증하고, 실제 flock 획득 뒤 current generation과 digest를
다시 확인한다. grant expiry/revocation은 orderly stop 요청이지 kill-clear나 position 삭제가 아니다.

#### D00-11B — CLI·Control Supervisor·Runtime process 분리

```text
CLI/TUI
  → typed operator command
Control Supervisor
  ├─ RunGrant command authority
  ├─ durable restart ledger
  ├─ process manager / watchdog
  └─ proof reader
       → V3 Runtime process
```

CLI는 attach/detach 가능한 운영 화면이며 runtime 생존의 부모 권위가 아니다. CLI 렌더 crash나 terminal 종료가
runtime을 죽이지 않는다. 화면 종료 시 `관제센터만 닫기`와 `봇도 정상 종료`를 명확히 구분한다. Control
Supervisor도 trading DB row·kill·effect·position을 직접 수정하지 않고 canonical runtime start/stop protocol만
호출한다.

Control Supervisor의 restart ledger는 process 밖에 durable해야 한다. supervisor의 in-process retry counter는
새 process마다 초기화되므로 외부 restart budget을 대신할 수 없다.

#### D00-11C — internal fatal propagation을 watchdog보다 먼저 완성

critical worker의 `GIVEN_UP`, worker-group fatal exit, unhandled controller fault는 typed `FatalRuntimeEvent`를
RuntimeController에 전달한다. `run_forever()`는 OS shutdown event만 기다리지 않고 fatal event와 race한다.

```text
operator/signal shutdown event ─┐
grant revoke/expiry event       ├→ RuntimeController lifecycle reducer
worker-group fatal event        ┤
internal unrecoverable event    ┘
```

fatal event를 받으면 NEW/ADD 제거, durable failure proof, cleanup을 수행한 뒤 non-zero exit한다. worker는 여전히
D00-09의 health fact만 제출하며, worker 자체가 process를 kill하거나 DB를 복구하지 않는다. `GIVEN_UP`의 process
종료/escalation 판단은 runtime lifecycle reducer가 소유한다.

signal handler는 장기 `start()` await가 끝난 뒤가 아니라 startup cleanup을 보장할 수 있는 lifecycle wrapper에서
먼저 설치한다. singleton/store/reconcile/worker start 중 SIGINT/SIGTERM도 같은 failed/aborted-start cleanup을
통과해야 한다.

startup 알림은 composition 시점이 아니라 singleton·store·reconcile·worker start와 첫 proof가 성공한 뒤
`RUNNING` 또는 `DEGRADED/RECOVERY_ONLY` identity를 포함해 보낸다. graceful shutdown은 explicit notification을
보내고 atexit fallback이 정상 종료를 비정상 종료로 오표시하지 않게 한다.

#### D00-11D — 정상 종료 상태기계와 quiescence proof

```text
SHUTDOWN_REQUESTED
  → RUN_GRANT_REVOKED_OR_SUSPENDED
  → RISK_INCREASE_DISABLED
  → PRODUCERS_STOPPING
  → IN_FLIGHT_QUIESCING
  → FINAL_RECONCILE
  → PROOF_SEALING
  → STORES_CLOSING
  → OWNER_RELEASED
  → STOPPED
```

정상 operator stop은 먼저 grant를 revoke/complete해 watchdog의 동시 restart를 막는다. NEW/ADD를 durable하게
제거한 뒤 scan/watch/entry producer를 멈추며, 이미 claim된 effect는 terminal 또는 typed pending/unknown
identity로 남긴다. Protection·Reduce·Reconcile은 final bounded cycle까지 실행할 수 있다.

async task cancel은 동기 executor command 종료 증명이 아니다. 모든 mutation executor는 다음을 제공한다.

```text
QuiescenceProof
  accepting_new_commands = false
  active_command_count = 0
  last_started_command_id / last_terminal_command_id
  pending_command_ids
  executor_threads_stopped
  writer_fence_token
```

executor의 `shutdown(wait=False)`만 호출하고 clean이라고 기록하지 않는다. end-to-end shutdown deadline은 worker
stop뿐 아니라 collector join·executor drain·final reconcile·proof·store close·lease release 전체를 감싼다. 단계별
remaining budget을 전달하며 deadline 초과 시 `FORCED_UNCLEAN`으로 봉인한다. 정확한 시간은 D00-08C에서 정한다.

owner lease와 process flock은 quiescence·final proof 뒤 가장 마지막에 release한다. lock 파일의 PID 문자열은
진단 정보일 뿐 ownership truth가 아니다. stale text/PID reuse로 판정하지 않고 실제 nonblocking flock과
PID start identity를 확인한다. 알 수 없는 process나 fence 충돌 시 watchdog이 강제 종료하지 않는다.

종료와 flatten은 서로 다른 operator command다.

```text
STOP_RUNTIME_PRESERVE_POSITIONS
  → position/effect truth 보존, evidence continuity 경계 기록, 재부팅 backfill/reconcile

STOP_AND_FLATTEN_PAPER
  → 명시적 flatten effect와 terminal proof 뒤 종료
```

paper position을 보존한 downtime은 실시간 protective evaluation이 중단된 구간이므로 backfill continuity proof 전까지
해당 evidence segment를 promotion-grade로 취급하지 않는다.

#### D00-11E — RuntimePulse·HealthProof·ShutdownProof 분리

`RuntimeDecision` revision은 권한/constraint 변화에만 증가한다. heartbeat마다 이를 증가시키지 않고 별도 pulse
sequence를 사용한다.

```text
RuntimePulse                         # atomic replace, 가벼운 외부 liveness
  schema_version / run_attempt_id / boot_id
  pid / process_started_at / pulse_sequence
  emitted_at / monotonic_uptime / phase / phase_since
  grant_id / grant_generation
  boot_manifest_digest
  critical_progress_digest
```

```text
HealthProof                          # 상태 변화 + periodic checkpoint append
  proof_id / prior_proof_digest
  grant/attempt/boot identity
  code/config/schema/arsenal/dependency digests

  runtime_decision_revision
  capability_decisions / active constraints / directives
  authority epoch / owner fencing token
  account/position/effect revisions

  per-worker progress/state/restart/error facts
  pending/UNKNOWN effects
  open positions / protection closure
  store integrity and lock facts
  observation/projection watermarks
  evidence segment / capture grade
  measured-vs-unknown provenance
  emitted_at
```

```text
ShutdownProof
  shutdown_id / command_id / shutdown_mode / reason
  requested_at / completed_at
  last durable effect/event sequence
  pending/UNKNOWN effect identities
  open-position/protection summary
  workers_stopped / executor_quiesced / stores_closed / owner_released
  disposition = CLEAN | RECOVERY_REQUIRED | FORCED_UNCLEAN
```

proof store는 atomic write/transaction과 restrictive local permission을 사용한다. `HealthSnapshot`의 임시 optimistic
constant를 measured fact로 복사하지 않고 `UNKNOWN/UNMEASURED`로 라벨한다. latest market observation 하나를 전체
runtime health로 사용하지 않는다. Watchdog은 runtime proof와 별도로 OS process identity와 flock truth를 확인한다.

#### D00-11F — watchdog 권한과 자동 재기동 분류

watchdog 허용 행위:

- process/pulse/proof/RunGrant/flock identity 확인
- canonical start와 controlled shutdown 요청
- restart attempt·cooldown·window ledger 기록
- 대표님에게 상태·원인·필요 조치 보고

watchdog 금지 행위:

- trading DB row, kill authority, position, reservation, effect 직접 수정
- kill clear, effect 재전송, protection 생성, quantity 보정
- strategy/risk/recovery READY 재판정
- 알 수 없는 PID 강제 종료
- 승인되지 않은 build/config/schema/arsenal 채택

자동 재기동은 다음을 모두 만족할 때만 같은 grant 아래 허용한다.

```text
grant ACTIVE·미만료·미취소·identity 일치
operator stop/expiry/revoke shutdown marker 아님
이전 process 확실히 부재 + actual flock 획득 가능
control/proof identity 검증 가능
cross-process restart budget 잔여
runtime DB read/integrity/schema preflight 통과
canonical boot reconcile 강제
```

open position이나 UNKNOWN/protection uncertainty는 process 시작 자체를 막지 않는다. 이를 해결할 boot reconcile이
필요하므로 `RECOVERY_ONLY`로 자동 기동하되 NEW/ADD capability는 0이다. current terminal truth·protection closure·
owner fence·worker progress가 증명된 뒤 active RunGrant 아래에서만 권한을 복원한다. 정책 안에서 수렴하지 못하면
grant를 `SUSPENDED`하고 대표님 승인을 요구한다.

사람 승인이 필요한 조건:

- grant 부재·만료·취소 또는 identity drift
- DB corruption/unreadable, schema migration 필요, disk capacity 부족
- singleton/fencing/unknown-process conflict
- cleanup `FAILED/FORCED_UNCLEAN` 반복
- cross-process restart budget 소진·crash loop
- critical worker `GIVEN_UP` 같은 deterministic/persistent failure
- proof chain/identity 판정 불가
- boot reconcile·protection/effect uncertainty 반복 미수렴
- 분류되지 않은 process death 반복

SIGKILL·전원 중단은 valid grant와 budget이 있다고 곧바로 정상 재개하는 사유가 아니다. unclean attempt로 기록하고
recovery-only boot reconcile을 강제한다.

#### D00-11G — fast deny·slow restore와 운영 표시

```text
pulse stale / process exit / fatal worker
  → promotion eligibility 즉시 제거
  → NEW/ADD 허용 추정 금지
  → restart/recovery classification

recovery-only process start
  → reconcile + current watermarks + progress
  → owner fence + protection closure + effect truth
  → required consecutive healthy proofs
  → capability restore
```

`process restarted ≠ runtime recovered ≠ promotion eligible`을 CLI·Dashboard·Telegram 모두 동일하게 표시한다.
Control Center는 RunGrant 상태, attempt/restart budget, last pulse/proof, cleanup disposition, recovery blocker를 한 화면에
노출한다.

#### D00-11H — 구현 순서와 수치 소유권

구현 순서는 다음으로 고정한다.

1. critical worker fatal event를 RuntimeController에 전파하고 cleanup 후 non-zero exit
2. supervisor progress/state를 runtime health surface에 노출
3. startup signal cleanup과 end-to-end shutdown deadline·intent·quiescence proof
4. startup/shutdown notification을 실제 lifecycle proof 뒤로 이동
5. RunGrant validator·RuntimePulse·HealthProof·ShutdownProof·cross-process restart ledger
6. 기존 ops CLI가 grant/proof/actual flock을 사용하도록 교체
7. 분류 테스트와 fake process soak 후 external watchdog 배치
8. stale V2 healthcheck/cron 참조는 replacement 증명 뒤 제거

restart 횟수·window·cooldown, pulse TTL, proof checkpoint 주기, 전체/단계별 shutdown deadline, reconcile 수렴 예산은
D00-08B 프로토콜로 측정하고 D00-08C가 실제 값을 소유한다.

| ID | 결정 대상 | 상태 |
|---|---|---|
| D00-11A | immutable RunGrant와 Grant→Attempt→Boot→Evidence identity 계보 | DECIDED |
| D00-11B | CLI·Control Supervisor·Runtime process 분리와 durable restart ledger | DECIDED |
| D00-11C | critical fatal propagation·startup signal cleanup·정확한 lifecycle notification | DECIDED |
| D00-11D | risk 차단→quiesce→reconcile→proof→lease release shutdown state machine | DECIDED |
| D00-11E | RuntimePulse·HealthProof·ShutdownProof와 measured provenance | DECIDED |
| D00-11F | watchdog process-only 권한·recovery-only restart·사람 승인 경계 | DECIDED |
| D00-11G | fast deny·proof-based slow restore·operator display semantics | DECIDED |
| D00-11H | 구현 순서 확정; restart/pulse/shutdown/reconcile 실제 값은 D00-08C | OPEN |

## 3.4 완료 시 작동 방식

### 3.4.1 Boot

```text
1. RunGrant·typed settings·paper-only capability 검증
2. startup signal/fatal-event lifecycle wrapper 설치
3. singleton acquire + RunGrant generation 재검증
4. BootManifest와 RuntimeAttempt identity 봉인
5. stores open + schema/integrity 검사
6. endpoint capability 검증
7. RECOVERY_ONLY 상태에서 durable effect/position/protection reconcile
8. kill/data/risk authority load
9. weapon manifest와 evaluator registry 조립
10. coherent portfolio snapshot 생성
11. no-risk-increase 상태에서 workers 시작
12. 첫 progress·RuntimePulse·HealthProof 발행
13. reducer가 capability를 판정하고 RUNNING/DEGRADED를 공시
14. proof 뒤 startup notification 발행
```

중간 실패 시 부분 worker를 남기지 않고 역순 cleanup한다.

### 3.4.2 Scan cycle

```text
01 coherent observation
  → 02 immutable level book
  → 03 strategy opinions
  → candidate/slot eligibility attribution
  → 04 scenarios materialize/enqueue
  → scan disposition + evidence journal
```

한 심볼 실패가 다른 심볼 또는 기존 active scenario를 삭제하지 않는다.

### 3.4.3 Watch/Entry cycle

```text
04 active scenario
  → 01 required fresh facts
  → 05 trigger/invalidation transition
  → immutable EntryIntent
  → claim-time authority/portfolio/slot revalidation
  → 06 risk approval
  → durable effect preparation
  → 07 paper fill/protection
  → immutable execution/learning events
```

재실행돼도 같은 scenario revision과 trigger event에서 신규 effect가 중복 생성되지 않는다.

### 3.4.4 Manage cycle

```text
coherent position + market + scenario context
  → 08 situation/evidence evaluation
  → exactly one HOLD/ADD/REDUCE/EXIT intent
  → ADD이면 06 blended-risk reapproval
  → 07 durable effect
  → protection no-retreat verification
  → decision/effect/learning journal
```

RS 후보 변경은 열린 포지션을 강제 청산하지 않는다. 신규 위험 증가만 현재 slot lease를 요구한다.

### 3.4.5 Degraded operation

```text
data stale/partial
  → NEW/ADD 금지
  → PROTECT/REDUCE/RECONCILE 유지
  → explicit reason과 recovery condition 기록
  → 새 coherent revision 확인 후에만 권한 복원
```

broker/effect 상태가 unknown이면 동일 주문을 추정 재전송하지 않고 reconcile이 terminal truth를 결정한다.

### 3.4.6 Shutdown

```text
1. operator stop이면 RunGrant revoke/complete + ShutdownIntent 기록
2. NEW/ADD capability durable 제거
3. 신규 scan/watch/fire/entry producer 중단
4. in-flight effect를 terminal 또는 typed pending/unknown으로 journal
5. 보호·감축·reconcile final bounded cycle
6. queue drain + executor quiescence proof
7. ShutdownProof seal(CLEAN/RECOVERY_REQUIRED/FORCED_UNCLEAN)
8. stores flush/close
9. durable owner lease와 process flock release
10. STOPPED 공시 + explicit graceful-shutdown notification
```

## 3.5 검증 기준

### 구조

- runtime kernel이 strategy/risk/manage 계산 함수를 구현하지 않는다.
- use case가 typed port를 조립하되 도메인 수식을 복제하지 않는다.
- 하위 도메인 패키지가 `auto_trade.app`을 import하지 않는다.
- WS, admin, Telegram에서 submit/effect prepare로 가는 호출경로가 없다.
- mainnet signed-order adapter/config/type이 존재하지 않는다.

### 결정론·원자성

- 동일 `CycleContext` 재실행은 같은 decision identity를 만든다.
- effect prepare 후 crash를 재현해도 restart reconcile이 중복 fill을 만들지 않는다.
- claim-time runtime/kill/portfolio/bracket/health/reservation/slot/position revision 중 필요한 값이 바뀌면
  신규 위험 effect가 재승인되거나 거부된다.
- stale `position_revision` 또는 `protection_revision`의 보호 교체·supersede command가 store CAS에서 거부된다.
- replacement arm 이후 old leg supersede 사이 crash를 주입해도 position coverage가 0이 되지 않는다.
- journal 원본에서 projection을 재생하면 digest가 일치한다.
- projection replay는 full versioned event/correction payload만 소비하며 현재 market·strategy·risk code로 과거
  terminal truth를 재판정하지 않는다.
- `ReadPortfolioSnapshot` 실행 전후 durable table digest가 같고 `AdvancePortfolioCheckpoint`만 account revision을
  증가시킨다.
- execution baseline 이후 full event journal에서 ExecutionOrderState·position·paper account projection을 재생하면
  proven checkpoint digest와 일치한다.
- 같은 execution command의 멱등 replay는 aggregate revision을 증가시키거나 fill을 중복 적용하지 않는다.
- account/position/effect/authority/fence token CAS 실패마다 effect-family별 typed rewind가 선택되고 blind retry가
  존재하지 않는다.
- reverse terminal command에 read 사이 crash/concurrency를 주입해도 단일 transaction proof 없이 permission이
  열리지 않는다.

### 실패·복구

- scan worker 실패 중 manage/reconcile 생존을 검증한다.
- task가 살아 있어도 progress watermark 정체·deadline miss가 임계를 넘으면 typed failure fact가 발행된다.
- worker failure fact는 scope에 맞는 capability만 축소하고 worker가 kill authority를 직접 변경하지 않는다.
- `LATEST_WINS`는 coalesce되고 `DURABLE_EVERY_ITEM`은 재시작 후 durable pending 전건을 다시 찾는다.
- P0/P1 보호·reconcile 작업이 P3 신규위험 backlog에 밀리지 않으며 P4도 bounded age 안에 진행한다.
- worker crash budget 초과 시 allowed actions가 축소되고 proof-based VERIFYING 전에는 복원되지 않는다.
- SQLite lock 초과가 silent loss가 아니라 health와 durable pending 상태로 남는다.
- manage decision commit 직후 publisher crash를 주입해도 READY publication이 재시작 후 멱등 발행된다.
- learning/attribution DB write 실패 중에도 이미 승인된 보호·감축 execution transaction은 지연되지 않고
  completeness gap과 capture-grade 저하가 남는다.
- critical worker가 `GIVEN_UP`이면 RuntimeController가 fatal event를 받아 신규위험 차단·cleanup·non-zero exit하며
  PID만 살아 있는 zombie로 남지 않는다.
- singleton acquire·store open·reconcile·worker start 각 지점의 SIGTERM 주입이 동일 startup cleanup을 통과한다.
- async tick cancellation 뒤 executor command를 지연시켜도 quiescence proof 전 owner lease가 release되지 않는다.
- 전체 shutdown deadline 초과는 `CLEAN`이 아니라 `FORCED_UNCLEAN`으로 남고 다음 boot는 recovery-only다.
- shutdown deadline을 넘는 worker가 있어도 무한 대기하지 않는다.
- 현재 코드 digest와 다른 PID의 DB를 현재 성과로 표시하지 않는다.

### 운영 증거

- health proof에 code/config/schema identity가 존재한다.
- immutable `BootManifest`와 mutable runtime proof가 digest로 연결된다.
- grant revoke/expiry 뒤 watchdog이 process를 재기동하지 않고 operator restart는 새 attempt/boot/segment identity를
  발급한다.
- 같은 RunGrant 아래 process가 반복 crash해도 cross-process restart ledger가 초기화되지 않는다.
- stale lock-file PID나 PID reuse만으로 singleton 보유·부재를 판정하지 않고 actual flock과 process-start identity를
  검증한다.
- scan observation만 진행되고 manage/kill worker가 `GIVEN_UP`인 상태를 RuntimePulse/HealthProof가 정상으로
  표시하지 않는다.
- UNKNOWN effect/open position을 가진 crash는 normal trading으로 바로 재개되지 않고 recovery-only reconcile을
  거쳐 proof 뒤에만 capability가 복원된다.
- 외부 watchdog이 supervisor와 다른 failure domain에서 stale process를 판정한다.
- one-shot과 장기 run이 동일한 production composition을 사용한다.
- `BuildCurrency=OUTDATED` 이후 데이터와 서로 다른 segment identity의 PnL이 promotion 성과에 섞이지 않는다.
- diagnostic-grade와 promotion-grade 실행을 조회·집계 단계에서 구분할 수 있다.
- active segment는 `PROMOTION_ELIGIBLE`로 조회되지 않고 seal+integrity verification 뒤에만 승격된다.
- 사후 proof failure는 immutable validity event로 quarantine되며 raw evidence를 수정·삭제하지 않는다.
- evidence abort만 발생한 경우 runtime 보호·감축·reconcile이 자동 차단되지 않는다.
- `09_learn`의 `Campaign/TrialRecord`와 runtime `EvidenceRun/Segment` identity가 혼용되지 않는다.
- decision→effect→fill→position→manage→outcome이 같은 run/segment/boot identity로 join된다.
- 손실·표본 부족은 SEALED FAIL/INCONCLUSIVE로 남고 무결성 `INVALID`로 위장되지 않는다.

### 3.5.12 D00-12 — 00→01~10 Layer Obligation Contract

00_app은 하위 계층의 도메인 판단을 대신하지 않는다. 대신 모든 계층이 단일 주문 경로 안에서 같은 형식의
책임 계약을 갖도록 강제한다. 이 계약은 공통 `BaseLayer`나 범용 실행 프레임워크를 새로 만드는 설계가 아니다.
계층별 typed contract, import architecture test, failure propagation, PIT/replay test와 완료 증거를 같은 기준으로
검토하기 위한 설계·검증 매트릭스다.

모든 계층 계약은 다음 일곱 항목을 반드시 선언한다.

```text
1. Input Authority       어떤 시점·revision·identity의 입력만 신뢰하는가
2. Typed Output          다음 계층에 어떤 불변 객체를 전달하는가
3. Mutation Ownership    어떤 aggregate·journal·projection을 변경할 수 있는가
4. Forbidden Authority   어떤 판단·effect·raw persistence를 절대 소유하지 않는가
5. Failure Contract      어떤 typed fact를 발행하고 어느 dependency scope가 영향을 받는가
6. PIT / Replay Contract 어떤 knowledge cutoff와 replay fidelity를 보장하는가
7. Acceptance Proof      어떤 실행 가능한 테스트·replay·fault injection으로 완료를 증명하는가
```

#### D00-12A — 계층별 의무 매트릭스

| 계층 | Input Authority → Typed Output | 허용 mutation | 금지 책임 | 실패·PIT·replay | Acceptance Proof |
|---|---|---|---|---|---|
| `01_observe` | allowlisted public source·exchange clock·typed freshness policy → `ObservationFrame`·`SymbolSnapshot`·`DataHealth` | raw/normalized observation append와 소유 projection | 방향·전략·레벨·risk·capability·effect 판단 | `observed_at/received_at/available_at`, sequence gap·unknown time fail-closed, prefix replay | 미래 field·미종료 candle 0, gap 재현, raw→normalized provenance, signed/order capability 0 |
| `02_levels` | **approved target:** pinned 01 analysis/publication refs + generated producer manifest/minimal slices → committed `CanonicalStructureCatalog` + typed relation/query + named major publication. **current transitional seam:** `SymbolSnapshot+LevelConfig → LevelBook` | 결정론적 candidate/lineage/catalog append와 relation/query/projection publication | collector 호출, 방향 verdict, 진입·SL·TP·scenario 결정, raw candidate 직접 소비 | exact root/derived-stage closure, immutable PIT boundary, same input/recipe byte-stable, transition CAS | conservation, prefix N/N+1, stable semantic identity, producer/consumer closure, merge/query fault injection |
| `03_strategy` | 01 facts + 02 committed book/relation/query refs + pinned weapon manifest → `StrategyOpinion(CANDIDATE|ABSTAIN)` | strategy evidence append만; detector 판단 자체는 pure | raw fetch, raw level candidate/family union, geometry 확정, quantity, risk, order, manage, runtime authority | evidence availability 보존, detector failure는 scoped fact, same-frame replay | weapon↔blueprint boot 완전성, generated query binding, 금지 field/import, opinion parity |
| `04_scenario` | opinion + committed 02 book/relation/query refs + snapshot + blueprint manifest + advisory feasibility/edge → `ScenarioCandidate|ScenarioRejection`·`ArbitrationDecision` | Scenario aggregate materialize/revision | raw LevelBook partition traversal, 실제 reservation, portfolio/account, order/fill mutation | full structure revision/content/state/query/band ref 고정, current revalidation proof 분리, canonical digest no-op, command CAS | geometry/long-short/property, unknown blueprint fail-closed, byte replay, actual-used-anchor/query proof, risk/order field 0 |
| `05_entry` | selected Scenario + current observation + `LegRuntime` → `EntryEvent`와 quantity-free `EntryIntent` | ScenarioStore의 `ApplyLegEvent+PublishIntent` atomic command | size·leverage·risk approval·effect·07 직접 호출·capability 결정 | invalidation 우선, same event id no-op, leg CAS+intent 원자성 | legal transition 전수, CAS conflict, append failure 시 publish 0, 05→07 direct import 0 |
| `06_risk` | quantity-free intent + current portfolio/limits/bracket/health/kill/calibration identity → `RiskApproval|RiskDenial`·`EffectClaimRequirements` | risk 계산과 `PrepareRiskEffect` command 요청 | execution·position·account·protection 직접 mutation, caller의 stale context 신뢰 | analysis PIT, claim 시 store transaction이 current authority 재관찰, typed rewind | min-combine/hard-cap, concurrent reservation once, ABA/stale deny, action-family allow matrix |
| `07_execute` | approved effect + claim requirements + current transaction truth + paper execution facts → versioned execution/protection events·outcome | execution command facade만 journal·operational state·account·projection 원자 mutation | sizing·strategy·manage policy·runtime authority·reconcile orchestration | full event와 state/account/projection 원자 반영, UNKNOWN은 reconcile 입력, baseline replay | crash-boundary parity, duplicate/out-of-order property, projection rebuild, protection coverage, 주문/서명 0 |
| `08_manage` | PIT `ManageAnalysisSnapshot` + position/protection/pending-effect refs + policy identity → exactly-one `ManageDecision`·typed ManageIntent | decision journal과 transactional publication 요청 | broker/effect/account mutation, capability 변경, reverse direct-open, ADD 우회 | analysis cutoff 고정, effect 직전 current revision 재검증, decision replay와 terminal reconcile 분리 | 21상황·exactly-one action, suppressed evidence, pending restart, no broker import, semantic replay |
| `09_learn` | immutable journals + projection manifest/completeness + PIT dataset + frozen campaign spec → attribution·metrics·trial·promotion proposal | learning journal/projection/proposal | 당일 decision/risk/order-path import, runtime config/roster 직접 활성화 | `available_at <= decision_at`, correction chain, inclusion/exclusion conservation, replay 종류 분리 | leakage fixture, semantic replay, account/fill conservation, one-use holdout, direct activation rejection |
| `10_infra` | 00이 정의한 typed command/health/clock/store port → atomic outcome·durable fact·projection manifest | transaction·lease·WAL·endpoint·process·health sensing 메커니즘 | worker/runtime 정책, capability reducer, startup/reconcile 순서, 도메인 판단 | command atomicity/idempotency/revision/fence, bounded busy, network-in-transaction 금지 | writer uniqueness, statement fault injection, lease contention, endpoint scan, recovery proof |

#### D00-12B — 전 계층 단일 위험 증가 경로

**D00-12B01 — single new-risk path.** 신규 위험은 다음 경로 외에는 생성할 수 없다.

```text
01 Observation
  → 02 LevelBook
  → 03 StrategyOpinion
  → 04 Scenario
  → 05 EntryIntent
  → 06 RiskApproval + Reservation
  → 07 Claimed Effect + Paper Fill
  → 08 ManageDecision
  → 09 Attribution / Learning
```

**D00-12B02 — ADD reapproval path.** ADD 역시 별도 지름길을 만들지 않는다.

```text
08 AddIntent
  → 06 blended-risk 재승인
  → 07 Effect
```

**D00-12B03 — protect/reduce claim truth.** 보호·감축 효과는 현재 position·protection·owner fence를 claim
transaction에서 재검증한 뒤 07 command로만 실행한다.

**D00-12B04 — external-control non-bypass.** CLI·대시보드·Telegram·LLM은 projection을 읽거나 승인된 control
command를 제출할 뿐 이 경로를 우회할 수 없다.

#### D00-12C — 충돌 경계 교정

1. **D00-12C01 — 04 capacity** — 04는 후보별 예상 위험·capacity requirement와 selection만 산출한다. 실제 portfolio/group
   reservation mutation은 06 승인에 바인딩된 main-DB `PrepareRiskEffect` command만 수행한다.
2. **D00-12C02 — 05 runtime authority** — 05는 `EntryDeferred`·`EntryInvalidated`·failure fact를 출력할 수 있지만
   `HALT_NEW`를 결정하지 않는다. capability 변경은 00 reducer만 수행한다.
3. **D00-12C03 — submission state** — ScenarioStore는 leg CAS와 READY intent 발행까지 소유한다. `PREPARED/CLAIMED/
   SUBMITTING/APPLIED/UNKNOWN`은 07 Effect aggregate만 소유한다.
4. **D00-12C04 — reconcile** — Boot/Runtime Reconcile의 순서·권한·실패 방향은 00 application use case가 소유한다. 07은
   terminal-truth resolver, projection repair command와 공용 protection effect applier만 제공한다.
5. **D00-12C05 — infra boundary** — 10은 process/lease/store/clock/health/endpoint adapter를 구현한다. startup·worker lifecycle·
   RuntimeDecision·recovery directive·shutdown·watchdog 재기동 정책은 00이 소유한다.

#### D00-12D — 공통 FailureFact와 authority 경계

**D00-12D01 — typed failure fact.** 모든 계층은 예외 문자열이나 자체 kill/capability 변경 대신 다음 공통 의미를
가진 typed fact를 발행한다.

```text
LayerFailureFact
  fact_id
  producer_layer
  producer_component
  failure_code
  fact_scope
  dependency_keys
  evidence_refs
  first_seen_at
  last_seen_at
  retry_class
  severity_class
```

**D00-12D02 — no downstream capability authority.** 하위 계층은 `affected_capabilities`를 권위 필드로 결정하지
않는다. `dependency_keys`와 scope를 사실로 제출하면
00의 dependency resolver가 이를 `RuntimeConstraint`로 해석하고, 단일 reducer가 capability와 directive를
산출한다.

**D00-12D03 — single reduction chain.**

```text
LayerFailureFact
  → Dependency Resolver
  → RuntimeConstraint
  → RuntimeDecision
  → allowed_capabilities + required_directives
```

#### D00-12E — Replay 용어와 완료 등급

`replay`라는 단어로 서로 다른 검증을 뭉뚱그리지 않는다.

| ID | 등급 | 의미 | 완료 조건 |
|---|---|---|---|
| D00-12E01 | `CODEC_REPLAY` | 저장된 event/decision을 같은 typed object로 복원 | schema/version/digest parity |
| D00-12E02 | `STATE_REPLAY` | full event와 baseline에서 operational projection 재구축 | checkpoint digest parity와 correction 적용 |
| D00-12E03 | `SEMANTIC_REPLAY` | 당시 PIT context와 당시 policy code로 domain decision 재실행 | same decision identity·byte-stable output·lookahead 0 |
| D00-12E04 | `COUNTERFACTUAL_REPLAY` | 명시한 정책 요소만 바꿔 가상 결과 비교 | intervention 외 입력·code·cost identity 고정 |

**D00-12E05 — no grade promotion.** `DecisionContextSnapshot`이 완결되지 않은 계층은 codec replay 성공을 semantic
replay 완료로 보고하지 않는다.

**D00-12E06 — counterfactual proposal-only.** counterfactual 결과는 learning proposal의 증거일 뿐 실시간 config나
roster를 직접 변경하지 않는다.

#### D00-12F — 00 구조 종료 조건과 하위 OPEN의 소유권

D00-08C의 soak·rotation·health threshold, D00-09F의 cadence/timeout, D00-11H의 pulse/shutdown/restart 수치는
D00-08B 측정 프로토콜로 결정할 운영 manifest 값이다. 이 값들이 아직 OPEN인 사실은 00의 구조 경계를 다시
여는 이유가 아니다.

```text
00 구조 토론 완료
  = layer authority
  + use-case/effect boundary
  + runtime decision
  + identity/evidence
  + mutation ownership
  + worker/recovery/shutdown
  + 01~10 obligation contract

하위 토론에서 계속 구체화
  = layer별 schema 세부 필드
  + 알고리즘
  + worker cadence/timeout
  + 실측 threshold
  + acceptance fixture
```

00 이후 각 계층은 `현행 → 현행 문제점 → 개선 방향 → 완료 시 작동 방식 → 결정표` 순서로 토론한다. 하위
토론에서 새로운 구조 문제가 발견되면 해당 계층 계약을 보완하되, 이미 확정한 단일 authority와 단일 effect
경로를 조용히 우회하거나 평행 경로를 신설하지 않는다.

## 3.6 00_app 토론 결정표

| ID | 안건 | Codex 권고 | 상태 |
|---|---|---|---|
| D00-01 | 00의 정의 | Runtime Kernel + Application Use Cases | DECIDED |
| D00-02 | “비즈니스 로직 0” 문구 | “도메인 판단 로직 0”; application coordination은 00 소유 | DECIDED |
| D00-03 | runtime phase 결정 | capability 판정과 멱등 directive를 분리한 coherent 단일 reducer | DECIDED |
| D00-04 | tick coherence | CycleEnvelope·typed snapshot·claim requirements·transaction-local observation 분리 | DECIDED |
| D00-05 | DB writer 경합 | aggregate별 단일 mutation authority + replayable projection | DECIDED |
| D00-06 | 운영 identity | immutable `BootManifest` + runtime proof + trading authority를 분리 발행 | DECIDED |
| D00-07 | 거대 pipeline 분해 | use-case/effect 책임 경계와 목표 패키지·점진적 이동 순서 확정 | DECIDED |
| D00-08 | 장기 paper runtime 정책 | evidence lifecycle과 수치 결정 프로토콜 확정; 실제 manifest 값만 D00-08C | DECIDED/OPEN |
| D00-09 | worker scheduling·failure | fact-driven health·scoped dependency·work class·effect priority 확정; 수치만 OPEN | DECIDED/OPEN |
| D00-10 | DB authority·journal·projection | command transaction ownership·full event baseline·typed CAS rewind 확정 | DECIDED |
| D00-11 | shutdown·watchdog·health proof | RunGrant·fatal propagation·quiescence·3종 proof·recovery-only restart 확정 | DECIDED/OPEN |
| D00-12 | 01~10 계층 의무 계약 | 7칸 obligation matrix·단일 위험증가 경로·FailureFact·4종 replay 등급 | DECIDED |

---

# 4. 이후 토론 순서

00_app의 구조 토론은 D00-12 승인으로 닫혔다. D00-08C·09F·11H의 실제 운영 수치는 측정 후 각 manifest에
확정하며, 구조 재논의 항목으로 취급하지 않는다.

## 4.1 Codex 계층 설계 문서 지도

이 문서는 전역 철학·공통 불변식·00_app·계층 간 obligation contract를 소유한다. 01부터의 상세 토론은 각
계층 디렉터리의 `CODEX_DESIGN.md`에 이어간다. 계층별 Codex 문서는 비교·토론 설계안이며, 현재 프로젝트의
공식 구현 권위인 `Goal.md`·`plan.md`·`research.md`를 자동으로 대체하지 않는다. 승인되고 실코드와 대조된
결정만 해당 계층의 공식 문서에 흡수한다.

| 계층 | Codex 상세 설계 | 상태 |
|---|---|---|
| `00_app` | 이 문서 §3 | STRUCTURE DECIDED |
| `01_observe` | [`01_observe/CODEX_DESIGN.md`](01_observe/CODEX_DESIGN.md) | DESIGN DECIDED — D01-01~09; implementation evidence OPEN |
| `02_levels` | [`02_levels/CODEX_DESIGN.md`](02_levels/CODEX_DESIGN.md) | DESIGN DECIDED — D02-01~09; implementation evidence OPEN |
| `03_strategy` | [`03_strategy/CODEX_DESIGN.md`](03_strategy/CODEX_DESIGN.md) | ACTIVE — D03-01 IN DESIGN |
| `04_scenario` | `04_scenario/CODEX_DESIGN.md` | NOT CREATED |
| `05_entry` | `05_entry/CODEX_DESIGN.md` | NOT CREATED |
| `06_risk` | `06_risk/CODEX_DESIGN.md` | NOT CREATED |
| `07_execute` | `07_execute/CODEX_DESIGN.md` | NOT CREATED |
| `08_manage` | `08_manage/CODEX_DESIGN.md` | NOT CREATED |
| `09_learn` | `09_learn/CODEX_DESIGN.md` | NOT CREATED |
| `10_infra` | `10_infra/CODEX_DESIGN.md` | NOT CREATED |

`01_observe`와 `02_levels` 설계 토론은 각각 D01-01~09, D02-01~09 승인으로 닫혔다. 다음 계층 설계 cursor는
`03_strategy`다. 각 계층 문서는
아래 순서로 구체화한다.

1. 현행과 보존할 자산
2. 현행 문제점과 책임 누수
3. 개선 방향과 typed contract
4. 완료 시 end-to-end 작동 방식
5. acceptance proof와 결정표
