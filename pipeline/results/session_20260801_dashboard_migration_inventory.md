# 세션 결과 — 대시보드→앱 이식 전수 판정표 (2026-08-01, A-트랙 SSOT)

> 대표님 확정: "대시보드 기능 거의 다 앱에 — 단 복붙 아니라 최적화·변형·감축." 아래 표가 이식 큐의 SSOT.
> 집계: 완료 12 · 유지 1 · 변형 24 · 폐기 22 + 미배선 발견 3건(funnel 로그파싱→scan_disposition store 전환 기회 · chart 마커 죽은 소스→shadow_account_fills 재배선 · risk_decisions 미표시).

## 조사 범위 (실파일 확인)

- `/Users/ljm/CRYPTO_PROJECT/dashboard/app.py` (전문 178줄) · `/Users/ljm/CRYPTO_PROJECT/dashboard/templates/index.html` (4000줄+ 중 마크업 전량 600–1002 + painter 전수 grep + 핵심 painter 정독) · `/Users/ljm/CRYPTO_PROJECT/dashboard/crypto_reader.py` (5560줄, 함수 목록 전수 + 소비 지점 정독)
- `/Users/ljm/CRYPTO_PROJECT/scripts/ops/crypto_desk.py` · `/Users/ljm/CRYPTO_PROJECT/scripts/ops/desk_ui.html` (앱 현재 구현 전량)
- 실디스크 store 존재 확인: `Glob data/**/*.sqlite3` (아래 판정의 "생산자 살아있음" 근거). **행 수는 미확인**(sqlite 실행 도구 없음) — "데이터가 들어있다"가 아니라 "파일이 존재한다"까지만 확인했습니다.

핵심 전제 2개(실측):
1. `data/crypto_dashboard.json` **부재** (`Glob data/*.json` → 0건) → `CryptoReader.state()`는 항상 `_offline_state()` (crypto_reader.py:5272, :4860), `data_source.available=False`. 즉 `/api/crypto`의 V2 서브트리(`status·system·pnl·engines·diagnostics·analysis(gates/shadow/queue/policy_lab)·review_queue·session·guards_state·daily_bias·freq_kill·chart_markers`)는 **전부 죽은 값**입니다.
2. 단, `_offline_state()` 안에서도 `observe_panel`·`news`·`market_brief`·`desk_brief`·`analysis.reviews`·`analysis.ai`는 **V3 원장을 새로 직독해 채워 넣습니다**(crypto_reader.py:4897, 4922, 4927, 4928, 5261-5263). 이 6개는 "죽은 V2 유물"이 아닙니다 — 오판하기 쉬운 지점입니다.

---

## 단일 판정표

