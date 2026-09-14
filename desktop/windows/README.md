# CryptoTrader — Windows desktop shell

macOS `desktop/CryptoTrader.app` 과 같은 수명주기 계약을 Windows에서 제공합니다.

## EXE 빌드 (1회)

PowerShell에서 프로젝트 루트 기준으로 실행합니다.

선행조건은 Python 3.11+와 로컬 Ollama입니다. 원격 LLM 주소는 코드에서 거부합니다.

```powershell
python --version
ollama --version
ollama pull qwen2.5:14b
ollama list
```

현재 앱 기본 모델은 `qwen2.5:14b`입니다. 모델 다운로드가 끝난 뒤 빌드합니다.

```powershell
.\desktop\windows\build_exe.ps1 -Bootstrap -PythonExe "C:\path\to\python.exe"
```

개발 테스트까지 실행할 PC는 한 번 더 dev extra를 설치합니다.

```powershell
.\.venv-win\Scripts\python.exe -m pip install -e ".[dev,desktop,windows-build]"
.\.venv-win\Scripts\python.exe -m pip check
```

산출물은 `desktop\windows\dist\CryptoTrader.exe`입니다. EXE는 맥 앱과 같은 네이티브 셸이며,
프로젝트 백엔드는 별도 `.venv-win`에서 실행합니다. `.env`·runtime DB·소스 전체를 EXE에 넣지 않아
시크릿이 바이너리에 포함되지 않습니다.

`.env` 는 대표님이 직접 배치 (텔레그램 등). 값은 커밋하지 않습니다.

## 실행

| 방법 | 명령 |
|---|---|
| 앱 (권장, 콘솔 0) | `desktop\windows\dist\CryptoTrader.exe` 더블클릭 |
| 앱 (래퍼) | `desktop\windows\Launch CryptoTrader.vbs` — EXE가 있으면 자동 우선 |
| 앱 (bat 래퍼) | `desktop\windows\Launch CryptoTrader.bat` → 내부에서 vbs 호출 |
| 앱 (CLI 디버그) | `.\.venv-win\Scripts\python.exe desktop\windows\crypto_trader.py` |
| 운영 CLI | `ctl.bat bot status` / `.\ctl.ps1 bot start` |
| 데스크만 | `.\.venv-win\Scripts\pythonw.exe scripts\ops\crypto_desk.py` |

UI URL: `http://127.0.0.1:9103/` (WebView2 / Edge Chromium 필요 — Windows 10/11 기본)

### 패널이 비어 보일 때

| 원인 | 설명 |
|---|---|
| **`.env` 없음** | 텔레그램 알림만 silent. **UI 수치/차트와 무관** |
| **`data/auto_trade_runtime` 없음** | 이 PC에서 봇이 아직 안 돌아감 → sqlite 원장 없음 → 세부 패널 비정상/미확인이 정상 |
| **봇 미기동** | 앱 UI의 봇 시작(또는 `ctl.bat bot start`, 승인 후)으로 paper-shadow 가동 후 데이터 누적 |

창이 열리지 않거나 ensure/teardown이 실패하면 `logs\crypto_trader_windows.log`를 확인합니다.
로그는 UTF-8 원문을 보존하며, 구형 Windows console code page가 `—` 같은 문자를 표현하지 못해도
패키징 셸이 2차 `UnicodeEncodeError`로 종료하지 않습니다. 앱 종료 직후 다시 열어 이전 Desk가 9103을
놓는 순간과 겹쳐도 포트를 재확인한 뒤 fresh signed Desk로 수렴합니다.
데스크 서버·선택적 관측 자동기동의 백그라운드 출력은 `logs\crypto_desk_boot.log`에 남습니다.
이 로그에는 `.env` 값이나 자격증명을 기록하지 않습니다.

## 수명주기

1. 앱 기동 → `crypto_desk.py --ensure` (데스크 :9103)
2. 창에 데스크 UI 로드
3. 앱 종료 → `crypto_desk.py --teardown`
   - durable autotrade toggle이 ON이면 봇을 유지한다
   - toggle이 OFF이면 열린 포지션은 경고로 표시하고 봇은 graceful 종료한다

## 로컬 LLM

- provider: 로컬 Ollama만 허용(`127.0.0.1`/`localhost`/`::1`), 외부 URL은 코드에서 차단
- 기본 모델: `qwen2.5:14b`
- 앱 시작 후 브리핑·관리 섀도우·매매 복기를 30분 간격으로 갱신
- 브리핑 화면의 `지금 갱신` 버튼으로 즉시 갱신
- 모델/주소 조정: `CRYPTO_OLLAMA_MODEL`, `CRYPTO_OLLAMA_BASE_URL` (로컬 주소만)
- AI 출력은 관측·복기·백테스트 초안 전용이며 주문·리스크·브로커 경로에는 연결되지 않음

EXE 연결 점검(봇/데스크를 시작하지 않음):

```powershell
.\desktop\windows\dist\CryptoTrader.exe --self-test-file .\desktop\windows\dist\self-test.json
Get-Content .\desktop\windows\dist\self-test.json
```

## 의존 이식

| 구성 | Windows |
|---|---|
| process singleton | `msvcrt.locking` (`auto_trade.storage.process_lock`) |
| process probe/kill | `psutil` + `taskkill` (`crypto_ctl.py`) |
| desk shell | `pywebview` (이 폴더) |
