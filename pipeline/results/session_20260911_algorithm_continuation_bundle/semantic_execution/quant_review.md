# 실행 선언 최초 철회 — quant/PIT/persistence REFUTE

2026-09-11 · source read-only · Astra 맥락 독립 검수(모델 독립 검수 아님).

**검수한 ScenarioStore 구현에서 추가로 확인된 미해결 S0/S1은 없다.** 이는 저장소의 최초 철회·물리 시계·원본·intent CAS 계약에 한정된다. Archimedes가 별도로 발견한 accepted maker의 durable-accept→NEW 재시작/예약 해제 및 손상 기록 처리 문제는 이 결론에 포함하지 않는다. lead가 수정 중인 앱 전체 경로나 전체 엔진의 통과를 선언하지 않는다.

채택 계약은 [Noether 설계 검수](../semantic_execution_design_refute.md)와 `04_scenario/plan.md`의 **원 episode별 최초 철회 1건**이다. 예전 새 intent token/counter 제안은 검수 기준으로 사용하지 않았다. ScenarioStore 작성자와 별도로 현재 소스·테스트를 읽고, 봉인된 S11 소스를 실제로 실행해 인과 반례를 비교했다. 소스·테스트·계획·운영 DB는 편집하지 않았고 추가 에이전트도 소환하지 않았다.

## 실제 실행과 범위

```powershell
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/run_checks.py quant_review_store tests/auto_trade/infra/test_scenario_store.py
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/quant_review_probe.py
```

- 독립 재실행한 저장소 회귀: **193 passed, errors/failures/skips 0**. [검증 JSON](quant_review_store/verification.json), [JUnit](quant_review_store/junit.xml), [로그](quant_review_store/pytest.log). 663개 소스/테스트/소비자 파일 전후 해시 동일. 작성자의 `240 passed`에는 별도 entry-evidence 파일이 포함되므로 두 수치를 더하지 않는다.
- 독립 프로브: **10개 그룹 모두 기능 assertion 통과**. 하나의 그룹은 6가지 capture/version/geometry/label 벡터를 포함한다. 한 그룹은 봉인된 S11의 실제 stale intent 발행을 assertion 실패로 확인하므로 “현재 기능 테스트 10개”와 동일한 집계가 아니다. [최종 증거](quant_review_probe02.json), [실행 코드](quant_review_probe.py).
- 첫 실행은 기능 그룹 10개와 소스 663개 불변을 확인했지만, 95,676개 운영 파일 메타데이터 표본 중 15개가 검사 중 변해 **wrapper exit 1**이었다. [원본 출력](quant_review_probe_initial.json), [원본 코드](quant_review_probe_initial.py)를 보존했다. 운영 변경 원인은 미확인이다. probe의 SQLite 접속 56건은 모두 TEMP로 audit-hook 강제되었다. 동시 운영 파일의 불변을 주장하거나 운영 상태를 복원/수정하지 않았다.
- 후속 실행은 SQLite TEMP 강제에 더해 Python 파일 쓰기를 TEMP 또는 `quant_review*` 증거로 제한하고 socket connect/bind를 거절했다. **기능 그룹 10개 통과, audit 거절 0, 소스 663개 drift 0, exit 0**. 첫 실행에서 변했던 경로 중 당시 존재한 13개 메타데이터도 후속 구간에서는 동일했다. 이는 전체 운영 파일 불변 증명이 아니다. 유일한 Python 파일 쓰기는 최종 증거 JSON이다.

## 반증 결과

`P/`는 `00_auto_trade/src/auto_trade/`이다. 아래 행 번호는 하단 기준 source hash에서 읽었다.

