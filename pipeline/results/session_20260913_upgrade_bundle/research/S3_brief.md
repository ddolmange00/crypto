# S3 — 매매 근거 자동기록: 관리 abstain 사유를 원장에 남겨 LLM 이 읽게 한다 (sol 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14 (PRINCIPLES §2 ① 브리핑·승인 단계는 lead 가 이미 마쳤다). 브리핑을 다시 내거나 승인을 묻지 말고 즉시 구현하라. 비대화식 실행이라 질문하면 그대로 종료된다. 판단이 갈리는 지점은 보고서 [남은 위험] 에 적고 진행한다.**

You are implementing in this worktree (cwd). Answer in Korean. Read ONLY the files listed. Minimal diff. Do not commit.

## 대표님 규칙
"매매할 때에는 모든 근거가 자동기록되어서 LLM 이 해석할 수 있어야 함."

## 사실 (실측, U15 audit §1 정정 + 2026-09-14 재확인)
- 관리 결정 durable 원장 = `data/auto_trade_runtime/learning.sqlite3` `manage_decisions`(`infra/decision_journal.py`, `record_json` = `manage/journal.py:307 ManageDecisionRecord` 직렬화). 전 행의 `reason` 은 `hold / accepted / partial_budget_exhausted / add_lane_deferred_42i* / add_intent_assembled` 5종뿐.
- 스탑을 못 옮긴 이유 `no_stop_candidate:<code>`(`floor_no_improvement`·`no_improvement`·`rung_preserved`·`below_proof` — `manage/payoff.py:139 STOP_ABSTAIN_*`, `manage/service.py:254 REASON_NO_STOP_CANDIDATE`)는 `ManageTickPlan.journal_entries`(`manage/service.py:615, 1849-1876`)의 per-entry 사유로만 만들어지고, 유일 소비자 `app/manage_execution.py:2554` 부근이 **런타임 로그 한 줄**로만 남긴다. 라이브 BTC short 은 재기동 후 897회 `floor_no_improvement` 였는데 원장에는 흔적이 없다.
- LLM 소비자: `dashboard/trade_journal.py`(원장→LLM 뷰), `scripts/llm/ollama_manage_shadow.py`, `learn/exit_review.py`.

## 할 것
1. `ManageDecisionRecord` 에 선택 필드 `abstain_reasons: Tuple[str, ...] = ()` 추가 — 그 틱 `journal_entries` 의 `no_stop_candidate:*`(및 `add_lane_deferred_42i*` 가 이미 있으면 그대로) 사유 코드를 담는다. 직렬화(`to_json`/`from_json` 또는 그에 준하는 기존 함수)와 `payload_digest` 는 **필드가 비어 있으면 기존과 byte-identical** 이어야 한다(기존 행 재기록 시 `DecisionJournalConflict` 를 내면 안 된다 — `decision_journal.py` 헤더의 idempotent 계약).
2. 채우는 곳은 기존 기록 경로 1곳(`app/manage_execution.py` 가 `ManageDecisionRecord` 를 만드는 지점 — grep `ManageDecisionRecord(`). 로그 줄은 그대로 둔다.
3. `dashboard/trade_journal.py` 의 결정 요약(LLM 이 읽는 텍스트/JSON)에 `abstain_reasons` 를 노출한다(있을 때만 한 줄).
4. 테스트 1개: 기존 `tests/auto_trade/infra/test_decision_journal*.py`(실제 파일명 `ls tests/auto_trade/infra | grep journal`)에 "abstain 사유가 record_json 에 왕복 보존되고, 빈 값이면 digest 불변" 케이스 추가. 실행: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q <그 파일> tests/auto_trade/manage/test_journal*.py --basetemp=C:/pt/wt_s3/.pt`.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S3_report.md`: `[변경 파일:함수] [digest 호환 근거] [테스트 명령 + 요약 줄 원문] [남은 위험]`.

## 금지
새 파일(**보고서 `S3_report.md` 1개만 예외**)·새 테이블·스키마 마이그레이션·관리 판정 로직 변경·로그 형식 변경·테스트 양산·전체 스위트.
