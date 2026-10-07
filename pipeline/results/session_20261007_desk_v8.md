# 2026-10-07 데스크 v8 — 시안 승인 → 실데이터 데스크 연결

## 목표
대표님 지시: 시안(아티팩트 JtwoMyoLTpns1XDzzquRf1 v8) 그대로 실제 데스크(:9113, 테일스케일 :8446)에 연결. 미장 지수는 상단 테이프로, 브리핑 우측 맨 위에 일정 달력(지표 과거 결과·예상·해석), 시작 화면 약 2초. Codex가 만든 데스크는 제거.

## 변경 (커밋 650dc2ac + 후속)
- `ui/desk/src/lib/{shell.js, desk.js, data.js, lwc.js}`, `App.svelte`, `main.ts`, `desk.css`, `index.html` — 시안 이식. 데이터 = 데스크 피드 + readmodel 축(1분 갱신). 예시 값 0(포지션·주문·청산·성과는 캠페인·주문·자본 축, 비면 빈 상태).
- Codex 데스크 제거: `ui/desk/src`(Svelte 컴포넌트·워커·토큰·생성 타입), `ui/desk/tests/*`, `scripts/production-browser-qa.mjs`, SCREENS.md의 Codex 계약 절. Codex의 미커밋 Rust 변경(readmodel 스키마 4종·`kernel/projection/desk.rs`·`strategy_registry/inspection.rs`, 16:39–16:42)은 surface 재빌드 때 상주 투영을 거부하게 만들어(`projection columns differ from domain schema`) 되돌림. 원본 백업 = 세션 scratchpad `codex_desk_backup/`(임시 위치).
- `rust/crypto-surface`: `GET /api/v1/feed/{name}`(`--feed-root`), 일반 경로 성분·`.json`만 허용, 루트 밖 404.
- `scripts/ops/crypto_desk_feed.py` → `data/runtime_v3/deskfeed`(ARCHITECTURE §3-2 row z). 커맨더 job `crypto-desk-feed` 5분(:03).
- `scripts/ops/crypto_macro_refresh.py` — 레이크 매크로 산출물 단일 갱신 주체(Arm A `macro-releases`는 이미 무동작). 커맨더 job `crypto-macro-refresh` 매시 :25, 단일 writer 잠금.
- 1분 갱신 때 관찰 차트의 확대·위치 유지.

## 실행한 검증
- `vite build` 성공, `svelte-check` 0 오류 0 경고.
- `cargo check/build -p crypto-surface`(CARGO_BUILD_JOBS=2) 성공, surface teardown → ensure, `/api/v1/feed/market.json`·`sym/BTC.json` 200, 상위 경로 404.
- 피드 1회 실행 46초, 5.7MB(옵션 944종목·도미넌스·매크로·패키지 포함).
- 브라우저(:9113) 7개 화면 열람, 콘솔 오류 0. 글로벌 바·시스템 화면이 control·health 실제 값 표시.
- `crypto_operator.py autotrade-off --dry-run` 정상(기록 없음).
- 커맨더 `/api/jobs`에 두 job 등록 확인.
- `safety_invariant_check`: `crypto_desk_feed.py`의 `fapi.binance.com` 경고 3건 = 공개 시세 GET(klines·openInterestHist·fundingRate), AGENTS §2 허용 범위로 판단.
- 테스트 스위트는 돌리지 않음(봇 가동 중 호스트 규칙, 데스크 테스트는 Codex 것이라 삭제).

## 남은 위험
1. **상주가 진입을 한 번도 시도하지 않음** — whynot `FUNNEL_COUNTER trigger:LATE_BARS_NO_ENTRY` 9,275(15:41 이후 전부). 지도·여유 R 문제와 별개로 봉 도착 타이밍 판정이 모든 트리거를 막는다. 엔진 작업 필요.
2. 오더북: 엔진 `BOOK_UNAVAILABLE`(NO_READY_PIT_BOOK…) + 이 브라우저 망에서 바이낸스 공개 REST·WS 모두 실패 → 실시간 호가 미제공(패널에 사유 표시).
3. health `CONTROL_INBOX: operator inbox is missing` — 운영자 inbox 파일 없음. 첫 커맨더 명령 때 생성되는지 확인 필요.
4. 백테스트 화면 = 빈 상태(data/replay_v3/runs 없음, 커맨더 실행 경로 없음).
5. 지표 결과 해석은 FRED 첫 발표값이 들어온 뒤(매시 :25 job) — 발표 직후 몇 분이 아니라 수 시간 지연. ForexFactory 주간 JSON에는 실제값이 없다.
6. 레이크 매크로 예상치 단위 결함(FOMC 비스케일 bp, NFP ×1000) — 데스크에서 정규화, 원천 미수정.
7. 구조: `shell.js` 템플릿 + `desk.js`(시안 이식 JS)를 Svelte가 올리는 방식. 화면별 Svelte 컴포넌트 분리는 후속.
8. 국면 배경 셰이더는 CSS 그라데이션만(npm `shaders` 추가는 의존성 승인 대상).

## 후속 사고 (20:4x)
- 19:54 상주 FAILED `resident checkpoint budget: storage plan is not clean` — ARCHITECTURE §3-2에 row z(데스크 피드)만 넣고 `config/v3/storage_policy.toml`에 같은 store가 없어서 arch_mismatch. 정책에 store z 추가 → `maintain --plan` arch_mismatch=0(커밋 d19c549a).
- 재기동은 `minute backfill has no bounded contiguous admission proof`로 거부(40분 공백을 이어 붙이지 못함) → 상태를 `data/runtime_v3_archive/v58_20261007b`로 이동(삭제 0, README) 후 새 genesis(20:43, PID 38596). surface는 세대 번호 역행(GENERATION_REGRESSION)으로 재시작 필요했음. 21:06 runtime_live=true, 진입 차단.
- `LATE_BARS_NO_ENTRY` 카운터는 새 genesis 따라잡기 구간에서 이미 10,815 — 따라잡기(과거 재생)도 셈에 들어간다. 실시간 구간에서 진입이 막히는지는 이 합계만으로 판단할 수 없음(정정).
- 매크로 갱신: `expectation` = Kalshi 옛 티커 응답 없음으로 실패, `actual` = FRED가 HTML 응답으로 실패, `surprise`만 성공 → 지표 실제값 자동 갱신은 아직 동작하지 않음.
- 커맨더는 job을 순차 실행 → 긴 매크로 갱신이 봇 keepalive를 막지 않게 분리 실행으로 바꿈(b82b2a1d), 매시 27분.
