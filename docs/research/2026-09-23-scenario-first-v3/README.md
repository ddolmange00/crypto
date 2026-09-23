---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, scenario-first, v3, design-evidence]
---

# 2026-09-23 · 시나리오 우선 v3 설계 근거

> 대표님 지시(2026-09-23): "시나리오를 먼저 설계하고 그 안에서 시나리오에 해당하는 전략이 발화 … 월·주·일봉 → 4H → 1H 시나리오(지지 반등·반등 실패·저항 돌파·돌파 실패) → 15m·5m·1m·호가 지정가 … 진입 후 불타기·익절 시나리오 … 최종 설계 파일들 갱신, 갈아엎어도 좋다". 결과 = 루트 `STRATEGY.md` v3 · `ARCHITECTURE.md` v3 · `PLAN.md` · `plan/scenario_first_v3.md`. 이 폴더는 그 **근거**(계획 아님).
> 조사 방법: 읽기 전용 조사팀 5개(opus researcher/general-purpose, 파일 수정 0, 봇 조작 0, SQLite `?mode=ro`)의 보고를 lead(Fable 5.1)가 실코드·원장과 대조해 편집. 각 문서 끝의 "미확인" 절이 주장의 범위다.

| 파일 | 내용 | 정본 반영 |
|---|---|---|
| `01_conflict_matrix_and_answers.md` | 기존 설계 문서(STRATEGY v2·GPT vNext/SPEC·04_scenario Goal·09-15 아이디어·스톡봇) vs 대표님 구상 충돌 18건, GPT `gpt/CLAUDE_READ_SCENARIO_FIRST.md` 질문 12개 답, 누락 계약, 복잡도 감사 | D-13~D-21 · ARCHITECTURE §1 |
| `02_trade_postmortem_BTC_20260918.md` | 2026-09-18 BTC 롱 +14.09R 원장 복기: 관리 워커 34h38m 정지, 저항 밑 역추세 스캘프 진입, 사후 대안(돌파→리테스트 27.7R, 불타기 35R 가정) | STRATEGY §1 진단 · MGMT-06 · T35·T39 · PLAN I20·I33 |
| `03_legacy_code_map.md` | 현행 Python V3 부품표(재사용/수정/폐기), 19무기 × 4시나리오 대응, D1/W1/MO1 확장 시 막히는 지점 11, 손절·목표·관리의 자(尺) 실측 | STRATEGY §14·§15 · PLAN I20~I25 |
| `04_stockbot_transfer.md` | 스톡봇 v3 설계 이식표: Family 8종·PROVISIONAL→COMMIT·트랜치·불타기 수학·손절 올리기만·조건부 예약(가져올 10) / 손실장치 폐지·한국장 게이트·주식 발견층·Brain 인프라 선이식·수치 그대로(안 가져올 5) | OBS-05 · MGMT-03 · RISK-00 |
| `gpt/` | GPT 원본 3개(`CRYPTO_FINAL_DESIGN_VNEXT.md`·`SCENARIO_FIRST_MASTER_SPEC.md`·`CLAUDE_READ_SCENARIO_FIRST.md`) — 2026-09-23 대표님 승인으로 루트에서 이동, 첫 줄에 흡수/기각 표기 | 역사 참조 |
| `06_scenario_engine_v3_1.md` | v3.1 시나리오 엔진 통합 설계 원문(3안 trader 44·contract 50·edge 45 심사 → contract 뼈대 통합, §A~§L) | STRATEGY §3~§6·§8~§13 |
| `07_rust_python_env.md` | Rust/Python 환경 설계 원문(분담·crate 모듈·결정론·빌드) | ARCHITECTURE §1·§5·§10 |
| `08_data_lifecycle.md` | 데이터 수명주기·용량 설계 원문 | ARCHITECTURE §3 |
| `09_progress_0_100.md` | 진행률 0~100 게이트 설계 원문(유일 사다리) | PLAN §1 · plan §1 |
| `10_appendix_S_gap19.md` | 완결성 비평 gap 해소 부록 S-01~S-19 | 전 정본 |
| `11_review_findings.md` | 7렌즈 검수 finding 147건(accepted 146·disputed 1·rejected 0) 전량·비평 gap 21 | D08 수용 근거 |
| `12_data_bloat_rootcause.md` | 크립토 데이터 약 86GB 비대화 근본 원인(저장소별 실측·반증) | ARCHITECTURE §3 · PLAN 10% |
| `13_doc_patch_plan.md` | 정본 반영안(절별 반영표·생성기 앵커 계약·결정 묶음 A/B/C) | 반영 절차 |
| `05_weekend_gpt_artifacts.md` | 주말(09-19~22) GPT 산출물 실체: scenario_intelligence = 관문형(OBSERVE_ONLY), fast_ab = A_pullback parity, LAB 측정 A 롱 PF 0.548 / PB01 PF 0.639 원문 | D-13 관문형 기각 · D-20 parity 중단 · EVID-00 |

시각: 조사 2026-09-23 03:00~06:30 KST. 봇 상태(`./ctl bot status`)는 실측하지 않았다.
