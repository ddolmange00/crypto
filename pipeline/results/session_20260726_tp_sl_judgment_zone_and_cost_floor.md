# 2026-07-26 — TP/SL 판단구역 + 구조 목표 비용 하한 인계 완료

## 결론

**완료.** TP/SL 구조 좌표를 즉시 주문 명령이 아닌 관리 판단 개시 사실로 전환했다. 좌표만 닿으면
P4 `HOLD`, 기존 P3 signal/structure가 부분익절, 기존 P5 확인형 ladder/pyramid가 ADD를 조립한다.
P0/P1·resting SL·liquidation·kill은 그대로 우선하며 모든 mutation은 기존 08→06/07 경로만 사용한다.

동시에 중단된 dirty diff에서 발견된 구조 목표 비용 하한의 runtime/durable 우회를 근본 봉합했다.
최종 전체 `tests/auto_trade`는 **3,515 passed**다. 최초 두 read-only REFUTE 뒤 69-path 경계감사에서
expired READY ADD reservation lifecycle S1을 추가 발견했고, 원자 release로 봉합한 뒤 재감사에서 해소를 확인했다.
코드·테스트 변경은 검증 완료 상태 그대로 `44a0c7e5`에 보존했다.

## 구현된 계약

### 1. 구조 좌표는 판단 사실

- `manage/zone_facts.py`: LONG/SHORT 대칭 `TARGET_ZONE_REACHED` / `INVALIDATION_ZONE_APPROACHED`.
- `manage/priority.py`: 두 사실 모두 P4 `HOLD`; P0/P1/P3 우선순위 불변.
- `app/manage_execution.py`: `ExitPolicy.structural_ceiling`과
  `InvalidationSpec(boundary, noise_buffer)`의 진입측 좌표를 `PositionSnapshot`에 조립.
- `manage/service.py`: 기존 facts/resolver/augmentation에 합류. 별도 broker/전략별 주문경로 없음.
- `exit_policy=None`: 기존 `TP1_REACHED -> PARTIAL_EXIT` 보존.

### 2. 구조 목표 비용 하한 단일 정책

- `scenario/geometry_primitives/structural_target.py`: runtime 왕복 fee와 기존
  `max_entry_cost_r`에서 최소 목표/ladder reward를 도출.
- bootstrap에서 한 번 해석한 동일 정책을 scan/materializer/18개 active blueprint,
  `LadderConfig`, `PayoffConfig`, `RiskLimits`에 전달.
- 후보가 가까운 무효 목표를 만나면 다음 유효 구조를 결정적으로 선택하고, 없으면 기존 typed
  materialization 거부/유예를 사용한다. targetless는 합법이다.
- materializer가 정책 두 scalar를 `input_digest`·`scenario_id`·`thesis_id`에 결합해 runtime 정책이
  다른 후보가 SQLite `INSERT OR IGNORE`에서 충돌하지 않는다.
- ENTRY와 ADD는 06뿐 아니라 실제 public-book fill 직전에도 고정 target과 ladder 실익을 현재 fee,
  execution tail, 실제 fill price로 재검증한다.
- 과거 active ladder도 birth LEG1 edge와 현재 실제 평단의 보수값(LONG=min, SHORT=max)으로 재가격해
  현재 정책을 우회하지 못한다.

### 3. durable precommit / retry

- `resume_entry_or_abandon`은 하나의 transaction에서 outbox+approval `DENIED`, reservation
  `RELEASED`, deny telemetry를 기록한다.
- kill/kill epoch → reservation 상태 → expiry 누락/만료 → fill economics 순으로 판정한다.
- fresh/resumed ENTRY·ADD 모두 실제 book `received_at`에서 예약 만료를 확인한다. periodic reaper가
  먼저 실행됐다는 가정은 없다.
- 모든 ADD fill 직전 durable 부모의 존재·position version·protection debt·현재 stop·band/실체결가
  stop 교차를 재검증한다. 6축(gone/version/debt/missing-stop/band-cross/fill-cross)을 영구 회귀로 잠갔다.
- 논리 rung ID와 물리 execution attempt ID를 분리했다. `DENIED + PREPARED + zero-fill`, 또는
  `expired READY + PREPARED + zero-fill`의 예약을 같은 `BEGIN IMMEDIATE`에서 `RELEASED`로 전이한 경우만
  `:attempt-N`으로 전진한다. live READY/CLAIMED/filled attempt는 같은 ID를 유지하고, rung은 양수 fill만 소비한다.

## 검수 finding 처리

