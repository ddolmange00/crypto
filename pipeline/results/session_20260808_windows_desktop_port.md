---
date: 2026-08-08
agents: [grok, codex, researcher, llm_mapper, safety_qa]
topic: windows_desktop_exe_and_local_llm
---

# Session — Windows CryptoTrader EXE + local LLM wiring

## Work goal

Port the macOS CryptoTrader desk lifecycle to a Windows executable, preserve the
paper-shadow/runtime safety contract, and connect every existing local Ollama
advisory producer to the Windows desk lifecycle without granting it order authority.

## Root problem and contract

- macOS contract: app start → desk `--ensure` → WebView → close → `--teardown`.
- The first Windows port was a Python/VBS/BAT shell, not an EXE, and could leave the
  desk process behind when `pywebview` import failed after `--ensure`.
- Existing LLM calls duplicated an Ollama URL/model and three database producers were
  standalone scripts that the desk consumed only when another scheduler had run them.
- General contract implemented here: one Windows shell lifecycle, one loopback-only
  Ollama client, and an app-owned bounded advisory scheduler. LLM outputs remain
  outside `Observe → Scenario → Thesis → RiskGate → Execution → Manage` authority.

## Implemented

### Windows executable

- `desktop/windows/crypto_trader.py`
  - discovers the external project root and `.venv-win` runtime;
  - validates `pywebview` before desk `--ensure`;
  - owns ensure/WebView/teardown exactly once;
  - provides a non-runtime `--self-test-file` mode.
- `desktop/windows/CryptoTrader.spec`, `version_info.txt`, `build_exe.ps1`
  - PyInstaller one-file/windowed executable, icon and Windows version metadata;
  - explicit `datas=[]`: repository trees, `.env`, runtime DBs, and secret archives are
    not bundled;
  - the build waits for the GUI executable self-test before declaring success.
- BAT/VBS wrappers prefer the built executable and fall back to `.venv-win`.
- Output: `desktop/windows/dist/CryptoTrader.exe` (13,698,068 bytes).

### Local LLM connection

- `scripts/llm/ollama_client.py`
  - central `qwen2.5:14b` configuration;
  - only `http://127.0.0.1`, `localhost`, or `::1` is accepted;
  - redirects, credentials, query/fragment configuration, oversized responses, and
    malformed JSON are rejected.
- `desk_data.py`, `ollama_desk_brief.py`, `ollama_manage_shadow.py`, and
  `ollama_trade_review.py` now use the shared client.
- `crypto_desk.py` owns a 30-minute advisory cycle for desk brief, management shadow,
  and trade review, plus `/api/llm/status` and `/api/llm/refresh`.
- `desk_ui.html` exposes the local model state and a manual refresh button.
- Missing/invalid LLM answers are skipped instead of being stored as fabricated
  neutral decisions.

### Windows lifecycle hardening

- Windows `taskkill` non-zero exits now fail closed.
- Forced stop re-checks surviving PIDs and returns failure when a process remains.
- Windows PowerShell notification text escapes apostrophes.
- Child Python selection consistently prefers `.venv-win`, then legacy `.venv`.

## Verification evidence

- Python compile of every changed desktop/LLM/ops/test module: **pass**.
- `pytest tests/test_ollama_client.py tests/test_windows_desktop.py tests/test_crypto_ctl_lock.py -q`
  → **14 passed, 1 POSIX-only skipped**.
- `pytest tests/test_crypto_desk.py -k 'not graduation_apply_arms' -q`
  → **8 passed**.
- `pytest tests/test_crypto_dashboard_app.py -k 'ollama or desk_brief' -q`
  → **4 passed**.
- EXE self-test: **exit 0 / ok=true**; project root, desk script, Python 3.12.10,
  pywebview, Ollama API, and installed `qwen2.5:14b` all verified.
- Live local generation: **`Windows LLM connection verified`** from `qwen2.5:14b`.
- `ctl.bat bot status`: **exit 0** through `.venv-win`; legacy `cp949` console output
  no longer crashes on unsupported status glyphs.
- EXE secret marker scan: **0 matches** for project secret archive/password/API-key markers.
- Safety invariant scan: **0 errors**, 2 warnings for the pre-existing Binance spot
  public-read endpoints in `desk_data.py`; no order/signing endpoint was added.
- Local model-independent review (`deepseek-r1:14b`): **S0 none**. The loopback client
  had no accepted finding. Shell path/subprocess findings were rejected after code
  re-check because candidates require both project markers and commands use fixed
  internal arguments; missing persistent GUI error logging remains a non-blocking S3
  operational improvement.
- `git diff --check`: **pass**.
- EXE SHA-256:
  `56F4563DB8A3EF346F2B8247B1FA0EB7C19C7D2671EBC69727184CD708C1FCED`.

## Safety and runtime scope

- No `.env` value or credential was read, changed, or bundled.
- No order/signing/broker path was added or changed.
- No long-lived desk, collector, or paper-shadow bot was started for this validation;
  the executable self-test deliberately verifies dependencies and LLM connectivity
  without calling desk `--ensure`.
