# docs/architecture/ — 시스템 아키텍처 문서

전체 시스템 설계·데이터 흐름·모듈 구조 문서.

## 현황

| 파일 | 내용 |
|---|---|
| **trading_pipeline_v3.md** | **v3 매매 파이프라인 최종 설계 ↔ 코드 1:1 대조 (2026-10-13)** — 정민님 의도(원문·반복) · 목표 산술 · 단계별 규칙·코드 위치·시험·상태(✅/🟡/⚠/❌) · 데이터 지도 · 결함 목록 · 결정 Q1~Q15(현재 코드 동작 포함) · 캠페인 추적 · STRATEGY 본문 개정 목록. 권위 아님(정본 = STRATEGY·ARCHITECTURE). |
| **trading_pipeline_diagram.html** | **V3 매매 시스템 상세 맵 (2026-07-25)** — 설계 철학 · 00–10 스파인 · **18 weapons 신호/설계 이유** · **포지션 관리 P0–P5 전체 표** · mutation · 계약. 권위 아님(시각 안내). SSOT 계획 = `PHASE.md` · `01_flow_V3/PLAN.md`. 동봉 사본 = `docs/research/2026-08-08-flow-v2-archive/flow_V2/PIPELINE_FLOW_MAP.html`. |
| **desk_v3_mockup.html** | **v3 데스크 UI 화면 시안 v2 (2026-09-23)** — `plan/scenario_first_v3.md` §6 기능명세서를 그대로 옮긴 인터랙티브 시안(예시 데이터). 닫히는 아이콘 사이드바·시장 테이프·브리핑·관찰(차트+호가·레벨 사다리·카드·청산맵·옵션)·자동매매(포지션 팝업). 권위 아님 — 명세 정본은 plan §6. 브라우저로 파일을 바로 열면 된다 |
| ARCHITECTURE_MAP_2026-06-17.md | 2026-06-17 계층 재배치 스냅샷(역사) |

> **세대교체 (2026-07-25):** 구 V2 시각화 `system_overview.html` · `trading_flow_animated.html` · `pipeline_3d.html` · 루트 `system_architecture.html` 삭제(git 가역). 단일 SSOT = 위 trading_pipeline_diagram.

> **배치 규칙 (DOC_PLACEMENT.md §시각화 산출물):** 렌더된 시각화는 **이 폴더가 SSOT** — 루트 생성 금지. 같은 주제는 **기존 파일 갱신** 우선.

## 열기

```bash
open docs/architecture/trading_pipeline_diagram.html
# 또는
open docs/research/2026-08-08-flow-v2-archive/flow_V2/PIPELINE_FLOW_MAP.html
```
