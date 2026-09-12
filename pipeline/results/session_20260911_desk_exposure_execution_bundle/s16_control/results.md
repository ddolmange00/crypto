# S16 control 정기 실행 읽기 전용 감사 — 2026-09-13 00:04 KST

**자원 제한 최종 인계:** 여유 RAM 약1.1GB/32GB라는 대표님 전달 이후 S16 원장/작업을 추가 실행·캡처하지 않았습니다. 아래 S16 결과는 **00:04 KST에 직접 검증한 시점**의 상태이며 새 실측으로 부르지 않습니다. S12만 00:13:59 KST에 기존 bounded 스트리밍 캡처로 갱신했고 A 진행·B 대기·경제 INCONCLUSIVE입니다. Lead 제공 app protection-first **203 passed /262.44s**, cancel_pending effect transition receipt **56 passed /8.31s**는 이 감사의 재실행 결과가 아닙니다. B/K API 최종화는 진행 중이므로 전체 앱/S16 완료로 확대하지 않습니다. 새 replay/LLM/browser/job은 시작하지 않았습니다.

**정의만 존재하는 상태는 아닙니다. 최근 24시간에 실제 crypto 예약 job 시작·종료가 반복됐습니다.** 다만 control 성공 종료는 실제 신규 생산과 구분해야 합니다. Macro/public/Hyperliquid/LLM은 기존 thread가 같은 슬롯을 먼저 처리하여 job이 idempotent skip한 경우가 많습니다. Direction은 실제 예약 실행 실패가 남아 있습니다. 이 결과는 정기 pickup의 증거이며 S16 전체 품질 완료 선언이 아닙니다.

검사 범위는 `C:/Users/ddolm/orca/control/registry/jobs.json`의 `project=crypto`, `orchestrator/runs.jsonl`의 해당 job ID, 공통 heartbeat 및 crypto hold, crypto `data/desk_jobs/desk_jobs.sqlite3` 영수증입니다. 다른 프로젝트의 프로세스/명령/실행 로그는 출력·복제하지 않았습니다. [필터된 registry·원장 행·원본 행 번호](capture_20260912T150425Z/control_evidence.json). 원장 파일은 읽는 동안 크기·mtime이 안정적이었으며, 각 원장 행의 `done`/`failed` 출력은 필요한 요약과 해시만 보존했습니다.

## 정의·pickup·생산을 구분한 결과

실제 registry는 활성 crypto **6개**(Desk keepalive+생산5), staged shadow keepalive1개입니다. 생산5개는 `approval=null`, `requires_health=true`, `held_by_service=dashboard`이고 crypto hold는 없습니다. 공통 heartbeat는 **00:04:00 KST, halted=false**였습니다. 이 감사에서 doctor나 health HTTP를 호출하지 않았으므로 새 doctor 통과·네트워크 health 실측을 주장하지 않습니다.

| 활성 job | 분 cron | 최근 24h start / done / failed | done 중 명시된 idempotent skip |
|---|---|---:|---:|
| crypto-desk-keepalive | */5 | 276 / 276 / 0 | 0 |
| crypto-direction-recorder | 2,7,…,57 | 262 / 170 / **92** | 147 |
| crypto-macro-releases | 3,13,…,53 | 137 / 137 / 0 | 137 |
| crypto-public-figures | 4,9,…,59 | 275 / 275 / 0 | 275 |
| crypto-hyperliquid-cohort | 6,21,36,51 | 91 / 91 / 0 | 90 |
| crypto-llm-scheduler | 11,41 | 46 / 46 / 0 | 45 |

관측 창은 2026-09-12 00:04:25 부근부터 다음날 00:04:25 KST까지입니다. 해당 창의 manual marker는 모두0이고, 생산5개의 start 대부분이 선언 cron 분에 맞습니다(direction261/262, 나머지 전부). 반복된 cron 시각·원장 start/done·job receipt를 함께 근거로 정기 pickup이 실행됐다고 판정했습니다. 모든 로그 행에 trigger-kind가 별도로 저장되는 것은 아니므로 임의의 단일 start를 완전한 scheduler-origin 증명으로 확대하지 않습니다. [집계·cron 실제 parser 계산](capture_20260912T150425Z/derived_evidence.json).

`orchestrator.py:184`의 cycle 전체 busy 수명은 현재도 유지됩니다. 다만 실제 crypto cron을 원본 `cron_due` 함수로 한 시간 대조한 결과 **같은 분 충돌0**입니다. 과거 S16의 “모든 신규 job이 keepalive 뒤에 skip” 가정은 현재 오프셋 정의와 맞지 않습니다. 순차 `run_job`(`:134`, `:208`)은 장기 작업이 tick을 지연시킬 수 있고, 24시간 start 수만으로 매 예정 슬롯 무손실 실행을 보증하지 않습니다. 이 감사는 공통 오케스트레이터를 수정하지 않았습니다.

| 최신 실제 생산 영수증 | 상태와 의미 |
|---|---|
| Direction, 00:02:14 KST | **job / ERROR**, 5심볼 62행·failed_axes3. ETHUSDT/XRPUSDT/BNBUSDT `미결제약정 4상한: ValueError`. 62행을 저장했어도 축 실패가 있어 정상 전체 생산으로 세지 않음. |
| Hyperliquid, 00:00:30 | thread / OK, attempted80·successful80, capture inserted. 23:51 control done은 job skip이므로 이 생산과 별개. |
| Macro, 23:32:58 | thread / OK, 15행, next_due 00:32:48 KST. 00:03 control done/skip은 주기 보호와 일치. |
| Public figures, 00:00:00 | thread / OK, sources2·inserted0. 새 행0을 job 미실행 또는 오류로 해석하지 않음. |
| LLM, 00:00:00 | thread / OK, **full_cycle=false**, content-only 실행. 직전 전체 사이클의 성공을 뜻하지 않음. |

