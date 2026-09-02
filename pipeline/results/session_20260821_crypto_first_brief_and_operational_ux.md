---
type: session-result
status: completed-with-runtime-restart-boundary
date: 2026-08-21
scope: crypto-first-desk-brief-and-operational-ux
---

# Crypto-first AI briefing and operational Desk UX

## 결과

AI Desk 해석의 주어를 미국 증시에서 현재 crypto로 바꿨다. 코어 6 breadth, BTC mark/24h 위치,
구조 지지·저항·volume node, bar flow/trend, pending scenario, news/macro/public post, verified-wallet
관측을 한 evidence packet으로 읽고, 지지 근접 반등·리테스트·가짜 반등 위험·FOMO를 확인/무효화
조건과 함께 설명한다. 브리핑·관찰·자동매매·백테스트·자가발전은 Atlas terminal의 읽기 순서와
flat evidence surface를 공유한다.

## 근본 원인과 계약

- 기존 `ollama_desk_brief.py`는 미국 지수·상위 일정·포지션 symbol/side만 LLM에 전달했고, 출력도
  미장 thesis/crypto impact 중심 4필드였다. 현재 Desk가 가진 crypto 관측이 producer 경계에서 유실됐다.
- `desk_data.briefing_evidence(reader)`를 단일 read-only projection으로 만들었다. LLM은 별도 DB/거래소를
  읽거나 값을 재판정하지 않는다.
- 구조 레벨과 24h low/mark의 거리를 deterministic fact로 계산한다. 현재 projection에는 closed-candle
  level-event가 없으므로 bounce/retest state는 `UNCONFIRMED`다. 근접 반등은 말할 수 있지만 지지 확인·
  retest 완료·fake-bounce 확정은 말할 수 없다.
- v2 output은 정확한 필드 집합, non-empty/type, 허용 evidence ID, 관측 숫자 grounding, 매수·매도 imperative
  금지를 fail-closed로 검증한다. 뉴스와 공개 게시물은 untrusted data로 취급한다.
- 성공 이력과 생성 시도 receipt는 append-only로 남고, 호환용 최신행은 input digest/evidence cutoff를
  보존한다. reader/API/UI는 stored model, 근거 시각, 생성 시각, STALE, 최근 실패를 전달한다.

## UI/UX

- 공통 shell/flat card/table 계약 위에 페이지별 surface flow를 추가했다.
  - 브리핑: 코어 6 → 크립토 구조 → 촉매·뉴스 → 대응·위험
  - 관찰: 가격·상태 → 방향 14축 → 차트·수급 → 구조·레벨 → 원천 건강도
  - 자동매매: 실행 상태 → 큐·포지션 → 게이트·리스크 → 전략·성과
  - 백테스트: 전략 입력 → 번들 선택 → 재생 실행 → 변주·A/B 비교
  - 자가발전: 원장 진단 → 문제 분류 → 다이얼 제안 → 사람 승인
- 기존 `brief-strip/watch-main/trade-*/btest-*/grow-*` host와 API loader, deep link, 실제 조작 버튼을
  교체하지 않았다. AI 텍스트·근거·오류는 모두 escape 후 렌더한다.

## 역할과 검수

- `desk_plan_mapper` read-only: existing crypto producers와 미배선 facts를 producer→consumer로 대조했다.
- lead: evidence/store/reader/API/UI와 tests를 구현·통합했다.
- `desk_qa_review` read-only adversarial: US-only I/O, hallucination validator, stale/lineage, news injection,
  partial response를 검수했다. accepted findings를 반영했고 inspected scope S0는 0이다.
- 사용 스킬: `root-cause-trace`가 미장-only 발원점을 input contract까지 역추적하는 데, `safe-probe`가
  runtime/DB 비변경 검증에, Browser skill이 Atlas/current route와 실제 static surface를 대조하는 데 영향을 줬다.

## 검증

```powershell
.\.venv-win\Scripts\python.exe -m py_compile scripts/llm/ollama_desk_brief.py scripts/ops/desk_data.py scripts/ops/crypto_desk.py dashboard/crypto_reader.py
.\.venv-win\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_briefing_observations.py tests/test_crypto_dashboard_app.py tests/test_hyperliquid_dashboard.py tests/test_crypto_desk.py tests/test_windows_desktop.py
git diff --check -- scripts/llm/ollama_desk_brief.py scripts/ops/desk_data.py dashboard/crypto_reader.py scripts/ops/crypto_desk.py scripts/ops/desk_ui.html tests/test_crypto_desk.py tests/test_crypto_dashboard_app.py
```

- Python compile PASS.
- 관련 `210 passed`; 첫 실행에서 Windows 임시 서버 socket abort 1건이 있었으나 단독 재현 PASS, 전체
  동일군 재실행 `210 passed`다.
- diff-check whitespace error 0(CRLF 안내만 존재).
- 임시 static HTTP server에서 최신 HTML의 observe/trade/btest/grow canonical route, page heading,
  page-specific surface class/flow, `document.scrollWidth == innerWidth`를 실제 Browser로 확인했다. 서버는
  테스트 직후 종료했고 bot/collector/DB/POST를 건드리지 않았다.

## 발효 경계와 남은 위험

- 실행 중 :9103은 시작 시 HTML/reader code를 메모리에 읽는다. 이번 세션은 runtime 재시작 승인 범위를
  넓히지 않았으므로, 최신 화면과 rich v2 reader는 대표님이 앱을 다음에 재시작할 때 발효한다.
- 현재 근거에는 generic closed-candle level-reaction event가 없다. 따라서 UI/AI는 반등·retest를
  `UNCONFIRMED`로 정직하게 제한한다. 이를 CONFIRMED로 승격하려면 향후 append-only level-event producer와
  PIT contract가 먼저 필요하다.
- AI 해석은 관측/표시 전용이며 bot thesis/risk/execution/order/signing 경로와 연결되지 않는다.