### A. 브리핑 탭 (index.html:634-664)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| 미장 스냅샷 (`mbUs`) SPY/QQQ/VIX/DXY/10Y + 세션상태 | 라이브 (macro_observations.sqlite3 존재) | 변형 | 브리핑 | `crypto_reader.py:4707 _build_market_brief` → `state()["market_brief"]["us_indices"]`; 원천 `_read_v3_macro:4424` | 9필드 중 앱은 4~5개(SPY·QQQ·VIX·10Y·세션)로 축약. `vix_level_source`(realtime/fred_daily) 라벨은 반드시 유지 — 안 붙이면 이틀 전 값이 현재값으로 오독됩니다(reader:4760-4762 실사고 주석) |
| 다가오는 일정 (`mbUpcoming`) FOMC/CPI/NFP | 라이브 (순수 계산, 저장 불필요) | 유지 | 브리핑 | `crypto_reader.py:4519 _build_upcoming_macro_events` (봇 `auto_trade.observe.macro_calendar.all_events` 직호출) | KST 변환 완료. 앱에 1줄 리스트로 그대로 |
| 매크로 달력 위젯 (`mbCalendar`) 월 그리드 | 라이브 | 폐기 | — | `crypto_reader.py:4553 _build_macro_calendar` | 위 "다가오는 일정"과 동일 SSOT의 중복 표현. 달력 그리드는 앱 화면비에 과함 |
| AI 데스크 해석 (`dbBody`) | 조건부 라이브 (ollama_desk_brief.sqlite3 **파일 존재**, 행 미확인) | 변형 | 브리핑 | `crypto_reader.py:4806 _build_desk_brief` / `:4827 _read_ollama_desk_brief` | 앱 브리핑이 이미 "한국어 문장" 포맷 → 이 LLM 서사와 형식이 겹침. `caveats`(봇 매매 미사용) 라벨 필수 |
| 봇 방향 컨텍스트 (`mbBias`) | **죽음 — 설계상 생산자 없음** | 폐기 | — | `crypto_reader.py:4911-4921` blank_reason | V3는 사전 방향 판독을 하지 않습니다(방향=setup 주도). 이식하면 영구 빈칸 |
| 소셜·헤드라인 (`mbSocial`) | 조건부 (social_observations.sqlite3 존재, 행 미확인) | 폐기 | — | `crypto_reader.py:4661 _read_social_feed` | 봇 매매 미사용 관측 피드. 앱 페이지 예산 대비 가치 낮음 |
| 주요 뉴스 (`newsList`) | 라이브 (news_observations.sqlite3 존재) | 변형 | 브리핑 | `crypto_reader.py:4466 _build_news_panel` | 상위 5건으로 축소. 헤드라인 UNTRUSTED → escape 유지, 링크 자동이동 금지 |

### B. 트레이딩 탭 (index.html:666-698)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| 봇 상태 — 킬 박스 (`v3KillBox`) | 라이브 | **완료** | 자동매매 | `crypto_reader.py:5374 v3_status()["kill"]` / `_read_v3_kill:2535` → `crypto_desk.py:459` | 앱 `desk_ui.html:324-329`. `available=false`를 "비활성"으로 칠하지 않는 계약 이미 이식됨 |
| 봇 상태 — 레인 심장박동 (`v3LiveCells`) 5레인 | 라이브 | **완료** | 자동매매 | `_read_v3_liveness:2622` (signals 정의 :2675-2696) → `desk_ui.html:336-340` | |
| 봇 상태 — 오늘 산출량 (`v3LiveInterp`) KST 게이트/체결/관리 0건 경보 | 라이브 | **변형(미이식)** | 자동매매 | `_read_v3_liveness:2698-2722` `today.{gate_decisions,fills,manage_decisions,kst_date}` | 앱 `/api/trade`가 `liveness` 전체를 이미 넘기는데 UI가 `signals`만 씁니다 — **소비자 미배선**. "오늘 0건"은 봇 정지 조기경보라 우선 이식 권장 |
| 운영 상황판 — V3 셀 3종(봇 판정 레짐 · 게이트 승인/거절 · 시나리오 큐) | 라이브 | 변형 | 자동매매 | `v3_status()["gate_telemetry"].by_regime/by_decision` (`:2753`), `["scenarios"].by_state` (`:960`) | 3셀만 KPI 스트립으로 |
| 운영 상황판 — V2 셀 7종(세션 진입허가·증거금·동시보유·상관차단·중복차단·킬빈도·오늘의 방향성) | **죽음** | 폐기 | — | `_offline_state:4900-4926` session/guards_state/freq_kill 전부 `None` | 생산자 purge. 이식 시 전부 빈칸 |
| 현재 보유 포지션 (`ctOpenPos`) — 카드형: 평단→현재·미실현·ROE·live SL/TP·도면 SL·2차 진입 계획·관리 사고 | 라이브 | 변형 | 자동매매 | `v3_account()["open_positions"]` (`:5483`), 마크 부착 `_read_v3_marks:875` + `_apply_observed_mark:915`, 도면 `_attach_position_plans:1358`, 도면 서술 `_plan_brief_text:1304` | **앱은 6열 표(`desk_ui.html:332-335`)로 축소 이식됨 = 부분 완료.** 빠진 고가치 필드: `unrealized_pnl_usdt`·`roe_pct`·`mark_source`·`hold_min`·`plan.add_plan`(2차 진입)·`manage_brief`. 미실현/ROE는 "표시 합성"(봇 판정 아님) 라벨 동반 필수(index.html:3199) |
| 라이브 시나리오 큐 (`ccLiveQueue`) — 대기/근접/발화 leg + 진입밴드·SL·TP·무효화·TTL | 라이브 | 변형 | 관찰(신규) | `v3_status()["scenarios"]` = `_read_v3_scenarios:960`, 행 스키마 `:1080-1111` | 봇이 "지금 뭘 노리는가"의 SSOT. 앱에는 심볼별 1줄(전략·방향·진입밴드·SL·TP1·TTL·상태)로 압축 |
| 최근 진입 게이트 판정 (`evList`) + 누적 거절 사유 막대 | 라이브 | 변형 | 자동매매 | `_read_v3_gate_telemetry:2753` (`recent` :2814-2833, `by_reason` :2781) | "왜 진입이 0인가"의 유일한 라이브 답. 최근 8행 + 최빈 사유 3개로 축소 |

