# P8 거대파일 split — 증거 기록 (session 2026-06-19)

> Goal: 데이터/파일 더 구체화 전에 7계층 뼈대를 1도 오차없이 정리(대표님 /goal 2026-06-19).
> 지도 SSOT: `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md` P8.

## P8a — dashboard 공개 마켓데이터 fetcher 추출 ✅ (commit 0a689c9)

**대상**: `engine/infra/ops/crypto_dashboard_state.py`(3114줄, read-only UI/Ops 집계기).

**추출**: 가격/잔고 fetcher → `engine/infra/ops/crypto_dashboard_fetch.py`(135줄).
- `_fetch_testnet_usdt_balance`, `_fetch_testnet_usdt_balance_live`, `_fetch_ticker_last_price`,
  `_fetch_testnet_last_price`, `_fetch_mainnet_last_price` + `_BALANCE_CACHE`/`_MARK_PRICE_CACHE`/
  `_TESTNET_TICKER_BASE`/`_MAINNET_TICKER_BASE`.
- 공개 마켓데이터 GET + testnet HMAC balance read 격리(주문 경로 아님, CLAUDE.md §2 경계).

**조심스럽게 잡은 함정(대표님 강조 "참조 파악")**:
1. **테스트-네임스페이스 결합**: 6개 fetcher 테스트가 `crypto_dashboard_state` 모듈에
   `monkeypatch.setattr(mod, "urlopen", ...)` + `mod._MARK_PRICE_CACHE.clear()` 로 결합.
   → 함수 이동 시 patch 대상이 엉뚱해져 깨짐. **6개 테스트의 `mod` 를 fetch 모듈로 repoint**
   (단언값·검증의도 무변경). 7번째(`_is_paper_broker`)·잔류 5개는 fetcher 미의존이라 그대로.
2. **순수 위임 확인**: `_fetch_testnet_usdt_balance_live` 내부 `_load_crypto_env`(dashboard_state)
   가 `crypto_dashboard_env.load_crypto_env` 순수 위임임을 확인 → 새 모듈은 `load_crypto_env`
   직접 호출(byte-identical). 이게 유일한 로직 라인 변경.
3. **unused import 잔존**: 추출 후 hashlib·hmac·urllib 3행·ticker_price_v2_enabled 가 dead →
   각 8개의 실사용 0 직접 확인(0-A, Codex 맹신 안 함) 후 제거.

**검증**: dashboard_state 3114→3013줄. pytest 전체 exit 0, safety=[], prompt_drift=PASS,
manifest=OK. **Codex xhigh 5주장 PASS, S0/S1/S2=0**(S3 unused import 해소).
계약: `tests/test_p8_dashboard_fetch_contract.py`(소유권+무중복+재노출 동일객체+URL 격리).

## P8 남은 작업
- **bot.py(5419줄)** = 뼈대 중심 모놀리식. 라이브 진입점이라 map-first 후 신중 분리.
- dashboard_state(3013줄)는 leaf UI 라 추가 분리는 diminishing returns(riskiest endpoint 클러스터는 격리 완료).

## P8 Tier5 설계 (2026-06-19, 차근하게 — scan core 분리)
scan 클러스터 = **완전폐쇄 23 helper + core 2함수**. Name 참조까지 포함한 폐쇄분석 결과
**cluster 외부 의존 = 없음**(bot_scan_helpers 가 bot.py 를 import 안 함 = 순환 0). 안전조건 충족.

### 5a — bot_scan_helpers.py (23 helper)
_signal_engine_pool_reuse_enabled·_record_ai_native_signal_scores·_log_reverse_exit_fill·
_upsert_position_state_from_broker·_apply_persona_router_to_signal·_apply_llm_entry_parameters_to_signal·
_apply_entry_distance_floor_to_signal·_maybe_log_blocked_opportunity·_evaluate_news_entry_gate·
_log_macro_metrics·_get_ws_observe_journal·_ingest_news_gate_events_from_snapshots·_maybe_news_force_refresh·
_maybe_pullback_queue_pass·_maybe_scenario_pass·_refresh_shadow_opportunities·
_build_entry_signal_plugins_from_registry·_append_entry_signal_plugins·_entry_engine_class_name·
_evaluate_entry_facade_candidates·_lifecycle_active_engines·_shadow_only_exec_filter·_build_entry_mark_prices.
- import surface: typing(Any/List/Optional)·bot_state(_state/_state_lock/_consume·_remember_entry_param_decision)·
  iso_now_kst·logger("bot")·os·time + **_ws_observe_journal_lock**(공유여부 확인 후 처리).
- ⚠️ Call-only 분석이 _upsert_position_state_from_broker(Name 참조=콜백)를 놓쳤음 → 폐쇄엔 포함.
- patch-test repoint: test_news_force_refresh(patch _get_ws_observe_journal, caller _maybe_news_force_refresh
  =이동 → bot_scan_helpers 로 repoint). test_ws_gate_observe(patch _evaluate_news_entry_gate, caller
  _log_ws_aux_gate_observe=잔류 → 호출경로 확인 후 결정).

### 5b — bot_scan.py (core)
_run_scan_once + _run_scan_once_impl(1239줄). bot_scan_helpers + bot_valuation import.
patch-test: test_imp349(patch _run_scan_once_impl → bot_scan 로 repoint).
core 가 부르는 cluster 외 bot.py 함수 = 없음(폐쇄) → 깨끗.

위험: scan core=거래 심장·_state 대량변이(공유싱글톤=정합)·executor.execute_signal(=_state.executor 접근).
각 슬라이스 회귀0+Codex xhigh 필수.

## P8 완료 (2026-06-19) — bot.py 5740→1030줄 (82% 감소)
Tier1~8 전부 완료, 각 단계 byte-identical 이동 + 회귀0 + Codex xhigh S0/S1=0.
- T1 bot_valuation(55e31e8)·T2 bot_status(b84551c)·T3 bot_commands_leaf·T4 status/admin·
  T5a bot_scan_helpers(1a09d93)·T5b bot_scan(35f345f)·T6 handle_scan·T7 bot_commands_state·
  T8 bot_loops(531fac4).
- **main()+build_parser 는 bot.py 잔류**: main 이 13개 loop 를 spawn(참조)하므로 bot_init 로
  옮기면 bot_init→bot import → bot.py 가 __main__ 실행 시 bot 재import = _state 외 모듈상태
  이중화 함정. main 은 orchestrator entrypoint 역할로 잔류가 정합(loops 는 bot_loops 로 분리해
  "데몬 본체 vs 시작배선" 깔끔히 갈림). bot.py 최종 = main + build_parser + 재노출 + _setup_logging.
- Codex 가치 입증: 정적분석/계약테스트가 통과한 잠복결함 2건 적발 — 5a 주문경로 NameError
  (_build_entry_mark_prices, global+assign masking), 8 stale _monitor_divergence_count
  (comment-blind 제거 누락). 둘 다 수정 후 회귀가드 테스트 추가.
- 패턴: symtable 권위 closure 분석 → 모듈상태 동반이동 → re-export → 테스트 네임스페이스 repoint.
