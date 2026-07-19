# Session 2026-07-19 — 슬라이스 42i-e: THESIS_DISQUALIFIER_FIRED P1 생산자

> 커밋: `a30e00f` · 검증: `tests/auto_trade` **1809 passed (EXIT=0)** · 검수: 자체 2-lens(safety+quant REFUTE) + grok 모델-독립 — 전 채널 **S0=0**, S1 전부 봉합

## [원인/목적]
무기 blueprint가 `ThesisPlan.disqualifiers`에 자기선언한 thesis-사망 어휘(31라벨/4계열)를 관리
tick이 실제 평가하는 엔진 부재 — P1 fact 생산자 0건이라 Goal §6 "loser는 사전 정의된 thesis
disqualifier로만 조기컷"이 종이 계약이었음. 착수 전 researcher 지형 조사로 스코프 확정:
**42i-e = P1 생산자(라벨→predicate registry)**, 조기컷 arming·귀인은 M9 이관(plan.md L213-214).

## [수정 내용]
- `manage/disqualifiers.py` 신설(순수 predicate registry): 평가 5라벨 — regime 2종
  (trend_regime_started · range_regime_ended) + positioning 3종(funding/lsr/crowd normalized,
  임계=선언 무기 RF4/RF6/RF3 진입게이트의 여집합 역산 — 0-A). 결측=abstain, 미등록/미평가
  =가시적 skip(`unknown_disqualifier:`/`unevaluable:` — fact 아님). 어휘 드리프트 잠금(31 정확).
- **unevaluable 26 정직 이관** — 구조/기하 14·볼륨 3·HTF-bias 3·헤어트리거 2 + **cost 4종**
  (quant 실증: 잔여 target=TP1 기준이라 razor 밴드에서 모든 winner를 FULL_EXIT 선점 — 구조적,
  임계 튜닝 해소 불가 → lead 승인 이관. 후속 전제=terminal/no-runner 신호 재수화).
- **만료 시나리오 manage join 갭 봉합**: `active_scenarios(include_scenario_ids=)` — 라이브
  포지션 보유 시나리오는 만료 후에도 manage join 노출. reap 보호와 동일 SSOT
  (`effect_store.open_position_scenario_ids()`) 재사용, 기본 None=기존 거동 byte-identical.
- 배선: manage_execution `_declared_disqualifiers`·`_valid_field_value`(VALID만) → service
  `run_manage_tick` keyword → hard+soft+disq concat 단일 resolve.

## [검수 → 봉합 이력]
| 채널 | finding | 처리 |
|---|---|---|
| quant(자체) | cost 4종 razor-밴드 winner 선점(구조적) | unevaluable 이관(lead 승인) |
| grok S1 | birth 결측/UNKNOWN에서 trend_regime_started P1 발화(soft는 침묵 — 비대칭) | birth resolvable일 때만 발화(기권 대칭) |
| grok S1 | range_regime_ended가 TRANSITION(회귀 가능 중간상태)에서 전량청산 | TREND 확정 resolve시에만 발화 |
| grok S1 | positioning normalized 단일틱 헤어트리거(crowd_z 바마다 진동) | 히스테리시스 factor 0.5 + min dwell 3bars 2중 가드(margin-of-safety, 정밀값=09 IC forward-tuning 다이얼 명시) |
| grok S3 | 경계 테스트 공백 | birth결측·TRANSITION·마진 경계·dwell·STALE e2e 전수 잠금 |

## [영향 범위]
V3 manage/app/infra + tests/auto_trade만. join 확장은 watch lane 무영향(기본 None 동치 —
grok 반증 실패 확인). P1 격자 불변식(conviction 완화 불가·STRUCTURAL 동시발화 suppressed 보존)
전 채널 성립 확인.

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **1809 passed, EXIT=0**
(42i-d 기준 1781 → +28).

## [남은 위험 요소 / 후속 배정]
- **grok S2 2건 → 후속 슬라이스 배정**: ①paper-tiger 가시성(26 unevaluable-only 무기는 M9
  저널에 skip 흔적 0 — 사후 "왜 안 잘랐나" 귀속 불가) ②unevaluable 26 = 죽은 thesis 방치 경로
  (구조 라벨 앵커 재수화가 전제) — 둘 다 M9/후속 슬라이스 소관으로 08 plan에 기록.
- **positioning 임계 ↔ manifest latent coupling(§3-J)**: 임계가 sole-declarer(RF4/RF6/RF3)
  진입게이트 전제 — 09-IC가 진입 파라미터만 재조정하면 desync 가능. config↔manifest 드리프트-락
  권장(후속).
- 새 무기가 normalized 라벨만 선언하고 extreme 게이트 없이 진입하면 tick-1 발화 가능(현재
  sole-declarer라 미발생) — drift-lock은 멤버십만 검사. 후속 강화 대상.