| 최초 판정 | finding | 최종 처분 |
|---|---|---|
| S0 | fill 거부 telemetry를 tick 시작시각으로 backdate할 수 있음 | 실제 book `accepted_at`으로 통일, 회귀 PASS |
| S1 | actual fill이 target fee floor를 다시 깰 수 있음 | ENTRY/ADD precommit 재가격, 원장 무변경 회귀 PASS |
| S1 | reaper 전 예약 만료 fill 가능 | store expiry authority + fresh/resume 공통 gate, PASS |
| S2 | DENIED ADD가 미소비 rung을 영구 정체 | logical rung / physical attempt 분리, retry-fill 1회 소비 PASS |
| S1 | runtime fee 변경이 candidate identity에 미반영 | 중앙 policy-bound digest, 저fee 2-leg/고fee 1-leg ID 분리 PASS |
| S1 | birth edge만 보면 actual 평균을 악화하는 ADD 허용 | actual average 보수 baseline, LONG/SHORT 계약 PASS |
| S1 | crash-resume이 강화된 stop·부모 상태·부분 protection debt를 우회 | 부모 prefill 재검증 + 6축 crash 회귀 PASS |
| S1 | expired READY가 old `RESERVED` cap을 남긴 채 새 ADD attempt를 발급 | resolver의 원자 `RESERVED→RELEASED→attempt-N`, 동시 2-worker 동일 ID·active reservation 0·retry 허용 재검증 PASS |
| 반증 | P4가 P5를 구조적으로 막아 ADD가 0이라는 가설 | augmentation lane이 공존하므로 rejected; zone+confirmed ADD PASS |

최종 safety/quant/boundary read-only REFUTE의 보완 후 판정은 **accepted S0~S2 없음**. `INVALIDATION_ZONE_APPROACHED`와 별도
확인된 P5 ADD의 공존은 의도된 계약이며 06/P0/P1을 우회하지 않는다. 성과 우월성은 이번 구조 테스트의
주장이 아니며 Stage 2 실데이터 검증 대상이다.

로컬 `/indie-review`(deepseek-r1:7b)는 세 차례 결과 본문 없이 대기했고 마지막 실행도 응답 헤더 뒤
장시간 정지되어 중단했다. 따라서 **성공한 모델-독립 검수로 계산하지 않았다**. 대신 서로 다른 범위의
read-only `safety_contract_audit`와 `git_history_audit`가 실제 S0/S1/S2를 반복 발견했고, 각 보완 후
최종 accepted 0을 재확인했다.

## 실행 검증

```text
python3 -m pytest tests/auto_trade
3515 passed in 41.76s

python3 scripts/diagnostics/safety_invariant_check.py
safety invariant check: PASS

python3 -m compileall -q 00_auto_trade/src/auto_trade
PASS

PYTHONPATH=00_auto_trade/src python3 -c "import auto_trade.app.bootstrap; import auto_trade.manage.zone_facts; import auto_trade.scenario.geometry_primitives.structural_target"
cold-imports: PASS

git diff --check
PASS
```

추가 집중 검증: scenario/manage/risk/ENTRY/ADD/composition/bootstrap/effect-store 묶음 PASS, weapon
assembly **18 total / 18 active**, active blueprint target-policy 누락 0. 신규 영구 회귀는 crash-resume 부모
6축, SHORT 실제-fill STOP/target/ladder 3축, resolver의 live·expired·missing-expiry READY/CLAIMED/FILLED
상태표, 동시 2-worker 동일 attempt와 active-cap 0, release 뒤 동일 cap prepare 성공을 포함한다.

## 원 69-path 최종 경계감사

- 시작 인벤토리: tracked modified 64 + untracked 5 = 69. source 40 / tests 23 / planning docs 5 /
  session evidence 1. 상위 `PHASE.md`의 stale current-suite도 같은 SSOT 정리로 갱신해 최종 변경 경계는
  tracked 65 + untracked 5 = **70**이다. binary·generated·DB·log·mode change·secret·범위 밖 파일 없음.
- untracked 5개(`zone_facts.py`, `structural_target.py`, 대응 테스트 2개, 이 세션 결과)는 모두 동일 변경셋에
  포함한다.
- accepted finding: S0 0, S1 1(expired READY stale reservation cap), S2 문서 SSOT drift. S1은 위 원자
  전이와 상태표·동시 회귀로 해소했고, PHASE/PLAN/layer plan/CHECKLIST의 현재 snapshot을 3515로 동기화했다.
- rejected stale-comment finding: `StructuralTargetPolicy` 설명과 default-identity 테스트는 이미 runtime
  bootstrap 주입과 직접조립 default를 분리해 서술하므로 현 코드와 모순되지 않는다.

## 역할·경계

- lead/Codex: Claude 중단 상태 복원, 계약·TDD 구현, 통합·최종 검증.
- `safety_contract_audit`: kill/expiry/lookahead/protection/zone 우선순위 REFUTE.
- `git_history_audit`: runtime policy identity·actual-average·crash-resume 독립 REFUTE.
- 외부 조사: Gârleanu–Pedersen, Leung–Zhang, NautilusTrader, QuantConnect를 구조 참고로 사용;
  로컬 코드와 공식 경계가 최종 권위.

**운영 경계:** 봇 시작·재시작 없음. 운영 DB write 없음. `.env` 변경 없음. mainnet/private endpoint·주문·
서명 없음. 로컬 코드·테스트 `44a0c7e5`, 문서 SSOT `139ff938`을 생성해 local `main`으로 fast-forward
통합했다. push 없음. 실행된 DB write는 pytest 임시 디렉터리 안의 테스트 DB뿐이다.