- Backtest was not applicable because signal, sizing, risk, and execution behavior were
  unchanged.

## Phase impact

None on V3 trading milestones. This is a platform shell, ops lifecycle, and advisory
LLM integration change.

## Remaining operational limits

- The EXE is a native Windows shell around the project-local backend, matching the
  macOS app architecture; it is not a standalone installer containing the repository.
- The executable is not Authenticode-signed, so Windows SmartScreen can warn on first
  launch.
- A full GUI launch was intentionally not used as a build smoke test because desk
  `--ensure` can participate in the existing runtime lifecycle; use the non-runtime EXE
  self-test for clean-machine validation.

## 2026-08-09 — current-PC completion and Replay readiness

This follow-up completed the installation and compatibility work on the target Windows
machine rather than treating the initial EXE build as the end state.

### Target machine and chosen operating profile

- Windows 11, Ryzen AI 7 350 (8 cores / 16 threads), 31.3 GiB RAM, RTX 5070 Ti
  Laptop GPU (12,227 MiB), and more than 600 GiB free on the system volume were
  verified locally.
- `.venv-win` runs Python 3.12.10. The project was installed editable with
  `dev,desktop,windows-build`; `fastapi`, `uvicorn`, and the dashboard test client
  dependency are now declared rather than relying on machine-global packages.
- Two local models were measured twice with the real JSON contract. `qwen2.5:14b`
  averaged 14.05 s and passed JSON/schema 2/2; `qwen3.5:9b` averaged 15.26 s and
  passed JSON/schema 0/2. The existing `qwen2.5:14b` default was therefore retained.
- Replay uses four isolated Python chunks per dataset. This matches the 19-strategy
  partition and leaves capacity on the 8C/16T CPU for SQLite, logging, and Windows;
  the replay engine has no GPU execution path, so no false CUDA setting was added.

### Windows defects closed

- Replay CLIs configure UTF-8 before argparse output; `dataset --help` and
  `batch --help` no longer fail on a CP949 console. `ctl.ps1` and `ctl.bat` also force
  Python UTF-8 mode.
- Read-only Replay reports use SQLite immutable mode only when there is no existing
  WAL. This prevents Windows from creating an empty `-wal` while still preserving
  visibility of legitimate uncheckpointed rows when a WAL already exists.
- `ReplayStoreExists` now carries its deterministic `run_id`; Windows resume no longer
  parses POSIX `runs/` separators out of exception text.
- `scripts/replay/run_batch_pipeline.ps1` provides dataset-sequential × four-chunk
  parallel execution, separate chunk outputs, configurable final batch output,
  UTF-8 logs, exit-code aggregation, 19-row fail-closed validation, completed-report
  reuse, prior-output restoration, and a no-network `-DryRun`.
- Bot ownership now requires the exact `-m auto_trade.app run --data-dir
  data/auto_trade_runtime` command. Help/admin/scan processes are no longer reported
  as the long-lived bot, and a stale forensic PID cannot block start without a held
  process lock.
- Windows bot stop first signals a data-directory-scoped named kernel event. The
  asyncio runtime reaches its normal `stop()`/SQLite cleanup path before `taskkill`
  fallback, instead of depending on unsupported Proactor signal handlers.
- Authority-store connections are explicitly closed. The corruption integration test
  now checkpoints durable truth and corrupts a handle-isolated restart copy, so a live
  Windows WAL cannot heal the test file after it is overwritten; restart corruption
  remains deterministically fail-closed without adding I/O to every authority read.
- The windowed EXE persists shell failures to `logs/crypto_trader_windows.log`.
  Child process output decodes UTF-8 first with the Windows locale as a fallback.

### Runtime evidence

- Rebuilt EXE: `desktop/windows/dist/CryptoTrader.exe`, 13,699,598 bytes,
  SHA-256 `CDB3A859D2FA1F91F6A05A10B447A32B10C47292E5BCDFA386302ED12E39BCFE`.
- Rebuilt EXE `--self-test`: exit 0; Python 3.12.10, pywebview, Ollama, and
  `qwen2.5:14b` ready.
- The desktop shortcut targets that exact EXE with this repository as its working
  directory. A real visible GUI launch left the normal PyInstaller parent/child pair
  and loopback desk on `127.0.0.1:9103`; the paper-shadow bot remained off and open
  positions were zero.
- Isolated real `scan-once` (temporary data directory): exit 0, six public-data symbols
  healthy, one candidate materialized, normal stopping/stopped log, zero surviving
  processes.
- Isolated long-lived runtime start/Windows named-stop E2E: ready, signal accepted,
  exit 0, normal stopping/stopped log, zero surviving processes.
- Replay runner/parser/authority corruption regression group: 93 passed.
- Full repository suite after all Windows fixes: **5,780 passed, 2 skipped, 0 failed**
  in 230.40 s. The sole warning is Starlette's upstream deprecation notice for its
  current `httpx` TestClient compatibility path.
