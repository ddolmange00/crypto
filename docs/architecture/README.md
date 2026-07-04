# docs/architecture/ — 시스템 아키텍처 문서

전체 시스템 설계·데이터 흐름·모듈 구조 문서.

## 현황
| 파일 | 내용 |
|---|---|
| SYSTEM_ARCHITECTURE.md | 전체 아키텍처 설계 |
| system_overview.html | 시각화 참고 자료. CLI/Phase 권위 문서가 아님 |
| trading_pipeline_diagram.html | 매매 파이프라인(단일주문경로)+전략번들층(A/B/Z/R)+포지션관리 8액션+불변 안전장치 한눈에 보는 정적 다이어그램. 2026-07-03 실코드 대조 스냅샷. 시각화 참고 자료, Phase 권위 문서 아님(권위=PHASE_STATUS.md) |
| pipeline_3d.html | 매매 파이프라인 3D 시각화(2026-07-03, 루트 오생성분 이관). 시각화 참고 자료 |

> **배치 규칙 (DOC_PLACEMENT.md §시각화 산출물):** 렌더된 시각화(.html/.svg/.png 다이어그램)는 **이 폴더가 SSOT** — 루트 생성 금지. 같은 주제는 새 파일 신설보다 **기존 파일 갱신** 우선, 신규 생성 시 이 README 표에 등록. 세대교체된 구본은 삭제(git 가역).
