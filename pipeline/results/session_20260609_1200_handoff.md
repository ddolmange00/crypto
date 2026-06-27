# Session Result — 인수인계 브리핑 (2026-06-09: 측정 토대 + 자가발전 ledger)

> 다음 세션이 부트스트랩(aibrain → PHASE_STATUS → 최근 session_*)에서 이걸 읽고 **바로 다음 트랙을 이어가도록** 작성. read-only/observe 위주 세션, 실거래 차단 불변.

## 0. 다음 세션 즉시 진입점 (여기부터)
- **다음 구현 트랙 = AB-0025 뉴스→force-refresh 트리거 (observe-first)**. 설계·배관·파일:라인 **이미 확정** → `project_brain/state/backlog/AB-0025.md` 의 "조사 완료 + 설계 발판" 섹션부터 읽고 바로 구현 착수.
- 대안 트랙: ledger 발견(`Breakdown|down_trend|SHORT` 구조적 손실)을 따라 **AB-0029 엔진 다양성**(추세정렬 진입) 또는 숏 게이트 검토. 단 enforce 는 표본 n≥30 대기.

## 1. 이번 세션 완료 (5작업 · 17커밋 · 전부 push origin/feat/decision-feedback-working-memory)
| 작업 | 결과 | 커밋 |
|---|---|---|
| 더티파일 위생 정리 | unused import/local/fstring 48건/22파일 + 9 의미단위 커밋 구조화 | `6bd1f24`~`a235407` |
| **AB-0006** net-R 측정 위생 | venue 미필터 5곳 정합, 오염 실증(paper 57 vs 혼합 223, Scalp 가짜 −16R), Codex 2R S1/S2/S3 교정 S0/S1=0 | `5eeca95` |
| **AB-0032** 반복실수 ledger | 구조화 시그니처(자유텍스트X)·append-only·loss_rate/mean_R, observe-only | `60b9370` |
| ledger 회고 배선 | briefing.json 주입 + HTML 🔁패널 + M5 step2b 자동실행, cross-day 누적 시작 | `9f907fa` |
| **AB-0025** 뉴스 트리거 | 조사+설계 발판(구현 직전) | `d0f7d88` |

## 2. 현재 런타임 상태 (팩트 확인 2026-06-09)
- 봇 **PID 63658 paper 가동 중**(screen cryptobot), git **CLEAN** + origin 동기(0/0), 전체 회귀 0.
- **mistake ledger**: 45 occurrence / 20 시그니처 / **recurring 4** (`data/mistake_ledger.jsonl`, gitignore=런타임상태). 06-05~08 4일치 적재됨.
- 뉴스 **N1(`CRYPTO_NEWS_FEED_ENABLED=1`)+N2(`CRYPTO_AINC_NEWS_CONTEXT_ENABLED=1`) ON**, forward 기록 중(오늘 entry_decisions 18/30 에 news).