### C. 성과 탭 (index.html:701-789)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| 일일 종합 복기 — 오늘 성적 KPI 6종 | 라이브 | **완료** | 브리핑 | `daily_review():5522` → `graded.today` (`_daily_review_graded:4985`) → `crypto_desk.py:152-170` | 앱이 한국어 문장으로 조립 완료 |
| 일일 복기 — 심볼별 성적 (`drBySymbol`) | 라이브 | 변형 | 브리핑 | `graded.today.by_symbol` | 앱 미이식. 표 4열로 추가 권장 |
| 일일 복기 — 놓친 것 (`drMissed`) 0진입 종목 + abstain/reject 상위 | 라이브 | **완료(단, 소스 개선 대상)** | 브리핑 | `daily_review()["missed"]` ← `_daily_funnel_from_log:5137` (**로그 파싱**) → `crypto_desk.py:185-199` | 아래 "발견 1" 참조 — 로그가 아닌 durable store로 갈아탈 기회 |
| 일일 복기 — 반복 패턴 (`drPatterns`) | 라이브 | **완료** | 브리핑 | `_daily_repeat_patterns:5210` → `crypto_desk.py:201-207` | |
| 일일 복기 — 아쉬운 청산 상세 (`drRegretItems`) | 라이브 | 변형 | 성과 | `graded.today.regret_items` (symbol·regret_label·realized_net_r·markout_final_r·closed_at) | 앱 미이식. "먹을때 크게" 캠페인 추적 지표라 가치 높음 |
| 일일 복기 — 최근 7일 (`drRecent`) | 라이브 | **완료** | 브리핑 | `graded.recent_days` → `crypto_desk.py:209-213`, `desk_ui.html:311-314` | |
| PnL·손익 요약 (`ctKpis`) 8 KPI | 라이브 | **완료(축소)** | 성과 | `v3_account()["account"]` (`:2232`) + `["summary"]` (`:2249`) → `crypto_desk.py:121-136` | 앱은 4카드. 미이식: 누적 수익률(balance/seed−1)·오픈 수·먼지 제외 총청산수. **먼지(dust) 구분은 반드시 유지** — 미구분 시 승률이 1%로 왜곡됩니다(index.html:2409 주석) |
| 실현 P&L 흐름 (`ctPnlChart`) 일/주/월 토글 | 라이브 | 변형 | 성과 | `v3_account()["daily"]` (`:2184-2193`) | 아래 차트 구조 상세 §1 |
| 시가평가 자산곡선 (`ctMtmChart`) + KPI 4 + 재구성 검증 | 라이브 | 변형 | 성과 | `v3_account()["mtm"]` ← `_build_mtm_equity:582`, curve point `:741-750`, meta `:844-866` | 곡선 2선은 유지, `reconstruction_check` 표는 접기(fold)로. 아래 §2 |
| 성장 추세 3차트 (`ctGrowthTwr`/`Roll`/`Uw`) | 라이브 | 변형 | 성과 | `v3_account()["growth"]` ← `_build_growth:367` | 3개 중 **낙폭(underwater)만 유지** 권장 + BTC 대비 알파는 숫자 1개로. 아래 §3 |
| 최근 청산 내역 (`ctTrades`) + 먼지 접기 | 라이브 | **완료(축소)** | 성과 | `v3_account()["exits"]` → `crypto_desk.py:112-120`, `desk_ui.html:369-371` | 앱 미이식: `is_dust` 분리(`dust_meta:2263`), **청산 복기 셀**(`reviewCell` index.html:3234 ← `_exit_verdict_card:1553`·`_read_exit_verdicts_by_position:1617`). 복기 verdict는 봇 자체 판정이라 가치 큼 |

