# Scenario lifecycle truth and residue cleanup — 2026-08-05

## 판정

- 대표님이 본 `관망 + 대기 손절/대기 익절`의 근본 원인은 UI 문구가 아니라, `scenarios.status='active'`를 실제 진입 대기 상태로 오해한 projection과 zero-exposure 종료 뒤 `INTENT_EMITTED` leg가 남을 수 있던 수명주기 불일치였다.
- 수정 뒤 desk는 `WAITING|APPROACHING|ARMED`이면서 trigger deadline 안이고 candidate/runtime identity+revision이 일치하는 non-ADD leg만 표시한다. terminal·expired·손상 leg는 표시하지 않으며 같은 scenario의 유효 다중 leg는 전부 노출한다.
- 완료 범위는 이 결함군과 운영 잔존 정리다. `05_entry/plan.md` E4b의 watcher closed-bar/FSM producer 재배치와 P2-M10 전체는 여전히 미완료다.

## 근본 수정

1. `infra/scenario_store.py`
   - zero-exposure 결과를 READY intent 소비와 owning leg의 `RISK_DENIED|INVALIDATED|EXPIRED` 전이로 한 트랜잭션에서 종결.
   - expired READY reaper도 leg를 `EXPIRED`로 먼저 전이한 뒤 intent를 제거; 손상 intent/leg는 원문을 보존한 `quarantined`로 격리.
   - 동일 setup의 terminal 또는 deadline 경과 sibling은 maintenance grace를 기다리지 않고 새 candidate로 교체. candidate/runtime leg coverage·identity·revision 불일치는 fail-closed 보존.
   - 신규·legacy `created_at` SQL 정렬 키를 UTC로 정규화.
2. `app/entry_execution.py`, `infra/effect_store.py`, `app/passive_tape.py`
   - risk deny, claim deny, kill, fill-time veto, passive zero-fill cancel/abandon 등 zero-exposure 경로를 동일 lifecycle 종결 계약으로 통일.
   - maker 취소는 최초 `cancel_requested_at`과 reason을 durable latch하고 collector coverage가 그 시각에 도달할 때까지 `working=1`을 유지.
   - reducer cutoff=`min(order deadline, cancel_requested_at)`: cutoff 이후 aggregate는 cursor/coverage 증거만 전진하고 fill에는 포함하지 않는다.
   - cutoff 이전 실제 fill은 exact durable latch·coverage·tape quantity를 모두 증명할 때만 historical settlement로 허용하고 일반 kill-epoch guard는 유지한다.
   - position이 이미 없는 zero-fill REDUCE effect를 boot와 calibration cadence에서 fenced DENIED로 종결.
3. `scripts/ops/desk_data.py`, `desk_ui.html`, `crypto_ctl.py`
   - 유효 pending entry leg만 손절/익절 도면의 존재 근거로 사용하고 다중 pending leg를 표/차트에 모두 표시.
   - runtime lock은 PID 문자열이 아니라 실제 `flock` 보유 여부로 판정; stable lock inode는 삭제하지 않고 마지막 PID forensic text로만 표시.

## 운영 정리 증거

- 봇 OFF 상태에서 공식 prune 경로로 inert scenario `11,984 + 73 = 12,057`행 제거. 현재 `scenarios=0`, `scenario_legs=0`, `READY intents=0`.
- position 없는 REDUCE 2건을 `position_absent_orphan_reconciled` 사유로 outbox/approval 모두 DENIED. 현재 live orphan REDUCE=0.
- 열린 position=0, desk active plan=`{}`, bot=OFF, manual kill epoch 179 유지. 재시작·kill clear·외부 주문은 수행하지 않았다.
- `runtime.lock`은 삭제하지 않았고 실제 flock 해제 + 마지막 PID 기록으로 확인했다.

## 검수와 반증

- 역할 REFUTE: safety/QA/test 세 렌즈. 초기 S1은 expired intent leg 잔존, zero-fill ABANDON leg 잔존, cancel 전 fill 누락 및 cancel 후 fill 오인으로 재현되었고 모두 수정 후 회귀 테스트화했다.
- Grok 독립 검수는 초기 diff에서 zero-exposure 종결·ghost runtime·quarantine 불일치를 적중시켜 전건 반영했다. 최종 재호출은 CLI가 파일 조사까지만 기록하고 최종 본문을 반환하지 않아 성공으로 과장하지 않는다.
- local indie-review는 diff가 로컬 deepseek-r1 4,096 context를 초과해 실행 불가; 역할 REFUTE와 전체 pytest로 대체했으며 모델-독립 최종 출력 부재를 숨기지 않는다.

## 검증

- 변경 관련 14개 suite: 353 tests PASS. 최종 safety REFUTE의 cancel/recovery 2차 gap·audit 증거 보강 뒤 관련 6파일 207 tests PASS, app/entry/infra 1,507 tests PASS.
- 전체 `tests/` 1차: lifecycle 의미 갱신 전 recovery 기대 2건 + host-clock 의존 news retention 1건 실패를 재현. recovery는 cutoff 이전 역사 fill 수용 계약으로 정정했고 news fixture는 collector clock과 retention clock을 통일했다.
- 최종 fresh run: `git diff --check` PASS, Python `compileall` PASS, desk HTML JavaScript parse PASS, `tests/` **5,720 tests / EXIT 0**. 실행 환경의 urllib3 LibreSSL 경고 1건은 실패가 아니다.