## 3. 다음 트랙 AB-0025 상세 인계 (구현 직전)
**전부 기존자산 재사용, 신규 ~1 helper + 1 call site + 2 env. observe-first.**
- **severity 재사용**: `engine/risk/risk/news_sentiment_gate.py:74 classify_headline(headline)→(impact,category)` (hack80/delist75/halt70/regulation60/approval50/macro55 키워드, 이미 존재). N1 `snapshot.news` 는 텍스트만이라 이걸로 판정.
- **트리거 재사용**: `engine/learn/ai_native/orchestrator.py:255 request_scenario_refresh(reason)` (AB-0021 done, **risk-neutral**=scenario cache 갱신·주문/SL/사이징 무변경). 현 유일 caller=in-position(`:536`).
- **wiring**: `bot.py:2128` `_ingest_news_gate_events_from_snapshots(snapshots)` 직후 → 신규 `_maybe_news_force_refresh(snapshots)`(fail-soft, `_ingest_…` 와 동일 스타일).
- **env(신규 2)**: `CRYPTO_NEWS_FORCE_REFRESH_MODE=off|observe|enforce`(default **observe**) + `CRYPTO_NEWS_REFRESH_MIN_IMPACT`(default 70=hack/halt/delist tier, entry-gate `CRYPTO_NEWS_MIN_IMPACT`와 분리).
- **dedup/폭주가드**: per-headline seen-set(TTL 180s) 신규 + 기존 다층(news_feed TTL + scenario worker 60s throttle `scenario_analyzer.py:38` + AB-0022 breaker).
- ⚠️ **구현 시 배관 정리**: journal(`_emit`=bot.py 로컬 nested 함수, 모듈 헬퍼서 불가) · orchestrator(`get_default_orchestrator(broker, risk_engine=, trade_logger=)` 인자 필요, 정의 `orchestrator.py:847`)를 `_run_scan_once`(2128 호출부)가 직접 참조 안 함 → 헬퍼에 인자 전달 or 싱글톤 접근 정리. observe(journal만)는 journal 접근만, enforce 는 orchestrator 접근 필요.
- **안전 불변**: `engine/observe/analysis/events.py:39,70 news_sentiment` 도먼트 유지(절대 set 금지), 진입 news-block 게이트(`should_block_entry`) 미변경.
- **검증 게이트**: codex_required(관리경로·LLM) → 완료 전 `/codex-review`. observe-first 배포(enforce=데이터+Codex+승인 후, [[feedback_trading_algo_vetting]]).
- 대표님 결정 대기: severity 컷(70 strict 권장)·source scope(N1 only 권장).

## 4. 자동으로 도는 것 (별도 작업 불필요, 시간이 일함)
- **M5 루틴**(`~/.claude/scheduled-tasks/crypto-daily-retro/`, KST 10:32, 앱 열린 시점): pack → **2b `update_mistake_ledger`**(occurrence 누적) → charts → memoir → briefing(**mistake_recurring 주입**) → html(**🔁패널**) → telegram. 매일 cross-day 누적.
- 봇 가동: ledger + 뉴스 forward 가 매일 쌓임 → recurring 신뢰도↑, 뉴스 원인 해상도 자연 발생.

## 5. observe→enforce 표본 대기 (기존, 봇 가동으로 누적 중)
- exit-gate IMP-357~360/366 + pre_tp_trail_defer: **engine n≥30 필요**, 현 부족(Breakdown 3/Day15m 1). `python3 scripts/analyze_mfe_path.py --venue paper` 로 `enforce_ready` 확인.
- 뉴스 N1/N2 효과 채점 · 선행진입 게이트(over_extension/reversal/SR) enforce: observe 데이터 대기.

## 6. 주의 / 잔여
- **AB-0006 잔여(소소 defer)**: `cohort_performance_report`/`analyze_mfe_path` CLI `--venue` default None→paper 통일.
- **AB-0032 잔여(defer)**: 반복실수→AB 제안 채택·효과 추적(proposal_ref=AB id, status 연동 → "교훈이 고쳐졌나" 측정).
- 실거래 차단 불변. ledger·뉴스·게이트 전부 observe(파라미터/주문 무변경). mainnet 공개 마켓데이터 읽기만 허용.

## 7. 핵심 파일 (다음 세션 참조)
- 측정 SSOT: `engine/learn/review/position_reconstructor.py` · venue boundary `engine/learn/review/ledger_venue.py`(PROJECT_ENV_PATH)
- ledger: `engine/learn/review/mistake_ledger.py` · `scripts/update_mistake_ledger.py` · 배선 `scripts/daily_briefing.py`/`daily_retro_html.py`
- AB-0025: `engine/risk/risk/news_sentiment_gate.py`(classify_headline) · `engine/learn/ai_native/orchestrator.py`(request_scenario_refresh) · `bot.py:2128`(wiring)
- backlog SSOT: `project_brain/state/backlog/AB-0025.md`(설계) · `AB-0006.md`/`AB-0032.md`(완료)