| ID / 가설의 위험 | 판정 | 실제 근거와 한계 |
| --- | --- | --- |
| Q1 / S1: source clock을 잠금 전 또는 candidate.created_at으로 기록한다 | rejected | `P/infra/scenario_store.py:1407`, `:1714`. 실제 별도 SQLite writer가 첫 BEGIN IMMEDIATE를 막는 동안 fake clock을 12:10→12:11로 전진시켰다. source recorded는 12:11이고 reader는 source COMMIT 전 철회를 보지 못했다. `physical_two_fences`. |
| Q2 / S1: source COMMIT 직후 seal이 없어 과거 intent를 허용하거나 seal을 소급한다 | rejected | `:1742` 별도 write fence를 다른 writer로 막고 12:11→12:15로 전진시켰다. 중간에는 unsealed, seal은 12:15, 12:14:59.999999 집행은 clock_stale, 12:15는 semantic_stale였다. guard 읽기로 seal이 변하지 않았다. |
| Q3 / S1: 재시작이 recorded를 덮거나 미봉인을 옛 시각에 봉인한다 | rejected | `:1249`, `:1742`. 기록 12:10, 재시작 12:05는 원본/NULL seal 유지와 unsealed 거절. 다시 12:20에 열면 recorded 및 raw identity 그대로, visible만 12:20. 예상 seal-clock ValueError 경고가 출력되었다. |
| Q4 / S1: 미래 source가 철회 사실로 저장된다 | rejected | `:948`, `:1714`. proposed.created_at을 현재 clock보다 1µs 미래로 구성하자 recorded-clock 검증 실패; scenarios/legs/intents/evidence 및 withdrawal 모두 무변경. |
| Q5 / S1: 오래된 watch snapshot이 철회와 경합해 새 intent를 발행한다 | rejected (현재) / accepted (봉인 S11의 기존 결함) | `:1982`는 같은 BEGIN IMMEDIATE 안에서 guard를 CAS보다 먼저 호출한다. 별도 writer가 미봉인 철회를 아직 commit하지 않은 동안 intent writer를 시작하고 source를 commit했다. intent writer는 False, runtime/outbox 불변. 봉인 S11에서는 같은 API 호출이 True로 intent를 실제 발행했고 `withdrawn ENTRY CAS was committed` assertion이 실패했다. AttributeError/ImportError 반례가 아니다. |
| Q6 / S1: A→B→A·reaper·원 ID 재삽입으로 옛 권한이 살아난다 | rejected | `:1180` permanent table/immutable triggers, `:1408`, `:1683`. 최초 row 전 바이트 유지, 실제 reaper 삭제 뒤 원 A ID를 다시 넣어도 action guard는 stale. 자기 새 ID의 정상 episode는 허용했다. |
| Q7 / S2: 과거 capture·같은 blueprint 낮은 버전이 오철회하거나 다른 blueprint 낮은 숫자가 면제된다 | rejected | `:1697`. 동일 instant의 +09:00 capture 정정은 철회; 1µs 과거 offset capture는 제외; 같은 ID의 5→4 제외; 다른 blueprint ID의 5→1은 철회. 다른 ID의 버전 숫자를 비교하지 않는다. |
| Q8 / S2: 관측/label 재정렬 또는 다른 geometry가 철회를 만든다 | rejected | `:440`, `:514`, `:1705`. labels 순서/중복 변경은 의미 동일, geometry drift는 별개 거래로 처리되어 withdrawal 0. 193개 회귀의 관측 frame/prose/clock 벡터도 통과했다. |
| Q9 / S1: 원 JSON을 정규화해 다시 저장하거나 unreadable sibling으로 가짜 근거를 만든다 | rejected | `:925`, `:1487`, `:1510`, `:1678`. legacy optional keys를 빼고 공백/개행을 넣은 raw JSON을 그대로 보존하며 별도 SHA256과 두 digest를 검증했다. duplicate blueprint_version 키를 넣은 sibling은 보호·원문 유지·철회 0이었다. |
| Q10 / S1: PIT 조회와 action guard가 섞여 미래 row가 없다고 옛 주문을 허용한다 | rejected (검색/실행 범위) | `:1014` guard는 존재를 먼저 읽고 unsealed/clock_stale/stale를 구분한다. `rg`로 `00_auto_trade/src`와 `scripts`의 helper/테이블 소비를 추적했으며 신규 소비는 현재 app/watch, entry execution, EffectStore 집행 경계다. 역사/학습 소비에 이 guard를 배선한 경로는 그 범위에서 찾지 못했다. 독립 역사 withdrawal 조회 기능을 새로 만들었다는 주장은 하지 않는다. |
| Q11 / S1: store 간 시계/DB가 달라 철회 순서가 어긋난다 | rejected (실제 bootstrap 배선) | `P/app/bootstrap.py:960–974`의 두 store가 같은 main_db와 exchange_clock.now를 받는 것을 확인했다. core clock/fence 실검증은 TEMP fake clock이다. 운영 시계 skew 실측은 하지 않았다. |

