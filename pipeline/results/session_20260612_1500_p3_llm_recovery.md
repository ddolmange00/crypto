# Session Result — P3 AI Native LLM 관리층 복구 (2026-06-12)

## Priority Snapshot
- **✅ 완료/정상:** GBNF schema + staleness env화 + apply 가격재검증 + 단계별 진단계측 구현·검증. Codex(xhigh) 적대검증 통과 — **채택 S0/S1 = 0**. 회귀 0(내 변경 무관 pre-existing 1건 제외).
- **⚠️ 중요:** 라이브 근본은 가설(15s staleness)이 아니라 **관리 7b 45s 타임아웃 25/25(단일 ollama 경합)** 로 *확정*. → 코드 수정만으로 관리 액션이 즉시 부활하지 않음(아래 ⛔).
- **⛔ 주인님 결정(2-4):** 관리 LLM 이 살아나려면 **ollama 동시성 해소 또는 관리모델 강등 또는 Gemini 복귀** 중 택1 필요(.env 변경=승인). 코드 수정은 그 결정이 효과를 내도록 *준비*만 함.
- **➡️ 다음:** 주인님 2-4 결정 → .env 반영 → 봇 재시작 → 진단 롤업(`[ainc-diag]`)으로 액션 재개·missing-key 감소 라이브 확정.

## 1. Work goal
SYSTEM_DIAGNOSIS_REPORT_2026-06-12 §3·§5 P3: 33h+ 사망한 AI Native LLM 관리층 복구. (a) 근본 *확정*용 진단로그 (b) GBNF schema-constrained decoding (c) staleness env화 + 가격재검증.

## 2. 근본 확정 (가설→사실, 라이브 로그)
- `data/ai_native_actions.jsonl`: 06-10=129 → 06-11=2 → 06-12=0 재현.
- `.env`: POSITION_MANAGER=ollama qwen2.5:7b, REALTIME_A=3b, SCENARIO=7b — **단일 ollama 3역할**. `CRYPTO_AINC_ASYNC_LLM_ENABLED=1`(async 경로 라이브).
- `/tmp/cryptobot.log`: **관리 7b `err=timed out latency=45005ms` 25/25(전건)** = 제안 미생성. 진입 3b `missing keys=['confidence']` 106건. 시나리오 7b latency 24-27s 실측.
- **결론:** leading hypothesis(15s staleness)는 *2차 게이트*. **1차 근본 = 단일 ollama 경합으로 관리 7b 가 45s 타임아웃(제안 자체가 안 생김)**. 진입 3b 키절단은 별개 확정.
- **오프라인 재현(봇 down=ollama free):** 관리 self_consistency(schema) → action=TIGHTEN_SL(new_sl 유효)·HOLD, **fallback=False, latency 5.7s/2.9s** = 경합 없으면 정상. GBNF A/B(3b): format=json 은 verbose reasoning 발행(예산소진)·schema 는 정확히 6키만 → 키누락 구조제거 확인.

## 3. Changed files
| 파일 | 변경 |
|---|---|
| `engine/learn/ai_native/llm_client.py` | `gbnf_schema_enabled()`(default ON) + `_ollama_generate_json(schema=)`→`body['format']=schema or 'json'`. `generate_json[_with_provider]`에 schema thread(조건부 kwarg=기존 mock 보존). Gemini 경로 schema 미전달. required_keys 검증 유지. |
| `engine/learn/ai_native/entry_parameter_policy.py` | `_entry_schema()`(6키 required=`_REQUIRED_KEYS` 파생, additionalProperties:false) 주입. clamp 전부 유지. |
| `engine/learn/ai_native/llm_reviewer.py` | `_mgmt_schema()`(action=ACTIONS enum, params free-form, required=action/confidence) → self_consistency + dual 양경로 주입. sanitize/parse 유지. |
| `engine/learn/ai_native/orchestrator.py` | (a) `pop_ready_proposal` max_age_sec→env `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC`(default 15 byte-identical, 명시인자 우선). (b) `apply_proposal` widen 시 `_stale_price_drop_reason`(propose_price↔current_price drift cap, HOLD 면제, no-live-price fail-closed). (c) `_attach_context_meta` propose_price 기록. (d) `_OrchestratorDiag` 단계 카운터 + 주기 INFO 롤업. |
| `engine/learn/ai_native/action_executor.py` | **Codex S1 수정**: `_submit_order` 의 risk gate/broker market_price 를 `gate_price=current_price(검증 live) or mark` 로 — 실 Position 엔 mark_price 없어 entry 로 떨어지던 것 보강. ⚠️ IMP-286 `allow_sl_tighten` 의 보수 mark(entry) anchor 는 *불변*. |
| `tests/test_p3_llm_recovery.py` | 신규 30 케이스(schema thread·clamp 보존·staleness env·가격재검증·diag·gate_price). |
| `CLAUDE.md` | 신규 4 env 문서화. |

