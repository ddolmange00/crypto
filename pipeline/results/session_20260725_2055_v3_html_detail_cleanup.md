---
type: session_result
date: 2026-07-25
time_kst: 20:55
agent: grok
topic: v3_html_detail_and_old_cleanup
status: done
---

# Session — 구 HTML 정리 + V3 상세 맵 보강

## 1. Work goal

1) V2 시대 구 HTML 정리  
2) V3 맵에 전략 신호·설계 이유·포지션 관리 상세를 “요약이 아니라 한눈에 깊게” 보강

## 2. Changed files

**삭제 (git 가역)**
- `docs/architecture/system_overview.html`
- `docs/architecture/trading_flow_animated.html`
- `docs/architecture/pipeline_3d.html`
- `system_architecture.html` (루트)

**갱신**
- `docs/architecture/trading_pipeline_diagram.html` — 상세 전면 보강 (~70KB)
- `flow_V2/PIPELINE_FLOW_MAP.html` — 동봉 사본 동기화
- `docs/architecture/README.md`
- `docs/README.md`
- `flow_V2/README.md` (맵 설명 V3로)
- `pipeline/board/PROJECT_FILE_INDEX.md`

## 3. Summary

### 상세 맵 내용
- **왜 V3** 6원칙 (엔진 강등 · 점수 비차단 · organ×weapon · mutation 07 · 승자 크게 · 닫힌 봉/PIT)
- **00–10 스파인** 클릭 상세 (질문·왜·파일)
- **18 weapons** 펼침 카드: 보는 신호 · detector id · evidence group · candles · **설계 이유** (live `discover_weapon_manifests()` 스펙)
- **포지션 관리**: tick 6단계 · lifecycle SEED… · **P0–P5 25행 전체 표** (발화 조건 + 왜 이 액션) · SL no-retreat · ADD · REVERSE 금지
- mutation 이중 레인 · 계층 계약 표

### 구 HTML
- 단일 SSOT = `trading_pipeline_diagram.html` 로 수렴

## 4. Tests
- pytest 해당 없음 (문서/시각)
- 삭제 확인 · 실코드 composition 추출 경유 weapon/situation 반영
- `open` 브라우저 실행

## 5–10
- Phase 코드 변경 없음
- Ideas: V3 runtime 오버레이 직독 export — defer
- Blocked: 없음