### D. 관찰 탭 (index.html:792-826)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| V3 라이브 관측 (`v3ObsTable`) — 심볼별 마크가·OI·테이커비율·펀딩·신선도 | 라이브 | 변형 | 관찰(신규) | `v3_status()["observations"]` = `_read_v3_observations:2845` | NULL을 0으로 채우지 않는 계약 유지 |
| **종목 관찰·집중관찰 (`ccObservePanel`)** — 심볼 카드 = ⓪관찰(현재가·국면·ADX·Hurst·ATR%ile·VPVR 지지/저항/POC·데이터건강·오버레이) + 시나리오 있으면 전략/thesis/도면/RR/근거 + SVG 사다리 | 라이브 | 변형(핵심 이식) | 관찰(신규) | `state()["observe_panel"]` ← `_v3_observe_panel:3907`; 관찰 원장 `_read_v3_observation_snapshots:2480` + `_observation_story:2403`; 카드 렌더 `index.html:1144 observePanelCard`, 관찰 블록 `index.html:1265 obsBlock`, SVG 사다리 `index.html:1200 ladder` | **③ 질문 답: 심볼별 관측 UI는 이미 있습니다.** `observation_snapshots.sqlite3`를 소비하는 유일한 표면이며 focus 6종을 넘어 봇이 본 전 심볼(`card_order`)을 그립니다. SVG 사다리(240×160, 지지/저항/VPVR/진입/SL/TP/현재가)는 앱 화면에서 가장 값어치 있는 이식 대상 |
| 진입 위치 차트 (`ecChart`) 캔들 + 진입/청산 마커 | **반쪽 죽음**: 캔들=라이브(mainnet klines), **마커=죽음** | 변형 | 관찰(신규) | `chart():5311` → `_fetch_mainnet_klines:3662` (라이브) / 마커 `state()["chart_markers"]` = **항상 `{}`** (`_offline_state:4896`) | 아래 "발견 2" — 마커는 V3 `shadow_account_fills`로 재생 가능(현재 미배선). 심볼 셀렉트도 `chart_markers` 키에서 뽑아 항상 빈 목록 |