LLM의 실제 최신 **full_cycle=true**는 23:50~23:51:05 KST의 **thread / ERROR**입니다. Desk brief가 근거 없는 수치4.61을 인용하여 3회 거절됐고 manage/trade 부분은 정상 또는 대상 없음이었습니다. 앞선 23:20 전체 사이클은 OK였습니다. `_llm_cycle`은 `scripts/ops/crypto_desk.py:666`에서 content-only 생산자를 선택하고 `:705`에서 해당 생산자 상태만 바꾼 뒤 `:716`에서 다른 생산자의 이전 상태도 함께 반환하므로, 00:00 OK를 전체 복기 성공으로 읽으면 안 됩니다. [최근 전체 사이클 3건](capture_20260912T150425Z/llm_full_cycle_evidence.json).

실제 공유 receipt는 `(lane,slot_start_utc)` PK를 사용합니다(`scripts/ops/desk_jobs.py:110`). 이미 claimed인 경우 `:397`에서 skip을 반환하며 신규 receipt를 성공행으로 덧쓰지 않습니다. 그래서 control `done` 수와 `producer=job,status=OK` receipt 수는 다릅니다. Thread/job 동작을 합쳐 중복 생산 횟수로 세지 않았습니다. [producer별 전체 집계와 최신행](capture_20260912T150425Z/receipt_evidence.json).

## 구체적 남은 단계 — 이번에는 실행하지 않음

1. **정기 pickup 미실증 문구를 최신 증거로 정리:** lead가 중앙/소유 계획을 갱신할 때 위 반복 실행·영수증을 연결합니다. 별도 새 scheduler/receipt 구현이나 정기 job 재등록은 필요 근거가 없습니다. 이번 감사는 중앙 계획을 변경하지 않았습니다.
2. **Direction 실패 원인과 회복 검증:** 실제 ERROR 슬롯 `2026-09-12T15:00:00+00:00`의 3개 OI 축 입력·ValueError 경로를 조사합니다. 기록 생산 경로는 `crypto_desk.py:1562` 이후의 실패 집계, 축 생산자는 `desk_data.py:6351`의 `_oi_quadrant_axis`입니다. 행수를 성공으로 바꾸거나 예외를 삼키지 말고, 후속 자연 예약 슬롯에서 같은 5심볼의 rows·failed_axes와 rc/receipt를 함께 확인해야 합니다. 이번에는 새로운 원천 요청이나 재실행을 하지 않았습니다.
3. **LLM은 full-cycle 결과로 확인:** 기존 수치 근거 가드를 유지하면서 실패한 brief의 입력/근거를 조사하고 다음 실제 full-cycle receipt로 회복을 확인합니다. content-only OK 및 control skip을 전체 회복 증거로 사용하지 않습니다. 새 Ollama 작업은 시작하지 않았습니다.
4. **캐던스·충돌 범위 분리:** 동일 분 crypto 충돌0은 정적 대조 결과입니다. 장기 작업 후 예정 슬롯 누락/지연과 thread/job 인계는 기존 원장으로 추가 대사하고, 수정이 필요하면 공용 control 영향 범위를 lead가 분리해야 합니다. 무조건 cron을 바꾸거나 모든 job을 강제 실행하는 근거는 아닙니다.
5. **S17 연결은 별도:** `crypto-shadow-keepalive`는 실제 `staged_jobs`에 있고 검사한 원장에 해당 job 실행행은0입니다. 이는 Desk 정기5잡과 다른 운영 계약입니다. §15.5(`DESIGN_V2_REBUILD.md:367`, `:375`)는 crypto keepalive 활성·control 변경을 이미 위임하므로 새 승인이 부족한 것으로 분류하지 않습니다. 현재 직접 지시는 읽기 전용/시작 금지이므로 이동·가동은 하지 않았습니다. 후속 활성화는 기존 control doctor·단일 인스턴스·보유 복구·manual hold 계약을 실제로 확인하는 작업입니다.

## 보존과 검증

Receipt 원본은 SQLite로 열지 않았습니다. 기존 `s12/capture_readonly.py`의 `facts/save/snapshot` 함수만 재사용해 DB+WAL을 안정 복사하고 원본 SHM은 해시만 읽었습니다. [전후 해시·복사 증명](capture_20260912T150425Z/desk_jobs/1/capture_proof.json). 복사본 `mode=ro`, `query_only=ON`, quick_check=ok; 정확한 SELECT는 receipt/derived JSON에 저장했습니다. 앱/작업 모듈을 import하거나 `--once`, `--ensure`, `./ctl`, doctor, 네트워크, Ollama를 실행하지 않았고 원본 registry/receipt를 수정하지 않았습니다.

판정은 **정기 실행 확인 / 일부 생산 실패·전체 S16 완료 미확인**입니다. same-model 문맥을 분리한 감사이며 모델 독립 검수를 주장하지 않습니다.

최종 저장 증거 재검증: S12 두 관측의13개 SELECT씩과 S16 집계/최신행2개, 총 **28개 SELECT 결과 일치**; S12 현금·진척 assertion 통과; S06 동결695파일 변경0. PHASE/CHECKLIST/중앙 PLAN 해시는 계획 편집 전후 동일하며, 허용된 `11_replay/plan.md`의 S06 근거만 갱신했습니다. [검증 출력](audit_validation_20260913.json), [정확한 layer 계획 변경](replay_plan_update.patch). 앱 테스트·작업 재실행은 하지 않았습니다.