193개 회귀에서 SQL replace/delete/identity/hash/clock/unseal 금지, first seal만 허용, source rollback, seal UPDATE 및 COMMIT 전/후 오류, 두 writer의 최초 원인 경쟁, 여러 protected sibling, READY와 PARTIAL 보호, legacy missing table, 호출자 transaction/row_factory 보존, ADD 및 intent 없는 protection update 비회귀 assertion도 직접 실행했다. 실제 source 원본과 비교했으며 테스트 존재만으로 통과를 추정하지 않았다.

## typed 손상 오류에 대한 판정

lead가 제시한 `EntryDeclarationInvalid(ValueError)`를 public helper의 metadata-validation 경계에 도입하는 최소 변경에 동의했고, **이후 실제 변경된 helper를 다시 읽어 6개 집중 검증을 통과**했다. 기존 `ValueError` 호환성을 유지하면서 accepted maker 후처리에서 손상 메타데이터만 식별할 수 있다. 앱의 경제 상태 전이는 아래 분업 경계를 유지한다.

- `_entry_declaration_record`의 검증 실패와 명확한 스키마 오류만 typed wrapper로 변환한다. decision_as_of 인자 오류, lock, disk I/O를 같은 오류로 합치지 않는다.
- 앱 catch는 철회 판정 호출에만 제한한다. collector/체결/STOP 보호의 일반 ValueError를 넓게 삼키면 안 된다.
- invalid metadata를 사실이 확인된 semantic revision으로 표현하지 않는다. 별도 `entry_declaration_invalid`와 로그, 실제 현재 시각의 cancel request를 사용한다.
- accepted maker의 이미 성립한 경제 사실/보호 처리 순서와 예약 해제 여부의 전체 검수는 Archimedes/lead 소관이다.

후속 실행:

```powershell
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/quant_review_typed.py
```

[후속 6개 검증](quant_review_typed.json) · [코드](quant_review_typed.py). 실제 TEMP SQLite에서 raw hash를 손상시키자 typed error가 났고 caller의 transaction/row_factory는 그대로였다. ROLLBACK 후 기존 유효 철회가 복구되었다. naive decision clock은 정확히 일반 ValueError, 잘못된 테이블 식별자 스키마는 typed error, 실제 BEGIN EXCLUSIVE 경합은 정확히 sqlite3.OperationalError였다. fake cursor에 주입한 disk I/O error도 OperationalError로 유지되었다(실제 디스크 장애를 일으킨 검증 아님).

봉인된 독립 193개 실행의 source ZIP과 AST를 대조하여 **기존 정의 변경은 `entry_declaration_denial` 한 곳, 추가 정의는 `EntryDeclarationInvalid` 한 곳**임을 확인했다. 내부 `_entry_declaration_record` 및 전체 SqliteScenarioStore 클래스 AST는 동일했다. 이 때문에 바뀐 helper 경계만 재검증했으며 전체 193개를 중복 실행한 것으로 보고하지 않는다. 후속 두 대상 파일 전후 hash drift 0, exit 0. 추가 미해결 core finding 없음.

## 기준 소스와 증거 해시

| Artifact | SHA256 |
| --- | --- |
| 봉인 S11 full source ZIP | `1a7d05e47132fdf76ccacc2c59b0a859e51fb317fe15696fec520f8d02195687` |
| 봉인 S11 `scenario_store.py` member | `316b8ee0b39832243c573a3e0e0a33434b69ad668092d999948e74b3aefc7388` |
| 현재 검수 `scenario_store.py` (typed wrapper 이전) | `a4b4945dab4371ed67b8172a7467634add4c700ac38bd0f4a3dc618b896377a0` |
| 후속 typed wrapper 재검수 `scenario_store.py` | `ed504543338f232557b6731eb05991581ea6c0df6f30313bcb39cdde4c3c106a` |
| 현재 검수 `test_scenario_store.py` | `67d7bac6dc08bcb49e2f251cb4a4c7d585106bb058f7850ff010db57848d7a42` |
| 독립 193개 실행 source ZIP (663파일) | `2bad62368119ac87f52d675b091124072d00314b4a180d443305369ce8695a78` |

쓰기 범위는 이 `semantic_execution/quant_review*` 증거뿐이다. `safe-probe`를 적용했으며 TEMP DB는 실행 경로를 검증한 뒤 별도로 생성했다. 설치·환경값·운영 프로세스·주문/서명·네트워크·commit/staging·추가 서브에이전트를 사용하지 않았다. 전체 성과·lookahead 전 영역·운영 무변경을 포괄적으로 인증하지 않는다.