- `pip check`, PowerShell parser, `git diff --check`, safety invariant scan, and prompt
  drift audit: pass.

### Safety and scope

- No `.env` value, credential, order/signing code, broker effect endpoint, or live
  trading mode was added or enabled. Runtime probes used temporary data directories;
  the operational runtime database was not used for smoke tests.
- The five-year public historical-data download and full Replay campaign were not
  started. The runner is ready, but that network/long-running execution remains a
  distinct operator action rather than an installation side effect.
- Roles used: researcher (environment/code mapping), QA (Windows adversarial replay
  and lifecycle checks), coder (bounded PowerShell runner), and lead (integration,
  root-cause fixes, real isolated E2E, full-suite verification).

## 2026-08-09 cold `--ensure` timeout regression repair

### Incident and root cause

- User screenshot: windowed `CryptoTrader.exe` raised `TimeoutExpired` after exactly
  120 seconds while waiting for `pythonw.exe scripts/ops/crypto_desk.py --ensure`.
- The cold ensure process spawned a long-lived desk grandchild while the outer EXE
  captured ensure stdout/stderr. Windows detached spawning set `close_fds=False`, so
  the grandchild could retain the outer capture-pipe write handles. The short ensure
  process could exit while `communicate()` still waited for EOF until its 120-second
  ceiling. A real Windows sleeping-grandchild regression test reproduced the handle
  boundary and passes with `close_fds=True`.
- A second timing defect made the documented 10-second readiness loop take roughly
  130 seconds at its worst: each of 40 iterations could spend three seconds inside
  the ownership HTTP probe before the 250 ms sleep. Readiness now uses one monotonic
  absolute deadline and gives every HTTP probe only the remaining bounded budget.

### Repair and same-class sweep

- Short control CLIs use hidden `python.exe -X utf8`; the long-lived desk alone uses
  `pythonw.exe`. An ensure timeout is logged and returned as exit 124 instead of
  escaping through the PyInstaller windowed entry point.
- Detached desk/helper processes and the separate long-lived bot spawn now close all
  unrelated inherited handles while preserving their explicitly redirected log stdio.
  Repository-wide `close_fds` scan found no remaining `False` assignment.
- Optional observe-mode autostart was moved behind a detached helper and its spawn is
  fail-soft after signed desk readiness. Background output is durable in
  `logs/crypto_desk_boot.log`.
- Every desktop window passes one owner token to ensure and teardown. The owner claim
  and complete bot/dash/desk teardown are serialized with the existing cross-platform
  `ProcessLease`; a new window therefore supersedes a stale teardown, while a teardown
  already in progress completes before the new window starts a replacement generation.
  Failed ensure restores the prior owner only if no newer window has claimed meanwhile.
  Non-zero `taskkill` or a still-listening desk port preserves owner evidence and returns
  failure instead of reporting a false successful teardown.
- The detached observe-autostart helper carries the same owner token and holds the same
  lifecycle lease across status→possible start. It therefore cannot start an orphan bot
  after its window has closed. Detached teardown stdout/stderr is appended to
  `logs/crypto_trader_windows.log`, including taskkill and post-port failures.
- Windowed non-timeout failures log before touching `sys.stderr`, which may be `None`
  in a PyInstaller GUI process.
- Same-class retry/deadline scan found no other lifecycle readiness loop that excluded
  a nested blocking probe from its advertised timeout. Unrelated pagination/transport/
  SQLite bounded retries were reviewed and retained.

### Verification and artifact

- Targeted compile plus Windows lifecycle/process-lock regression set:
  **47 passed, 2 skipped in 3.09s**. Skips are the expected POSIX fcntl test on Windows
  and a Windows symlink-privilege test.
- PyInstaller rebuild: `desktop/windows/dist/CryptoTrader.exe`, 13,700,548 bytes,
  SHA-256 `1A98974C5E339808214F378B4C3C31DA2159A3E1E8F46481545D9C889566838A`.
- Rebuilt EXE self-test: exit 0; Python 3.12.10, pywebview, loopback Ollama, and
  `qwen2.5:14b` ready. The Android hook warning is an irrelevant optional-platform
  collection warning; Windows EXE construction and self-test succeeded.
- No desk, bot, collector, broker, or mainnet runtime was started for this repair.
  Port 9103 and operational runtime state were inspected read-only before the change.

## 2026-08-09 150% DPI window-fit follow-up

- Target screen: physical `2560x1600`, DPI 144/150%, logical work area `1707x1019`.
  The previous `1760x1040` logical request became `2640x1560` in pywebview WinForms and
  could not fit, explaining both corner placement and mismatched size.
- The shell now starts maximized using the OS working area and restores centered at
  `1280x800` logical pixels with an `800x560` minimum.
- Rebuilt `desktop/windows/dist/CryptoTrader.exe`: 13,700,908 bytes, SHA-256
  `BA9D8350FF2A33288B58BBBFB4B1946B77274078F313BABF280C65D3BADEBDE4`;
  EXE self-test passed with Python 3.12.10, pywebview and local `qwen2.5:14b` ready.
