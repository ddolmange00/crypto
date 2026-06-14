# Phase PROGRESS — 한눈에 진행도 (CRYPTO_PROJECT)

> 대표님 지시(2026-06-14): phase 기록을 3분류 — **PROGRESS(이 파일·한눈에)** / [DONE](DONE.md)(완료) / [DETAIL](DETAIL.md)(디테일).
> ⚠️ active phase 권위 SSOT 는 여전히 `pipeline/improvements/PHASE_STATUS.md`. 본 3파일은 *뷰/인덱스*(중복 SSOT 금지 — 가리킬 뿐).
> 갱신: 섹터/Phase 전환마다 이 보드 1줄 + DONE append + DETAIL 포인터.

## 지금 무엇을 하고 있나 (2026-06-14)
**활성 트랙 = 매매시스템 전면 재설계** (SSOT: [SYSTEM_REBUILD_EXECUTION_PLAN.md](../SYSTEM_REBUILD_EXECUTION_PLAN.md))
근본: 생각↔주문 디커플 + born_pct 97% 끝물진입. 방식 고정(zone)·모듈 분리·ThesisBuilder(생각→주문 다리).

| 재설계 Phase | 상태 | 한 줄 |
|---|---|---|
| R0 안전망 | ⏸ 부분 | Phase1 fix 들이 targeted test 로 대체 |
| Phase 0 방식고정(레거시삭제) | ⏳ 대기 | 15 토글+legacy 경로 삭제 (R0 후) |
| Phase 1 진입 구조버그 | ✅ 대부분 | 1-1·1-2·1-1b·1-6 + 게이트S1 + fire-subfloor 완료 |
| Phase 1.5 ThesisBuilder | 🔄 진행 | S1(골격)·S2(rec운반) ✅ / **S3(veto 배선)=대표님 키스톤 결정 대기** |
| Phase 1.9 대시보드 조기 | ⏳ 대기 | 생각=주문 검증 패널 |
| Phase 2 진입 모듈분해 | ⏳ 대기 | entry/ 6모듈 + EngineRegistry |
| Phase 3 차트패턴·MSS·EQS | ⏳ 대기 | TF별 패턴조사·S/R RR |
| Phase 4 동적관리 + 풀대시보드 | ⏳ 대기 | (진입 완성 후) |

**🚦 블로커:** Phase 1.5 S3 = 대표님 키스톤 결정(D-conf/D5/D-side/D-ev) + 커밋/재시작 타이밍.

## 관리체계 (2026-06-14 신설 — 3/3 ✅)
- ✅ 외부시스템 관리: [`ops/`](../../../ops/README.md) (대시보드·텔레그램 한눈에, 코드 비파괴 인덱싱)
- ✅ Phase 3분할: PROGRESS(이파일)/DONE/DETAIL (PHASE_STATUS=권위 SSOT 유지)
- ✅ 자료 분류: aibrain `knowledge/materials/MAT-###` + `_maps/Material-Index`(모듈/시스템별 Dataview) + `_material_template`(통제어휘). _inbox 2갈래(아이디어/자료) 흐름.

## Roadmap v4 (R0~R6, 기존 트랙 — PHASE_STATUS §Roadmap v4 SSOT)
재설계 트랙이 현재 우선. v4 R0~R6 상세는 [PHASE_STATUS.md](../PHASE_STATUS.md) §Roadmap v4 참조.

## 다음 1~2 스텝
1. (조직화) Phase 3분할 마무리 + aibrain 자료분류 업그레이드.
2. (트레이딩) cov-* test 경화 → Phase 1.5 S3(대표님 결정 후) → 커밋 전 codex/deep-review.