### E. 시스템 탭 (index.html:829-937)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| 헬스 스트립 (`ccSysStrip`) | 라이브 | 폐기(중복) | — | `v3_status()["liveness"]` | 자동매매 페이지 봇상태와 동일 데이터 |
| 알림 카드 (`ccAlerts`) | **죽음** | 폐기 | — | `alerts():5300` → offline은 `crypto_offline` 1건 고정(`:4892`) | |
| 진입 차단 TOP (`ccBlocks`) | 라이브 | 폐기(중복) | — | 위 `evList`와 동일 `gate_telemetry` | 자동매매의 게이트 판정 패널로 통합 |
| 차단 기회비용 (`ccGhosted`) | **죽음** | 폐기 | — | `diagnostics` = `_offline_diagnostics:4191` 전부 빈값 | |
| 셀 졸업 현황 (`v3CalBody`) | 라이브 | 변형 | 자동매매(접기) | `v3_status()["calibration"]` = `_read_v3_calibration:2901` | 현재 "졸업 0 + 사유"가 정상 상태. 1줄 요약으로 축소 |
| 검토 대기열 (`ccReviewQueue`) | **죽음** (`review_queue: []`) | 폐기 | — | `_offline_state:4898` | |
| 상대강도·레짐 (`ccRs`/`ccRegime`) | **죽음** | 폐기 | — | `_offline_diagnostics:4197-4200` | 단 RS는 실코드 `strategy` 층에 별도 존재 — 대시보드 소스만 죽은 것 |
| V3 관리 판정 저널 (`ccV3Decisions`) | 라이브 | 변형 | 자동매매 | `v3_decisions():5335` ← `_read_v3_decisions:132`, 뷰 `_v3_decision_view:104` | 최근 10건, 포지션 카드 하위 접기로 |
| 변경일지·epoch·게이트 A/B·Paired Challenger | **죽음(shell)** | 폐기 | — | index.html:866-888 주석 = 생산자 삭제 명시 | |
| 차별화 엣지 관측 (`ccEdgeObserve`) | **죽음(shell)** | 폐기 | — | index.html:890-900 | |
| 진입 엔진 인벤토리 (`ctEngines`) | **죽음(shell)** | 폐기 | — | index.html:901-916 | V3 로스터는 코드 레지스트리 |
| ① Gate Blocking (`cdGates`) | **죽음** | 폐기 | — | `_offline_analysis:4206` | |
| ② AI Native Actions (`cdAi`) | 조건부 (ollama_manage_shadow.sqlite3 존재) | 폐기 | — | `_read_ollama_manage_shadow:4307` | 봇 밖 LLM 논평·매매 미반영. 앱 우선순위 밖 |
| ③ Shadow Block Performance (`cdShadow`) | **죽음** | 폐기 | — | `_offline_analysis:4224` | |
| ④ Backtest Queue / ⑤ Policy Lab | **죽음** | 폐기 | — | `_offline_analysis:4223,4234` | 앱 백테스트 페이지는 별개 신규 설계(Replay Lab) |
| ⑥ AI 매매 복기 (`cdReviews`) | 조건부 (ollama_reviews.sqlite3 존재) | 폐기 | — | `_read_ollama_reviews:4244` | 봇 복기(exit_reviews)가 성과 페이지에 이미 들어가므로 중복 |

### F. 관리자 탭 (index.html:944-1001)

| 패널 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 (file:line) | 비고 |
|---|---|---|---|---|---|
| 프로세스 감시 (`admProcDetail`) 봇·대시보드·claude 세션 전수 + pid + 가동시각 | 라이브 | **완료(축소)** | 자동매매 | `v3_admin()["processes"]` = `_process_probe:3300` (분류 `_classify_processes:3179`, claude 세션 `_find_claude_sessions:3137`) | 앱은 `bot.verdict`만(`desk_ui.html:343`). 대시보드 프로세스 항목은 앱 자체가 대체하므로 축소 정당 |
| 재발 감사 (`admAudit`) 항목별 판정기준·신호 | 라이브 | **완료(축소)** | 자동매매 | `v3_admin()["recurrence"]` ← `_audit_dust_fills:3360`·`_audit_log_signals:3432`·`_audit_kill_latch:3532` | 앱은 `verdict` 1줄만(`desk_ui.html:349`). "재발 있음"일 때 어느 항목인지 펼치기 필요 |
| 시스템 건강 (`admKill`/`admLanes`) | 라이브 | **완료** | 자동매매 | `v3_admin()` | |
| 실시간 로그 (`admLogView`) 파일/레벨/키워드/줄수/자동스크롤 | 라이브 | 변형 | 자동매매(신규 배선) | `logs():5476` ← `_read_log_tail:3010`, 경로 allowlist `_log_path:3000`, 마스킹 `_mask_secrets:2993` | **앱 미배선**(`crypto_desk.py`에 `/api/logs` 라우트 없음). 필터는 레벨만 남기고 축소 |
| 구현 상태 (`admImpl`) | 라이브 | 폐기 | — | `_implementation_status:3586` | 파일·테이블 실존 검사. 운영 화면 아님 |

### G. 헤더/공통

