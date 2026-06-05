# Session Result - Crypto Dashboard PnL and Algorithm Visibility

## Priority Snapshot

- ✅ 완료/정상: Crypto dashboard를 현황/분석 탭으로 분리하고, 실현 PnL 혼합 차트와 진입 알고리즘 승률 표를 추가했다.
- ⚠️ 중요 문제/리스크: 기존 9000번 dashboard 서버가 동기식 crypto balance fetch 중 event loop를 막아 `/health`와 다른 crypto API까지 timeout 되는 현상을 확인했다. 새 코드에서는 `/api/crypto`와 `/api/combined`의 `load_crypto_data()`를 `asyncio.to_thread()`로 분리했다.
- ⛔ 차단/대표님 결정 필요: 없음.
- ➡️ 다음 단계: 기존 9000번 서버는 이미 떠 있는 구버전 프로세스이므로, 변경 반영에는 dashboard API 서버 재시작이 필요하다.

1. Work goal:
   - 대표님 요청에 따라 crypto dashboard의 가독성을 개선하고, 누적 PnL 선그래프 안에 기간별 PnL 막대를 함께 표시하며, 현재 진입 알고리즘과 각 알고리즘의 승률을 볼 수 있게 한다.

2. Changed files:
   - `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`
   - `/Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py`
   - `/Users/ljm/CRYPTO_PROJECT/pipeline/results/session_20260526_0409_crypto_dashboard_pnl_algorithms.md`

3. Summary:
   - Crypto tab label을 `크립토 현황`으로 바꾸고 `크립토 분석` 탭을 추가했다.
   - 현황 탭에는 KPI, 진입 위치 차트, 일/주/月 전환 가능한 PnL 혼합 차트, 진입 알고리즘 성과 표, 최근 청산 내역을 배치했다.
   - 분석 탭에는 Gate 차단, AI Native 액션, Backtest Queue, Shadow 성과, Policy Lab, AI 매매 복기를 배치했다.
   - `entry_algorithms` API 필드를 추가해 `CRYPTO_PROJECT/.env`의 `PRESET_PER_SYMBOL`, `engine_presets.py`, `trade_log.json` pair를 기준으로 활성 알고리즘과 청산 로그 기준 승률을 반환한다.
   - 현재 검증 데이터 기준 활성 알고리즘은 `Scalp3m`, `Scalp1m`, `TrendPullback`, `Day15m`, `Breakdown`, `Day5m`, `AlBrooks2ndEntry`, `WyckoffSpring`으로 산출됐다.
   - `/api/crypto` 및 `/api/combined`에서 동기식 crypto data load가 aiohttp event loop를 막지 않도록 `asyncio.to_thread()`를 적용했다.

4. Tests run and result:
   - `python3 -m py_compile /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py` — PASS
   - Inline JS extraction + `new Function(...)` syntax check for `/Users/ljm/STOCKBOT_V2/docs/dashboard.html` — PASS, 1 inline script parsed.
   - Backend direct import with `_fetch_testnet_usdt_balance` stubbed to `None`, `load_crypto_data()` — PASS, `daily_len=3`, `algorithms_len=8`, first algorithm `Scalp3m` win rate `4.5`.
   - Temporary server `PNL_SERVER_PORT=9010 python3 /Users/ljm/STOCKBOT_V2/web/backend/pnl_server.py` — PASS:
     - `/health` OK
     - `/api/crypto/queue` OK, total `0`, source exists `False`
     - `/api/crypto` OK, `daily_len=3`, `algorithms_len=8`
   - HTML structural check after stripping inline script content — PASS, required ids present and no duplicate ids found for inspected ids.
   - `xmllint --html --noout` — not used as pass signal because inline JavaScript template strings containing HTML caused parser warnings.
   - Browser screenshot/visual QA — not run; browser MCP tool was not exposed in this session and Playwright was not installed.

5. Checks before next task:
   - Restart the existing 9000 dashboard API server before expecting the backend `entry_algorithms` response on the normal dashboard.
   - After restart, open `/Users/ljm/STOCKBOT_V2/docs/dashboard.html`, set API base to `http://localhost:9000`, and visually confirm the `크립토 현황` and `크립토 분석` tabs.
   - If 9000 remains unresponsive, inspect the old server PID before killing or replacing it.

6. Phase impact:
   - No Phase status change. This is dashboard/readability instrumentation supporting Phase 3/4 observability, not a trading-policy or execution change.

7. Ideas found:
   - None.

8. Applied now:
   - Crypto dashboard tab split.
   - PnL combo chart with period aggregation.
   - Active entry algorithm visibility and win-rate table.
   - Crypto API event-loop blocking mitigation for `/api/crypto` and `/api/combined`.

9. Deferred to phase:
   - None.

10. Blocked items requiring 대표님 decision:
   - None.
