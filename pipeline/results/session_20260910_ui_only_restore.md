# 2026-09-10 UI 전용 복원

대표님 최종 지시: 운영·기회·포트폴리오·연구·학습으로 개편하기 전 화면으로 돌아가고, 이후 비UI 코드는 유지한다. 최초 c2324e33 후보는 사용자 정정으로 기각했다.

## 반영

- 기준: `ed18c25b89380296d7f9666db706601582ed5feb` (`a8687d18^`)의 `scripts/ops/desk_ui.html`.
- 활성 화면 `scripts/ops/desk/shell.html`에 원본 인라인 구현 복원. 홈·브리핑·관찰·자동매매(운영/보유전략/성과)·백테스트·자가발전. CSS(주석 제외), 내비게이션 목적지, 정적 HTML ID 구조는 원본과 동일.
- 이후 비UI 계약 유지: 서버 universe를 심볼 SSOT로 사용; 폐기된 롱/숏 멤버십과 고정 R 상한 대신 현재 S07 상대강도·노출 표시. 심볼 교체/빈 목록 때 타이머·옛 차트 정리 및 지연 응답의 페이지/심볼/시간축 일치 확인.
- 엔진·서버·reader·거래 근거 원장·리플레이 날짜·해석 저장 기능과 미커밋 수정은 보존. 분리 JS 파일도 그대로 보존하되 복원된 인라인 shell에서는 로드하지 않는다. 신형 거래 상세/거절/날짜 선택/해석 표시 UX는 복원 화면에 나오지 않지만 backend는 유지한다.
- 봇/collector/Desk 재시작, .env 변경, 주문/제어 요청, 운영 DB 테스트 삽입 없음. 현재 Desk는 매 요청마다 shell을 읽으므로 새로고침으로 반영된다.

## 실행 검증

작업/증거 디렉터리: `%TEMP%/desk-ui-restore-gbzmq9m7` (수정 전 shell 및 관련 dirty 파일 백업, tracked 파일 SHA256 목록, baseline 원문).

1. 현 `:9103` GET `/` 본문과 최종 shell 일치·200·소유 헤더 확인. 다른 실제 API는 브라우저에서 호출하지 않고 전부 메모리 fixture로 가로챘다.
2. Chrome headless: 1440/768/375px × 홈/브리핑/관찰/자동매매 3뷰/백테스트/자가발전 = 24조합. pageerror 0, 가로 overflow 0. 심볼 교체→빈 목록→status 실패→복구 및 S07 3.00R/상한없음 표시 통과. `browser.cjs`, `browser.json`, `browser-final.log`, 스크린샷.
3. 복원 기준 차트 하니스를 OS temp에서 활성 shell 대상으로 실행: `node %TEMP%/desk-ui-restore-gbzmq9m7/desk_chart_harness.mjs` → **47/47 PASS**, exit 0 (`chart-final.log`). QA가 별도 복사로 재검증.
4. 복원 기준 `test_crypto_desk.py`를 임시 복사해 활성 shell 경로와 임시 해석 archive fixture를 지정하고, 현재 backend 5파일과 함께 실행: **312 passed, 67.73s, exit 0** (`pytest-verified.log`).

```powershell
.venv-win/Scripts/python.exe -B -X utf8 -m pytest "$env:TEMP/desk-ui-restore-gbzmq9m7/test_restore_ui.py" tests/test_desk_journal_route.py tests/test_desk_trade_journal.py tests/test_desk_rejected_journal.py tests/test_desk_replay_dates.py tests/test_desk_interpretation.py -c pyproject.toml -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-ui-restore-gbzmq9m7/pytest-verified"
```

임시 historical suite 조정: 이후 S07로 대체된 backend 계약 2개, 옛 멤버십 UI 계약 1개, temp 실행 시 repo-root 가정이 깨지는 정적 경로 검사 1개는 수집하지 않았다. 나머지 UI assertion의 고정 BTC/코어 수/삭제된 budgetBar 기대를 현 universe·노출 계약으로 맞췄다. 초기 실패를 통과 합계에 더하지 않았다. 현재 repository의 신형 화면 전용 테스트/하니스는 사용자 변경과 함께 보존했으며, 분리 JS 및 `_desk_ui_source_bundle()`를 대상으로 하므로 활성 복원 화면의 증거로 쓰지 않았다. **현재 HEAD 전체 pytest green을 주장하지 않는다.** 향후 화면 개선 시 활성 shell을 대상으로 테스트 계약도 재정렬해야 한다.

5. `git diff --check -- scripts/ops/desk/shell.html` PASS. 문서 작성 전 tracked 파일 SHA256 대조: 변화는 shell 1개뿐. 그 밖의 기존 코드/테스트 변화는 보존.

## 역할·판정

- lead: 원본 복원·현재 데이터 계약 보존·실행 검증.
- researcher(read-only): 개편 이력·API 30경로 호환성, S07/유니버스 표시 회귀 발견 → accepted/반영.
- qa(read-only): 원본 구조 동일성·차트47검증, 빈 유니버스/잔존 멤버십 문구 → accepted/반영 후 재검수 추가 finding 없음.
- 스킬: impeccable(기존 디자인 복원; 신규 디자인/외부 레퍼런스 조사 아님), safe-probe(임시 DB·브라우저 API fixture 격리).
- Phase: 엔진 milestone 변동 없음. S16 화면 기준만 본 지시가 이전 UI 계약을 대체한다. 새 디자인 구현은 이번 요청에 포함하지 않는다.