| 요소 | 현 상태 | 판정 | 앱 페이지 | 데이터 경로 | 비고 |
|---|---|---|---|---|---|
| 헤더 pill 4종 (crypto/export/kill/pos) | kill·pos 라이브, export pill=죽은 소스 표시용 | **완료(부분)** | 홈 | `crypto_desk.py:437 /api/status` → `desk_ui.html:256 renderStatus` | 앱은 봇/KILL/포지션 3개. `export pill`은 폐기(대시보드 은퇴로 의미 소멸) |
| 10초 자동갱신 + pause/refresh + 값 변화 flash | 라이브 | 변형 | 전 페이지 | `index.html:1008 flashChanges`, `:3888 tickRefresh` | 앱은 홈만 7초 폴링(`desk_ui.html:270`). 페이지 열려 있을 때만 폴링하는 대시보드 패턴(`adminTabActive:2993`) 이식 권장 |

---

## 성과 차트 4종 — 데이터 시리즈 구조 상세 (①번 질문)

전부 단일 엔드포인트 `v3_account()` (crypto_reader.py:5483) 안의 서로 다른 블록입니다. 앱은 `crypto_desk.py:107`에서 이미 `_reader().v3_account(15)`를 호출하지만 `account/summary/exits`만 꺼내 쓰고 `daily/growth/mtm`은 **버리고 있습니다**(소비자 미배선).

### §1 `ctPnlChart` — 실현 P&L 흐름 (막대 + 누적선)
- 소스: `v3_account()["daily"]` — 생성 `crypto_reader.py:2184-2193`
- 원소: `{date: "YYYY-MM-DD", pnl: float(그날 순실현 USDT), cumulative: float(누적), count: int(청산 건수), segment?: "v2"|"v3"}`
- `segment`는 V2 곡선을 앞에 붙였을 때만 존재(`:2220-2228`). V3 구간의 `cumulative`는 V2 끝점만큼 **오프셋되어 덮어쓰기**됩니다(:2224) — 성장률 계산에 이 배열을 쓰면 안 됩니다(그래서 `growth`는 stitch 前에 산출, :2210-2218 주석).
- 부가: `["curve_meta"] = {boundary:"v2_v3", cutover_date, v3_start_date, v2_stitched, note}` (`:2277`)
- 프론트 집계: `aggregatePnl(series, grain)` (index.html:2582) — 주/월은 `pnl` 합산 + `cumulative`는 마지막 값 채택.
- **앱 권장**: 일별 단일 grain, 막대(pnl) + 라인(cumulative) 2 dataset. 주/월 토글은 표본이 쌓이기 전까지 가치 없음 → 축소.

### §2 `ctMtmChart` — 시가평가 자산곡선 (실현+미실현)
- 소스: `v3_account()["mtm"]` — 생성 `_build_mtm_equity` (crypto_reader.py:582), 반환 `:867-872`
- `mtm.curve[]` 원소 (`:741-750`):
  `{ts: ISO8601, equity: float, realized_equity: float(현금만), unrealized: float, equity_pct: float(시드 대비 %), realized_pct: float, drawdown_pct: float, mark_gap: bool}`
- `mtm.meta` (`:844-866`): `available, reason, points, seed, final_equity, final_equity_pct, final_realized_pct, unrealized_now, max_drawdown_pct, realized_basis_max_drawdown_pct, drawdown_gap_pp, mark_gap_points, starts_at, ends_at, first_fill_at, grid_step_sec, coverage_note, equity_formula_source, drawdown_note, labels{equity, realized_equity, unrealized}`
- `mtm.twr` (`:826-842`): `{computable: bool, value_pct: float|None, external_flow_residual, verdict: str, basis, window_start, window_end}` — TWR은 "입출금 실측 0"일 때만 계산 가능으로 표기. **판정 문장(`verdict`)을 앱이 재작성하지 말고 인용**해야 합니다(리더가 이미 내린 판정).
- `mtm.reconstruction_check` (`:789-815`): `{verified: bool, tolerance: 1e-6, positions[]{position_id, recon_qty, live_qty, qty_residual, recon_entry, live_entry, entry_residual, match}, cash{reconstructed, durable, residual, ok, durable_source}, equity{...,note}, note}`
- 격자 상수: 최소 300초 스텝·최대 600점(`:484-485`).
- **앱 권장**: 2선(equity_pct 실선 + realized_pct 점선) + KPI 3(시가평가 자산·미실현 현재·최대낙폭). `reconstruction_check`는 "검증됨/검증 실패" 배지 1개로 축약하고 상세는 접기 — **다만 `verified=false`면 곡선 위에 경고를 띄워야 합니다**(reader:813 문구 그대로).

