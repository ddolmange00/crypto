---
type: session-result
status: completed
date: 2026-08-21
scope: windows-desk-startup-encoding-and-reopen-race
---

# Windows Desk CP949 and immediate-reopen fix

## 결과

대표님 screenshot의 `cp949 codec can't encode character '\u2014'` 부팅 실패를 재현 가능한 두 결함으로
분해해 모두 수정했다. 최신 `desktop/windows/dist/CryptoTrader.exe`를 재빌드했고 built EXE self-test까지
통과했다.

## 근본 원인

1. old 앱의 비동기 teardown과 새 앱 ensure가 겹쳤다. `_port_in_use(9103)`은 true였지만
   `_desk_owns_port()`의 HTTP signature probe 중 old listener가 종료됐다. 기존 `_ensure`는 이후 포트를
   다시 확인하지 않아 이미 free인 포트를 foreign `NON-desk`로 오판했다.
2. child stderr의 원래 메시지는 UTF-8 durable log에 정상 보존됐지만 `—`를 packaged windowed shell의
   cp949 `sys.stderr`에 다시 쓰면서 `UnicodeEncodeError`가 발생했다. 이 2차 오류가 1차 원인을 예외창에서
   완전히 가렸다.

## 수정

- `_ensure`가 failed signature probe 직후 TCP listener를 다시 확인한다. 이미 free면 새 signed Desk를
  시작하고 readiness signature를 기다린다. listener가 여전히 존재하면서 unsigned면 기존대로 거부하며
  해당 프로세스를 표시하거나 종료하지 않는다.
- `_write_stream_safe`가 frozen/windowed legacy-codepage stream의 unencodable glyph를 backslash-safe하게
  degrade한다. 전체 원문은 기존 UTF-8 `logs/crypto_trader_windows.log`에 먼저 기록된다.
- 같은 class의 `sys.stderr.write`/windowed packaged output을 `desktop`과 `scripts/ops`에서 전수 검색했다.
  직접 위험 sink는 Windows shell 한 곳이었고 교체했다. `crypto_desk.py` child는 `-X utf8`로 기동되며
  shell은 bytes를 UTF-8/system encoding 순으로 decode한다.

## 검증

```powershell
.\.venv-win\Scripts\python.exe -m py_compile desktop\windows\crypto_trader.py scripts\ops\crypto_desk.py
.\.venv-win\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_briefing_observations.py tests/test_crypto_dashboard_app.py tests/test_hyperliquid_dashboard.py tests/test_crypto_desk.py tests/test_windows_desktop.py
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\windows\build_exe.ps1
```

- related `212 passed`.
- cp949 strict `TextIOWrapper`에 em dash/arrow가 든 child error를 주입: exception 0, return code 보존,
  escaped diagnostic 출력, UTF-8 log 원문 보존.
- port sequence `used → signature false → free` 재현: foreign error가 아니라 fresh server spawn 경로,
  owner token과 optional observe scheduling 보존.
- PyInstaller `BUILD_OK`; built EXE self-test `webview=true`, `python=3.12.10`, `model=qwen2.5:14b`, `ok=true`.
- 산출물: `desktop/windows/dist/CryptoTrader.exe` 13,701,320 bytes,
  UTC mtime `2026-08-20T21:06:14`.

## 경계

EXE 빌드와 `--self-test-file`만 실행했다. 실제 앱·Desk server·collector·bot을 기동하지 않았으며,
운영 DB나 kill/autotrade 상태를 변경하지 않았다.
