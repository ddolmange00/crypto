# 2026-09-10 페이지·탭 전환 최적화

대표님 요청: 어느 페이지든 전환이 느림. 추가 캡처: TradingView를 왼쪽 실시간 관찰 차트 아래 빈 공간에 배치. 자동매매 탭 재설계 승인은 별개로 계속 대기.

## 원인·반영

- 브리핑 `loadBrief`가6개 응답 전부를 기다림 → 수집/렌더 분리, 기존 snapshot 즉시표시, 응답별 프레임 단위 갱신. 이동/폴링의 진행 중 작업 공유, 완료10초 내 이동 재요청 생략. 명시적 다시시도는 별도 요청과 sequence 보장.20초초과는 실패표시, 수신 중은 갱신중표시. 기존 타임스탬프와 결측/0 구분 유지.
- 내부 trade탭도 `go→loadTrade` → 선택한 탭만 요청, 운영·로그·졸업 중복 호출 제거. 일반GET만 in-flight공유/Response.clone; POST제어는 불변. 상태7초 타이머와 페이지타이머 중복status 제거.
- 관찰 재방문마다 skeleton/차트 삭제 → existingDOM/TV 유지. TV는 최신캡처지시대로 왼쪽차트열 아래로 이동(직전 전체폭 배치 대체).
- `_capture_desk_response→save_evidence`의 동일증거도 head UPSERT → 현재scope+정확한payload/hash/head면 검증 후 읽기재사용. 최신해석은 다시 조회. 변경자료 저장실패는 유지. readonly초기화 정책 불변, 기록삭제0.
- `markets_payload` RSS조회후저장뉴스로덮기 → 저장뉴스 우선판정. 세 독립시세원천 최대3worker 병렬, 각캐시/오류계약보존·반환 전 join. HTTPhandler의 중복bot_news조회 제거.
- 독립검수 추가2건 채택: 늦은 trade/perf 응답의 최신화면 덮어쓰기(sequence추가), 관찰503/availablefalse를 정상취급(검사후성공만lastWatch갱신, 실패시마지막정상+사유표시).

## 측정·검증

동일 오프라인 하니스, 실제 API·TV script는 전부fixture. 변경 전 shell은 `C:/Users/ddolm/AppData/Local/Temp/desk-navigation-51f32b1e/before.html`에 보관했다.

| 조건 | 이전 | 이후 |
|---|---:|---:|
| 이미 열린 브리핑, 고래/성과1500ms 지연 중 지표탭 표시 |1846ms|41ms|
| 전략/성과4회전환 중 운영API |4|0|
| 동시 일반갱신 중복GET |6|0|
| 관찰재방문 차트DOM유지 |false|true|

원본과 수정본에 동일 최종 하니스를 실행. cache시각을 강제만료하고 실제fixtureGET 시작을 assert해 무요청 통과 방지. 결과 `desk-navigation-51f32b1e/baseline-final/navigation.json`, `.../after/navigation.json`. lead추가실행 `desk-navigation-q9IWy1`에서도34ms/0/true/0. 운영 coldboot/전체네트워크의 벤치마크가 아니다.

TEMP SQLite쓰기잠금에서 같은증거3건: **3.5789초/저장오류3건 →0.0178초/정상재사용3건**. 다른payload는여전히 persistence_error. 결과 `desk-nav-archive-498g7yz5/results.json`. 운영DB·API 요청 없음.

명령:
```powershell
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_desk_navigation_data.py tests/test_desk_interpretation.py tests/test_desk_route_contract.py tests/test_crypto_desk.py tests/test_briefing_observations.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-navigation-final-0910"
$env:NODE_PATH='C:/Users/ddolm/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules'
node tests/desk_navigation_harness.cjs
node tests/desk_briefing_harness.cjs
node tests/desk_chart_harness.mjs
git diff --check
```

브리핑 UI27검사/40상태(errors0), 활성차트47통과. UI결과 `desk-briefing-75b0o7/browser.json`. 최종Python와 추가navigation오류회귀 결과는 아래에 기록한다.

최종 Python **248 passed/65.49s**. 지속navigation회귀 결과 `desk-navigation-0U8WSj/navigation.json`:37ms/운영추가0/중복GET0/errors0. 늦은trade/perf덮어쓰기차단, 관찰HTTP503및HTTP200/availablefalse 모두정상차트보존·사유/STALE·성공후해제확인. 원래결함재현도 `oldOverwroteNew:false`, `messageShown:true`, `stale:true`, `lastAvailable:true`로재확인했다.

역할: lead(프론트·통합검증), researcher(백엔드TEMP측정/최적화), qa(변경전후성능하니스), test_contracts(독립프론트오류검수/회귀). 사용스킬 root-cause-trace·impeccable optimize, 운영probe는safe-probe 경계. 새의존성·env·봇제어·서버재시작·운영원장직접변경 없음. 새Python모듈을 운영프로세스에 적용하려면 별도재시작이 필요하며 코드검증을운영반영으로서술하지 않는다.