### §3 `ctGrowthTwr` / `ctGrowthRoll` / `ctGrowthUw` — 성장 추세 3분할
- 소스: `v3_account()["growth"]` — `_build_growth` (crypto_reader.py:367), 반환 `:436-459`
- `growth.curve[]` (`:394-399`): `{date, realized_cum, equity(=seed+cum), growth_pct}` → **TWR 아님**(이름 주의, `meta.not_twr_note`)
- `growth.rolling_net_r[]` (`:411-422`): `{idx: int(누적 청산 순번), ts: ISO, rolling_net_r: float}` — 창 20(`_GROWTH_ROLL_WINDOW`), **표본<20이면 빈 배열**(짧은 창으로 몰래 대체 금지, index.html:2716)
- `growth.underwater[]` (`:402`): `{date, drawdown_pct}`
- `growth.benchmark_btc[]`: `{date, btc_cum_pct, ...}` — `_read_v3_btc_daily_pct:302` (관측 마크 기반). 없으면 `meta.alpha_blank_reason`
- `growth.meta` (`:443-458`): `{label, not_twr_note, seed, growth_final_pct, max_drawdown_pct, btc_final_pct, alpha_vs_btc_pct, alpha_blank_reason, n_trades_net_r, rolling_window, rolling_ready, dust_excluded, dust_fraction, scope}`
- **주의(중복 판정 근거)**: `growth.curve.growth_pct`(실현만)는 `mtm.curve.realized_pct`와 **같은 축의 동일 정보**입니다. 앱에서 §2를 이식하면 §3의 좌측 차트는 중복 → 폐기. 남길 것은 `underwater`(낙폭 곡선) + `alpha_vs_btc_pct`(숫자 1개) + `rolling_net_r`(표본 20 이상일 때만).

### §4 `ecChart` — 진입 위치 차트 (②번 질문)
- 엔드포인트: `chart(symbol, interval, limit)` (crypto_reader.py:5311) — GET `/api/crypto/chart`
- `candles[]`: Binance **mainnet 공개 klines** 직조회 (`_fetch_mainnet_klines:3662`) — 무인증 GET. **라이브**
- `markers[]`: `state()["chart_markers"][symbol]` → `_offline_state:4896`이 `{}` 고정이므로 **항상 빈 배열**. `symbols[]`도 같은 dict의 키라 **항상 빈 목록** → 심볼 셀렉트가 비어 BTCUSDT로 고정됩니다(index.html:1700-1706).
- 마커 계약(프론트 index.html:1714-1722): `{ts, role: "entry"|기타, direction: "LONG"|"SHORT"}`

---

## 확인 사항 답변 요약

**② 관찰/차트 계열 패널이 쓰는 데이터**
- `v3ObsTable` ← `observations.sqlite3` / `flow_observations` (마크가·OI·테이커비율·펀딩) — `_read_v3_observations:2845`
- `ccObservePanel` ← `observation_snapshots.sqlite3`(전 심볼 시장 스토리) + `runtime.sqlite3` `scenarios`/`scenario_legs`(도면) + `flow_observations`(현재가) — `_v3_observe_panel:3907`
- `ecChart` ← 캔들만 라이브(mainnet), 마커·심볼목록은 죽은 V2 `chart_markers`

