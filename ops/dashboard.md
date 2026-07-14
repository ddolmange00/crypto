# 대시보드 — 운영/관리 (ops)

## 무엇인가
봇 상태·PnL·엔진·**진입 생각과정(observe_panel)**을 시각화. 봇이 `crypto_dashboard.v2` JSON 1개를
export → 웹 UI가 passthrough 렌더.

## 코드 위치 (SSOT)
| 조각 | 파일 |
|---|---|
| JSON 빌더(권위) | `engine/infra/ops/crypto_dashboard_state.py` (`build_crypto_dashboard_state`) |
| 엔진 taxonomy | `engine/infra/ops/crypto_engine_taxonomy.py` |
| 산출물 | `data/crypto_dashboard.json` (봇 스캔마다 재생성) |
| 자동기동 | `engine/infra/ops/dashboard_autostart.py` · `scripts/aibrain_dashboard.py` · `scripts/install_dashboard_hook.sh` |
| 웹 UI (1순위) | **`dashboard/`** — FastAPI `dashboard/app.py` · 템플릿 `dashboard/templates/index.html` · **포트 9102** |
| observe_panel 렌더 | 동 템플릿 `observePanelCard` (JS) |
| (레거시 참고) | STOCKBOT_V3 9101 passthrough — crypto 전용 UI는 9102가 권위 |

## 실행
- JSON 갱신: **봇 재시작** 또는 export daemon(스캔마다). 코드 변경은 봇 재시작 전 라이브 미반영.
- 웹 (CRYPTO 전용):
  ```bash
  python3 -m dashboard.app
  # → http://127.0.0.1:9102
  open http://127.0.0.1:9102
  ```
- 비주얼: `flow_V2/PIPELINE_FLOW_MAP.html` 과 같은 톤(다크·cyan/teal·mono KPI). UI only — 주문/리스크 경로 없음.
- **탭 (2026-07-14 개편):**
  - `01 PnL · 포지션` — **보유 포지션 히어로 카드** · KPI · P&L 곡선 · 최근 청산 (성장 차트는 접기)
  - `02 종목 관찰` — focus 6 사고보드(가설·A/B/C·enter1/2 도면) · 차트
  - `03 헬스` — kill/export age · alerts · 차단 TOP · 검토 대기 · RS/레짐
  - `04 실험·진단` — changelog/epoch/GateAB/Paired · edge · 엔진 인벤토리 · gate/AI/shadow/queue
- 헤더 배지: loop · **export age(STALE>15m)** · kill · open pos count
- 사고과정 데이터: `entry_decisions.jsonl` → `build_observe_panel` (plan/plan_brief/manage_brief) · 보유 카드에 manage would 합성
- 실행: `python3 -m dashboard.app` → http://127.0.0.1:9102 · 봇 export 루프가 `crypto_dashboard.json` 갱신

## ⚠️ 주의 / 알려진 이슈
- **V2(9000, `pnl_server.py`)는 DEPRECATED** — 건드리지 말 것(crypto 로직 이중구현 함정). 권위=V3 9101.
- **observe_panel(생각과정) 데이터 소스 = `data/entry_decisions.jsonl`**(최신 스캔 후보). 실제 발사는
  `data/state/scenario_queue.json`(시나리오 큐) — 두 스트림이 달라 "헤더 신호 ≠ 보유 포지션"으로 보일 수 있음.
  재연결 작업 = SYSTEM_REBUILD_EXECUTION_PLAN.md Phase 1.9/4. ([[project_scenario_queue_audit]])
- 메모리: [[project_dashboard_arch]] (V3=권위·V2=deprecated).

## 상태 (2026-06-14)
가동 중(JSON export). observe_panel ↔ scenario_queue 재연결은 재설계 Phase 1.9(대시보드 조기) 대기.
