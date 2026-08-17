# 대시보드 — 운영/관리 (ops)

> ## ⛔ 삭제 완료 (2026-08-17, U-i) — 아래 본문은 역사 기록이며 현행이 아닙니다
> - **라이브 UI = 데스크 :9103**(`scripts/ops/crypto_desk.py` + `desk_ui.html`). 데이터는
>   `dashboard/crypto_reader.py` 를 **인프로세스로 직독**하므로 :9102 웹서버는 필요 없습니다.
> - `dashboard/app.py`·`dashboard/templates/`·`dashboard/codemap.html` 은 **삭제됐고**,
>   `ctl` 의 `dash`/`all` 타깃과 `--with-dash` 옵션도 함께 사라졌습니다. fastapi/uvicorn 의존도
>   `pyproject.toml` 에서 제거했습니다.
> - 마지막까지 남았던 미이관 패널 2개(LLM 청산복기 집계 `ollama_reviews`, 관리 섀도우 비교
>   `manage_shadow`)는 데스크 `GET /api/llm/reviews` + **자가발전 페이지**로 이관됐습니다.
> - `dashboard/crypto_reader.py` 는 **삭제 대상이 아닙니다**(데스크의 데이터 계층).
> - 본문에 나오는 `trade/infra/ops/*`·`crypto_dashboard.v2` export 는 2026-07-20 V2 purge
>   (`5dbc104`)로 소멸했습니다. 현재 대시보드가 읽는 것은 V3 durable store(`mode=ro`)입니다.

## 무엇인가
봇 상태·PnL·엔진·**진입 생각과정(observe_panel)**을 시각화. 봇이 `crypto_dashboard.v2` JSON 1개를
export → 웹 UI가 passthrough 렌더.

## 코드 위치 (SSOT)
| 조각 | 파일 |
|---|---|
| JSON 빌더(권위) | `trade/infra/ops/crypto_dashboard_state.py` (`build_crypto_dashboard_state`) |
| 마켓데이터 fetcher | `trade/infra/ops/crypto_dashboard_fetch.py` (mainnet 공개 가격 — testnet 잔고 조회는 2026-07-17 은퇴) |
| 엔진 taxonomy | `trade.strategy.registry` (구 `crypto_engine_taxonomy` W2-S2 통합 — 별도 파일 소멸) |
| 산출물 | `data/crypto_dashboard.json` (봇 스캔마다 재생성 · path SSOT=`Settings.crypto_dashboard_path`) |
| 실행(기동) | `python3 -m dashboard.app` (자동기동 스크립트 은퇴 — engine/ 트리 소멸) |
| 웹 UI (1순위) | **`dashboard/`** — FastAPI `dashboard/app.py` · 리더 `dashboard/crypto_reader.py` · 템플릿 `dashboard/templates/index.html` · **포트 9102** |
| observe_panel 렌더 | 동 템플릿 `observePanelCard` (JS) |
| (레거시 참고) | STOCKBOT_V3 9101 passthrough — crypto 전용 UI는 **9102가 권위** |

## 실행
- JSON 갱신: **봇 재시작** 또는 export daemon(스캔마다). 코드 변경은 봇 재시작 전 라이브 미반영.
- 웹 (CRYPTO 전용):
  ```bash
  python3 -m dashboard.app
  # → http://127.0.0.1:9102
  open http://127.0.0.1:9102
  ```
- 비주얼: `flow_V2/PIPELINE_FLOW_MAP.html` 과 같은 톤(다크·cyan/teal·mono KPI). UI only — 주문/리스크 경로 없음.
- **탭 (5탭 · index.html `#tabnav` SSOT):**
  - `브리핑`(cryptoBrief) — 시장 브리핑(미장·매크로/실적/소셜 이벤트) · daily_bias · desk_brief(LLM 해석)
  - `트레이딩`(cryptoTrade) — 운영 상황판 · **보유 포지션 히어로 카드** · 라이브 시나리오 큐(생애 스토리+조기 손실컷) · 진입 사이징 근거 · 뉴스
  - `성과`(cryptoPerf) — PnL 요약·KPI · 실현 P&L 흐름 · 성장 추세(TWR/롤링R/낙폭) · 최근 청산
  - `관찰`(cryptoObserve) — focus 6 사고보드(가설·A/B/C·enter1/2 도면) · 라이브 큐 · 차트
  - `시스템`(cryptoCore) — kill/export age · alerts · 차단 TOP · 검토 대기 · RS/레짐 · 실험·진단(changelog/epoch/GateAB/Paired · edge · 엔진 인벤토리)
- 헤더 배지: loop · **export age(STALE>15m)** · kill · open pos count
- 사고과정 데이터: `entry_decisions.jsonl` → `build_observe_panel` (plan/plan_brief/manage_brief) · 보유 카드에 manage would 합성
- **집중관찰 본체 (2026-07-16):** HTF 베이스 캐시 `data/observe/symbol_base/{SYM}.json` (`symbol_base_context`, TF별 TTL/봉마감) + 카드 하단 유력 전략 오버레이. 대시보드 reader(`crypto_reader`)가 **요청마다 베이스 디스크 합성**(export 시각과 무관).
- 실행: `python3 -m dashboard.app` → http://127.0.0.1:9102 · 봇 export 루프가 `crypto_dashboard.json` 갱신