## 4. Tests run and result
- `tests/test_p3_llm_recovery.py` (30) + 8개 AI-native 모듈 테스트 = **234 PASS**.
- **full `pytest tests/ -q`: 1 FAILED** = `test_binance_positioning_data.py::test_lsr_percentile_failsoft_on_malformed` — **내 변경 stash 후에도 동일 실패(clean tree)=pre-existing, 내 5파일과 overlap 0**. (LSR percentile, IMP 2026-06-11. 별건 추적.)
- `safety_invariant_check.py` 5파일 PASS. `bot.py` parse OK. py_compile OK.

## 5. 적대검증 (codex_required — liquidation_logic + learning_loop 인접)
- **Codex(gpt-5.5, xhigh) 2패스.** 1패스: S1 1건 적발(`action_executor.py:629` risk gate price=entry fallback, Position 에 mark_price 없음=실코드 확인). 2패스: 수정(gate_price) 확인.
- **최종 verdict: S1 resolved=yes / new S0/S1=0 / safe to complete=yes.**
- accepted/조치: S1(action_executor gate price) → **수정 완료**(surgical, allow_sl_tighten 불변).
- deferred S2(REGISTRY/추적): ① 명시 max_age_sec 인자 widen 시 apply drift guard 미연동(라이브 caller 는 env 일관=무영향) ② drift cap=0 시 비활성(문서화 knob) ③ pre-existing opened_at=None 시 pop 동일성검사 skip(IMP-330) ④ EXTEND/DOWNGRADE apply-시점 TP 재검증 없음(TP만=하방리스크 무증가, drift guard 가 큰이동 차단).
- rejected(오탐): schema 가 clamp 약화(→유지 확인)·Gemini 경로 schema 누수(→미전달 확인)·learning 오염(propose_price record-only).

## 6. Phase impact
- SYSTEM_DIAGNOSIS §5 P3 (a)(b) 구현 완료. (c) ollama 동시성 = **주인님 결정 대기**(2-4).
- 코드 default 는 byte-identical(GBNF ON 은 진입 키누락만 구조해결, 행동변경 아님; staleness 15 유지).

## 7. Ideas found (net-new, 미해결)
- `test_lsr_percentile_failsoft_on_malformed` pre-existing 실패 — 별도 수정 필요(spawn_task).

## 8. Applied now
- 위 §3 전부 + Codex S1 수정 + env 문서화.

## 9. Blocked items requiring 주인님 decision
- **2-4 ollama 동시성**: 관리 7b 가 단일 ollama 경합으로 45s 타임아웃 → 관리 액션 부활하려면 셋 중 택1(전부 .env=승인): (A) `OLLAMA_NUM_PARALLEL`/`OLLAMA_MAX_LOADED_MODELS` 상향(품질유지·로컬 GPU 부하↑) (B) `CRYPTO_AINC_MODEL_POSITION_MANAGER=qwen2.5:3b`(속도↑·품질↓) (C) `CRYPTO_AINC_PROVIDER_POSITION_MANAGER=gemini`(유료·빠름·안정, 06-11 전 구성). 확정 후 `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC=45~60` 동반 권장.
- **Rollback:** 각 신규 기능 `CRYPTO_AINC_GBNF_SCHEMA_ENABLED=0` / `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC` 미설정(=15) → byte-identical. 봇 재시작.