**③ 심볼별 관측 데이터 표시 UI 존재 여부 — 예, 이미 있습니다.** `observation_snapshots` 소비 지점은 정확히 2곳입니다: 리더 `crypto_reader.py:2480 _read_v3_observation_snapshots`(유일 생산) → `_v3_observe_panel:3923`(유일 주입) → 프론트 `index.html:1265 obsBlock`(유일 렌더, 카드마다 `s.observation`). 앱에는 **전혀 없습니다**.

---

## 이식 중 잡아야 할 미배선 3건 (조사 중 발견 — 판단은 대표님/lead 몫)

1. **funnel 사유가 durable store를 두고 로그를 파싱합니다.** `daily_review`의 "놓친 것"은 `_daily_funnel_from_log:5137`이 `logs/v3_runtime.log`를 정규식으로 긁고, 리더 주석(`:4941-4947`)은 "어떤 DB에도 funnel 사유 집계가 없다"고 단정합니다. 그러나 `00_auto_trade/src/auto_trade/learn/scan_disposition.py:1-80`은 정확히 그 분모(frame×strategy×side 5분류 typed disposition)를 durable로 적재하고, `app/bootstrap.py:161,464`가 `scan_dispositions.sqlite3`를 배선합니다(파일 실존 확인). 리더 주석이 그 store 도입 이전에 쓰인 것으로 보입니다(주석 날짜 2026-07-21 vs 캠페인 기록상 scan_disposition은 2026-07-26 REFUTE 언급) — **로그 파싱은 타임스탬프가 없어 KST 일 슬라이스가 불가**하다는 것이 현재 "현재 실행 구간" 정직표기의 원인이므로, 앱 이식 시 이 store로 갈아타면 일 단위 복기가 처음으로 성립합니다.
2. **진입/청산 마커가 죽은 소스를 읽습니다.** 좌표는 `runtime.sqlite3` `shadow_account_fills`에 있고 리더가 이미 다른 패널에서 그 테이블을 읽습니다(`_read_v3_account:1885`, `_daily_review_entries:5088`). `chart_markers`만 V2 export에 묶여 빈 dict입니다 — 숨김이 아니라 재배선으로 풀리는 항목입니다(§3-O⑤).
3. **리더가 읽지 않는 durable store 2종**: `risk_decisions.sqlite3`(06 판정면, `learn/risk_decisions.py:380` + `app/bootstrap.py:167,465`) · `gex_observations.sqlite3`(`infra/gex_observations.py`, `bootstrap.py:179,688`). 대시보드 게이트 패널은 `binding_telemetry`(승인/거절+사유 문자열)만 보므로, 사이징·예산·hazard 인과가 담긴 `risk_decisions`는 어느 화면에도 나오지 않습니다.

---

## 앱 페이지 배분 제안 (판정 집계)

- **홈**: 상태 3필드(완료) + 봇 프로세스/KILL 배지
- **브리핑**: 미장 스냅샷(변형) · 다가오는 일정(유지) · 뉴스 5건(변형) · 일일 복기 4섹션(완료) + 심볼별 성적(변형 추가)
- **관찰(신규 페이지)**: 심볼 카드 = 관찰 블록 + SVG 사다리(변형·핵심) · 라이브 시나리오 큐(변형) · 파생 플로우 표(변형) · 캔들 차트(변형, 마커는 재배선 후)
- **자동매매**: 봇 상태(완료) + 오늘 산출량(변형 추가) · 포지션 카드 확장(변형) · 게이트 판정(변형) · 관리 판정 저널(변형) · 재발 감사 상세(변형) · 로그 tail(변형) · 셀 졸업 1줄(변형)
- **성과**: KPI 확장(변형) · 실현 PnL 차트(변형) · 시가평가 곡선(변형) · 낙폭+알파(변형) · 청산 내역 + 복기 verdict(변형) · 아쉬운 청산 상세(변형)
- **백테스트**: 기존 자연어 초안 큐 유지(대시보드에 대응물 없음 — 이식 대상 아님)

집계: 완료 12 · 유지 1 · 변형 24 · 폐기 22.