## ⚠️ 주의 / 알려진 이슈
- **V2(9000, `pnl_server.py`)는 DEPRECATED** — 건드리지 말 것(crypto 로직 이중구현 함정). crypto 전용 UI 권위=**9102**(`dashboard/`).
- **observe_panel(생각과정) 데이터 소스 = `data/entry_decisions.jsonl`**(최신 스캔 후보). 실제 발사는
  `data/state/scenario_queue.json`(시나리오 큐) — 두 스트림이 달라 "헤더 신호 ≠ 보유 포지션"으로 보일 수 있음.
  재연결 작업 = SYSTEM_REBUILD_EXECUTION_PLAN.md Phase 1.9/4. ([[project_scenario_queue_audit]])
- 메모리: [[project_dashboard_arch]] (V3=권위·V2=deprecated).

## 상태 (2026-06-14)
가동 중(JSON export). observe_panel ↔ scenario_queue 재연결은 재설계 Phase 1.9(대시보드 조기) 대기.

## 대시보드 백로그 — V3 cutover 시 이행 요구사항 (2026-07-19 세션 감사)

> **핵심 도리(대표님 2026-07-19):** 대시보드 = **봇 사고의 거울**. 봇이 매매할 때 읽고 해석한 것·행동한 것을
> 그대로 보여주고 근거를 제시한다. 봇 로직과 다른 임의 재판정·훈수 금지(해석 = 봇 판독 인용 or 산술 사실만).
> 이 도리로 해석 레이어(.interp) 재정렬 완료 — V3 대시보드도 동일 원칙.
> **V2 봇↔대시보드 정밀 연결은 여기서 동결** — V3 완성 후 V3 판정 레코드를 직접 읽는다.

### A. 확인된 표시 결함 (V2 현재 — V3 UI에서 반복 금지)
1. **시나리오 브리핑 잘림** — 포지션 카드 `.plan-box{max-height:220px;overflow:auto}` (index.html:429):
   카드 안 이중 스크롤이라 사실상 두 줄 뒤 안 보임. 봇의 진입 도면 전문이 가장 중요한 근거인데 잘림.
   → V3: 판정 전문은 접기(fold)로 전체 노출, 이중 스크롤 금지.
2. **미실현 합계 정직성** — `Number(x)||0` 집계(index.html:2043)가 가격 미산출(None)을 0으로 흡수
   → 개별 카드 "—"인데 합계 "+0.0000" 모순. → 미산출 있으면 합계도 "부분 합계(n/N)" 명시.
3. **관리 사고 공백** — 카드 "관리 would 로그 대기"가 오래 지속(AVAX 사례). 관리 판단 로그가 비면
   거울에 비칠 사고 자체가 없음 → V3 ManageFrame 이 스캔마다 판정 레코드를 남겨야 해소.
4. **차트 소스 이원화** — 캔들=testnet klines(crypto_reader.py:37 `testnet.binancefuture.com`),
   포지션 PnL=mainnet. testnet 키 은퇴(2026-07-17)와도 모순 → V3: mainnet 단일.
5. **observe 사고보드 ↔ scenario_queue 이원화** (위 '알려진 이슈' 기존 기재) — V3 는 판정 스파인이
   단일 소스이므로 원천 해소되어야 함.

### B. 내용 부실 (있으면 좋을 것 — V3 데이터로 채움)
1. **진입 근거 카드 부재** — "왜 이 진입인가"(엔진 합의·EV·p_win·Kelly 비중·RR·게이트 통과 내역)가
   fire-time 에 기록 안 됨(executor 계산 후 소실). → **V3 요구: 진입 판정 레코드 영속**
   {decision_id, rr, p_hat, kelly_pct, size_mult, 게이트별 판정}. (별도 세션 task_a453bf1c 진행 중)
2. **왜 안 들어갔나(스킵 근거)** — 차단 사유 집계(top_block_reasons)만 있고 후보별 스킵 스토리 없음.
   → V3: 후보→시나리오→발화 퍼널의 후보별 판정 사유(주식봇 intake_funnel + reasoning_feed 동형).
3. **성과 티어시트 미달**(주식봇 대비) — R-멀티플 히스토그램·월별/일별 히트맵·SQN·셋업별 기대값 없음.
   → reader 계산으로 추가 가능(V2 데이터로도 가능하나 V3 정산 스키마 확정 후 일괄).
4. **청산 근거** — 최근 청산 내역에 exit_reason 은 있으나 "그 시점 봇이 본 것"(트리거된 관리 룰·
   당시 R·MFE/MAE)이 없음 → V3 lifecycle 종결 레코드에서 직접.
5. **엣지 스트립**(funding·OI Δ·LSR·CVD per symbol) — P1 보류분. 크립토 고유 차별화.
6. **청산 거리 게이지** — 레버리지 봇의 포지션 카드에 청산까지 버퍼%(liq gate 가 이미 계산).

### C. V3 대시보드 데이터 계약 요구 (cutover 시 스냅샷 builder 가 읽을 것)
- **원칙: 대시보드 전용 재계산 금지 — V3 판정 레코드(사실)를 그대로 노출.** V3 는 ManageFrame·
  lifecycle 7상태·RiskApproval·EdgeRiskPolicy 등 구조화 판정을 이미 생산하므로, 각 판정에
  {ts, 입력 사실, 판정, 근거 문자열} 이 영속되면 대시보드는 읽기만 한다.
- 유지·재사용: 시장 브리핑 계열(market_brief 5분 루프·daily_bias·news·desk_brief LLM)은 봇 로직과
  독립된 관측 레이어라 V3 에서 그대로 이식 가능. 해석(.interp) 렌더도 원칙 재사용.
- 세션 산출 스크린샷·검증 로그 = 이 세션 대화 + pipeline/results (필요 시 결과 파일 추가).
