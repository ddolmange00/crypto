# P8 거대파일 split — 증거 기록 (session 2026-06-19)

> Goal: 데이터/파일 더 구체화 전에 7계층 뼈대를 1도 오차없이 정리(대표님 /goal 2026-06-19).
> 지도 SSOT: `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md` P8.

## P8a — dashboard 공개 마켓데이터 fetcher 추출 ✅ (commit 0a689c9)

**대상**: `engine/ops/crypto_dashboard_state.py`(3114줄, read-only UI/Ops 집계기).

**추출**: 가격/잔고 fetcher → `engine/ops/crypto_dashboard_fetch.py`(135줄).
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
