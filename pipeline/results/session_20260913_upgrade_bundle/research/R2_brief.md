# R2 — 1,000줄+ 파일을 "파일 = 질문 하나"로 분할 (opus, 파일당 1 슬라이스 순차)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 실행. 커밋 금지(lead 가 파일당 1 커밋). worktree = lead 가 지정(`C:/pt/wt_r2`, HEAD 기준). 동작 변경 0 — **이동·분할만**, 함수 본문 수정 금지.

## 대상 (RF1 레이아웃, 실측 줄 수) — 이 순서로 한 번에 하나씩
| # | 파일 | 줄 | 분할 축(질문) |
|---|---|---|---|
| 1 | `app/loops/scan_loop.py` | 3,032 | 오케스트레이션(`run_scan_cycle` 류 호출 순서)만 남기고: 프레임 조립 → `market_data/frame.py`, 레벨북 조립 → `structure/book_builder.py`, 무기 평가 → `strategies/evaluate.py`, 실체화·저장 → `setup/materialize_service.py`, 추정 청산·관측 기록 → `market_data/observation_recorder.py` (기존 모듈이 있으면 그리로) |
| 2 | `position/service.py` | 3,236 | 선출(election) / 스탑 후보(trail·noise floor 호출) / ADD 조립 / 저널 조립 — 4개 |
| 3 | `app/manage_execution.py` | 8,085 | 관리 틱 드라이버 / 캠페인(joint) 실행 / 보호 레그(stop/TP) 조정 / 복구(recovery·reconcile) / 저널 기록 — 5개, `app/manage/` 하위 패키지 |
| 4 | `app/entry_execution.py` | 4,161 | 준비(prepare·claim) / 체결 fence·drift / 예산 보류(budget_held) / 만료·reaper — 4개, `app/entry/` 하위 패키지 |
| 5 | `storage/effect_store.py` | 11,822 | 테이블별 저장소: outbox / approvals·reservations / fills·positions / protective legs / campaign ledger 브리지 / 스키마·마이그레이션 — 6개, `storage/effect/` 하위 패키지, 기존 `EffectStore` 는 파사드로 유지(공개 API 불변) |
| 6 | `storage/scenario_store.py` | 3,768 | 코덱(serialize/deserialize) / 후보·레그 CAS / 인텐트 outbox / 가설 세트 — 4개 |
| 7 | `research/learn/calibration.py` | 3,377 | 코호트 집계 / 추정기 / 승격 제안 — 3개 |
| 8 | `research/replay/report.py` | 3,262 | 성적표 산출 / 렌더(텍스트·JSON) / 억제·카운트 — 3개 |

## 규칙
- 파일당: `git mv` 로 새 모듈 생성 후 **잘라내기+import**(내용 수정 0), 원 파일은 파사드(re-export)로 남겨 공개 이름 불변 → `python -m compileall` → 해당 모듈 테스트 + 직접 소비자 테스트 1회 → `safety_invariant_check.py --paths <새 파일 전부>` → lead 커밋 → **전체 회귀 1회(파일당)**는 lead 가 조용한 시간대에.
- 크기 목표: 새 파일 ≤ 800줄(엔진) · 함수 이동은 통째로(시그니처·docstring 그대로) · 순환 import 가 생기면 그 축은 자르지 말고 보고.
- 동사 규칙·utils 금지·숫자→config 는 이 슬라이스에서 **적용하지 않는다**(R3).
- 보고서 `R2_<n>_report.md`: `[새 파일·줄 수] [파사드 유지 공개 이름] [테스트 명령 + 요약 줄] [safety 출력] [순환 import·미분할 사유]`.

## 금지
동작·시그니처 변경 · 함수 개명 · 테스트 삭제/skip · 두 파일 동시 진행 · 봇 재기동(lead) · `.env`·config.
