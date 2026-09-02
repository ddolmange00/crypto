---
type: session-result
status: completed-with-deferred-boundaries
date: 2026-08-21
scope: crypto-desk-briefing-data-plane
---

# Crypto Desk briefing data plane/UI update

## 결과

Atlas `DESK_DATA_IMPLEMENTATION_PLAN.md`의 crypto Task 10~12와 Task 13의 격리 통합 범위를
Crypto Desk에 적용했다. 실제 앱 진입점은 `scripts/ops/crypto_desk.py`의 :9103이고, 전달받은 :8768은
`/api/surface`·`/api/markets`가 없는 Atlas 정적 시안이었다.

## 구현

- `briefing_observations.py`: 실행 원장과 분리된 macro/public WAL SQLite, immutable evidence,
  point-in-time cutoff, verified identity/HTTPS/secret-query 가드, last-success 보존.
- `fetch_macro_releases.py`: BLS HTTP-200 application status/series shape 검증, CPI/core CPI/NFP/
  unemployment/AHE actual, Faireconomy pre-release consensus, BLS ICS schedule reconciliation,
  source-isolated Retry-After와 발표창 cadence. 실패/skip 뒤에도 기존 official actual/model/revision/
  reaction facts를 schedule-only 행이 지우지 않는다.
- `fetch_public_figure_posts.py` + registry: verified RSS/Atom originals, source-namespaced post identity,
  25-word excerpt, institution RSS 5분/public figure 10분, per-source failure/retry isolation.
- `crypto_reader.py` → `desk_data.py`: macro/public/health를 한 cutoff로 read-only 투영하고, health
  freshness는 last attempt가 아니라 last success 기준으로 계산한다. 공식 schedule mismatch는 표시만 하고
  로컬 hazard `at_utc`를 바꾸지 않는다.
- `desk_ui.html`: `today/macro/people/whales/flow` deep link, 실제/설문/모델/이전/수정/서프라이즈,
  components, BTC/ETH/NQ/DXY reaction, confirmation/counter-case/invalidation/missingness, verified original
  link, source health를 표시한다. `xyz:*` HIP-3 equity는 기본 crypto whale 표에서 제외하고, 외부 텍스트와
  링크는 escape/HTTPS allowlist를 통과한다.
- `crypto_desk.py`: BLS actual 30/60/120초 발표창과 T-1h wake, schedule 일 1회, people source별
  5/10분 cadence. 한 원천의 Retry-After는 해당 원천만 skip한다.

## 적대 검수와 보완

사용 역할: `desk_plan_mapper`(계획/코드 mapping), `desk_ui_mapper`(실제 포트·Atlas mock·안전경계),
`desk_qa_review`(독립 adversarial QA). 채택 finding은 모두 회귀 테스트로 잠갔다.

- 24시간 sleep이 다음 발표창을 건너뛰는 scheduler 결함.
- 전역 max Retry-After가 BLS/Faireconomy/people 원천을 함께 지연하는 결함.
- SQLite connection context manager를 close로 오인한 Windows handle 누수.
- BLS 실패 뒤 최신 schedule-only snapshot이 기존 actual/model/revision을 지우는 결함.
- 실제 발표 전 actual 저장을 허용하는 PIT lookahead.
- RSS GUID의 원천 간 충돌, BLS HTTP-200 오류의 OK 위장, 빈 ICS의 OK 위장.
- source health stale을 last attempt로 계산한 사실성 오류.
- public URL credential-like query key 저장/표시 가능성.
- macro 카드의 revision/reactions/counter-case/field-level missingness 누락.

최종 독립 QA 판정은 S0 0이다. 신규 account/order/broker/signing/live capability는 없다.

## 검증

- `.venv-win\Scripts\python.exe -m pytest -q tests/test_briefing_observations.py tests/test_crypto_dashboard_app.py tests/test_hyperliquid_dashboard.py tests/test_crypto_desk.py tests/test_windows_desktop.py`
  - 201 collected, 201 passed.
- 동일 변경 Python 6파일 `py_compile`: pass.
- `git diff --check`: whitespace error 0(LF→CRLF warning만 존재).
- runtime snapshot secret regex와 신규 코드 order/signing/broker regex: match 0.
- 격리 temp DB + 수집기 없는 HTTP server(:19105)로 실제 Browser smoke:
  - CPI actual/survey/model/previous/revision/surprise 정확 표시.
  - components, BTC/NQ/DXY reactions, confirmed direction, counter-case, invalidation 표시.
  - ETH reaction 미수집을 `데이터 결측`으로 표시.
  - 앞선 smoke에서 verified people original, HIP-3 `xyz:SMSN` 제외, hash deep link, news XSS text
    escaping(`img[src=x]` 0)을 확인.
- safe probe 전후 운영 상태: macro/public DB는 미생성 유지. `runtime.sqlite3` 327680 bytes,
  mtime `2026-08-11T03:52:55.9967972Z`; `learning.sqlite3` 86016 bytes,
  mtime `2026-08-09T15:45:42.7940467Z`로 불변.

## 완료 경계와 이월

- 실제 source collector와 실제 :9103 runtime은 기동하지 않았다. 명시승인 뒤 temp persistence로 단발
  public-read smoke를 수행한다.
- source health는 mutable latest receipt라 미래 receipt를 과거 cutoff에 노출하지는 않지만, 당시 receipt를
  복원하지 못한다. Task 18 replay 전에 append-only health history가 필요하다.
- model-nowcast/components/cross-asset reaction의 실제 producer는 이번 inspected scope에 없다. UI는 이를
  추정하지 않고 명시적 결측으로 표시한다.
- Atlas stock Task와 crypto Task 18~20 decision bundle/authority promotion은 구현하지 않았다. 이 프로젝트는
  mainnet public-read + paper-shadow, 주문/서명 capability 0 경계를 유지하며 `LIVE_DECISION`을 허용하지 않는다.
