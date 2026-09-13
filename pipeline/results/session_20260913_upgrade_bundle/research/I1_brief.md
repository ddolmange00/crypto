# I1 — 관리 레인 틱 비용 절감 (opus 구현 브리프, 구 U17 갱신판)

> **APPROVED-BY-대표님 2026-09-14 (PRINCIPLES §2 ① 브리핑·승인 단계는 lead 가 이미 마쳤다). 브리핑을 다시 내거나 승인을 묻지 말고 즉시 구현하라. 비대화식 실행이라 질문하면 그대로 종료된다. 판단이 갈리는 지점은 보고서 [남은 위험] 에 적고 진행한다.**

## 0. 역할·규율
- opus 일꾼(성능·저장소 계층). 커밋 금지. 산출 = worktree 변경 + `pipeline/results/session_20260913_upgrade_bundle/research/I1_report.md`(전/후 수치 필수).
- 테스트는 변경 모듈 1회만, 명령 앞에 `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe C:/pt/lowprio.py -- <python> -m pytest -o addopts= -q <파일들> --basetemp=C:/pt/wt_i1/.pt`. 라이브 store 는 `?mode=ro` 만. 봇 프로세스 불가침(py-spy 는 `--nonblocking` 읽기만, 40 s 1회).
- 안전 불변식: 관리 결정의 의미·순서·no-retreat·kill-exit allowlist 불변(성능만), PIT 불변, 실거래 코드 0.

## 1. 사실 (lead py-spy 실측 2026-09-14 04:3x KST, 40 s × 50 Hz = 1,869 샘플, 열린 포지션 2 · 원자료 `C:/pt/pyspy_0430.txt`)
- 관리 틱 32 % · `_execute_joint_campaign_plans` → `allocate_management_intents`(`app/opportunity_gate.py`) 12.1 % · `_manage_position` 10.8 %. 라이브 경고 `slow manage tick 2.1~3.8 s` 매 틱(포지션 1~2건에서도 `campaign_increases 1.2~1.8 s`).
- leaf: `json raw_decode` 7.5 % + `iterencode` 5.8 %(틱당 payload 직렬화/역직렬화) · `kinetics_samples` 4.8 % + `_seal_visibility` 4.4 % + `marks_by_tick` 3.6 %(관측 저장소 창 읽기 — covering index 이후에도 틱당 재질의) · `exposure_targets._assert_runtime_visible` 3.3 % · `manage/evaluations._replay_encode` 2.4 % · `risk/joint_allocation.__post_init__` 2.4 %.
- HF11b(착륙됨)가 `source_availability` 쓰기 경합은 해결. 잔여: `source_availability.readings_for()` 가 identity 마다 연결 1개(심볼당 21~23 identity ≈ 틱당 110 open/close, WAL 2.11 GB) — 연결 1개로 묶는다.
- 재기동 #13 후 실측(2026-09-14 06:3x): `slow manage tick: total 2.32s units=1 | campaign_increases=1.26s position_marks=0.39s decide=0.19s flow_reads=0.16s ...`.

## 2. 작업 (이 순서)
1. `campaign_increases`(= `_execute_joint_campaign_plans` → `allocate_management_intents`) 분해: joint allocation 이 포지션마다 전체 책을 다시 푸는지 확인 → 입력(관측 watermark·포지션 version·exposure revision)이 같으면 재계산하지 않는 **revision 키 캐시**(TTL 아님, 정합은 revision 으로 증명).
2. 관측 저장소 창 읽기(`kinetics_samples`·`_seal_visibility`·`marks_by_tick`)를 틱당 1회로 묶고 watermark 가 같으면 재사용.
3. JSON: 틱당 encode/decode 대상을 열거하고 결정 기록·평가 replay 인코딩을 변경 시점에만.
4. `readings_for()` 연결 재사용.
5. 전/후 비교: py-spy 40 s + `slow manage tick` 경고 빈도(재기동은 lead 가 한다 — 너는 오프라인 재생 또는 단위 벤치로 전/후 ms 를 낸다).

## 3. 경계
- 허용: `app/manage_execution.py`, `app/opportunity_gate.py`(관리 배분 경로만), `infra/observation_snapshots.py`(읽기 캐시), `infra/exposure_targets.py`, `infra/source_availability.py`(`readings_for` 만), `manage/evaluations.py`, `risk/joint_allocation.py`(성능만), 해당 테스트 파일.
- 금지: 관리 판정 로직(`manage/service.py`·`payoff.py`·`stops.py`·`adds.py`·`priority.py` 의미), `execute/**`, `.env`, config, 새 백그라운드 루프·데몬, 새 파일.

## 4. 보고 형식
`[원인] [수정 내용: 파일:함수] [전/후 수치] [테스트 명령 + 요약 줄 원문] [남은 위험]`.
