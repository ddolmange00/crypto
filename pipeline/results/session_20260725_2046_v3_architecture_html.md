---
type: session_result
date: 2026-07-25
time_kst: 20:46
agent: grok
topic: v3_architecture_html_refresh
status: done
---

# Session — V3 매매 시스템 HTML 맵 갱신

## 1. Work goal

대표님 요청: 새로 바뀐 CRYPTO V3 시스템을 반영해 기존 매매 파이프라인 HTML 시각화를
디자인 스킬 기준으로 깔끔·상세하게 업데이트.

## 2. Changed files

| 파일 | 변경 |
|---|---|
| `docs/architecture/trading_pipeline_diagram.html` | V2 플로우맵 → **V3 전면 재작성** |
| `flow_V2/PIPELINE_FLOW_MAP.html` | 동일 내용 동봉 사본 동기화 |
| `docs/architecture/README.md` | 표·열기 방법 V3 기준으로 갱신 |

## 3. Summary

- **구본 문제:** V2 경로(`trade/`·`bot_app/`)·~33 전략·testnet 문구·live queue 오버레이 의존.
- **신본:** V3 실코드 기준
  - 단일 경로 `01→…→09` + `00 app` / `10 infra`
  - organ × weapon 구조 확정 설명
  - mutation 이중 레인 (risk↑ 06필수 / risk↓ 07 보호·kill 불차단)
  - **18 ACTIVE weapons** (style 필터: swing 5 / day 5 / scalp 8) + detector id
  - 계층 클릭 상세(질문·알고리즘·`00_auto_trade/...` 실파일)
  - 핵심 계약 표 (SymbolSnapshot → … → learn cells)
  - 안전 불변식 · Phase 2 상태 · CLI/`./ctl`
- **디자인:** Sora + IBM Plex Sans/Mono · dark control-room 토큰 · sticky topbar · spine rail · reduced-motion 존중. impeccable/frontend-design 가이드 적용(카드 남발·사이드 스트라이프·그라데이션 텍스트 회피).

## 4. Tests run and result

- 시각 산출물만 변경 — pytest 해당 없음.
- 정적 검수: stale V2 경로(`trade/observe`, `bot_app/`, `binance_virtual` 등) **0 hit**.
- V3 키워드(`RuntimeMode.SHADOW`, `WeaponManifest`, `18 ACTIVE`, `enforce_no_retreat`) 존재 확인.
- 브라우저 `open` 실행(로컬 열기).

## 5. Checks before next task

- 브라우저에서 스파인 클릭·weapon 필터·모바일 폭 확인 권장.
- 구 `system_overview.html` / `trading_flow_animated.html` / `pipeline_3d.html` / 루트 `system_architecture.html` 은 아직 V2 시대 — 세대교체·삭제 여부 별도 판단.
- 라이브 오버레이(V3 runtime.sqlite3 직독)는 이번 범위 밖 — 필요 시 Phase 3 대시보드 쪽 연계.

## 6. Phase impact

- 계획/코드/Phase 상태 변경 없음. 시각 참고 문서만 갱신(권위 아님).

## 7. Ideas found

- V3 store read-only 스냅샷을 HTML에 embed하는 가벼운 export(구 `export_pipeline_overlay.py` V3 판) — defer.
- 구 시각화 3~4개 정리(superseded 삭제) — 대표님 확인 후.

## 8. Applied now

- trading_pipeline_diagram + flow_V2 사본 + architecture README.

## 9. Deferred to phase

- 라이브 오버레이 V3 이식 · 구 HTML 세대교체 삭제.

## 10. Blocked items requiring 대표님 decision

- 없음 (문서/시각만). 구 HTML 대량 삭제 원하시면 지시 부탁드립니다.
