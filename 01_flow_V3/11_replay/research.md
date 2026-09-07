---
type: research
status: active
updated: 2026-08-01
component: 11_replay
---

# 11_replay 자료조사 (착수 실측 — R0에서 확장)

## 확인된 기존 자산 (2026-08-01 실측)
- 설계: `01_flow_V3/REPLAY_LAB_DESIGN.md`(705줄, 코덱스) — 제품정의·virtual runtime·PIT·DatasetManifest·모드(CLI) 완비. 미구현.
- 재사용 후보 코드: `execute/shadow.py`(결정론 fill)·`execute/queue_model.py`(passive)·`observe/capture.py`(프레임 조립)·`learn/{trials,acceptance}.py`(홀드아웃·판정 — 2026-08-01 durable/결함 봉합 완료).
- 문제 SSOT: `SYSTEM_AUDIT.md` 11계층(③정의만/④없음/⑤틀림 31절) + `CODEX_SYSTEM_DESIGN.md` PROBLEM-00-01~05.
- 환경: swiftc 6.3.1 arm64 실재(`/usr/bin/swiftc`) — 네이티브 앱 셸 설치 0으로 가능.
- 렉 단서: 대시보드 `/api/crypto/v3_status` 15s+ 무응답 1회 실측(2026-08-01) — 프로파일 필요.
- 봇 상태: 정지(포지션 0 · kill 래치 `drawdown:limit` epoch 177 잔존).

## R0-1 — REPLAY_LAB_DESIGN 판정 요지 (2026-08-01 · 전문은 조사 에이전트 산출, lead 채택)

- **가능성 확정**: 도메인 01~08 판정 로직에 벽시계 직접 호출 0건 — virtual clock 차단 지점은 실질 `app/ticks.py:312` 한 줄. `test_shadow_e2e_smoke.py`가 이미 실조립+가짜 transport+핀 시계로 종단 완주(선례).
- **필수 계약 2**: ①HistoricalTransport의 `received_monotonic`과 VirtualClock 합성 monotonic은 **같은 좌표계**(아니면 `observe/quality.py:102` cache_age로 전 필드 STALE→진입 0) ②replay 조립 시 **inert notifier 명시 주입**(미주입 = `notify_startup` 무조건 발신 → 대표님 폰 알림).
- **데이터 판정**: 1차 소스 = Binance 공개 아카이브(data.binance.vision) — klines(2019-12~)·markPriceKlines·fundingRate·metrics(OI/LSR/taker 5분)·bookTicker·bookDepth(2023-01~). 파생지표 REST는 30일 한계라 아카이브 필수. 로컬 관측 store는 보존 3일/30일 → 데이터셋 소스 부적격(fidelity 교차검증용). 재구성 불가 = forceOrder 청산 스트림·매크로/뉴스/GEX → 해당 무기는 replay 영구 abstain.
- **설계 정정 5(문서 stale)**: SqliteTrialLedger 기존재(신설 금지) · bookDepth 아카이브 실재(SYNTHETIC 강제 과보수) · LSR/taker도 30일 한계(OI만이 아님) · 08 동적 격자 재현 기각(StrategyBundle 확정 — **2026-09-03 (b) 개정: 격자 재현이 리플레이 기본 채점이 됨**, 기각 기록은 역사) · maker/queue_model 기각(프로덕션 taker-only).
- **재사용 확정(신설 금지)**: simulate_aggressive_fill·simulate_protective_triggers·app/fees·capture+builder watermark·risk/engine·scan_disposition/risk_decisions 분모 plane·SqliteTrialLedger·AcceptanceSpec.
- **lead 판정 3건 확정**: 패키지=`auto_trade/replay/` 단일 · 매뉴얼 실행기=`manage/playbook.py` 프로덕션 소유 · `ticks.py:312` 수정은 R1-2+2렌즈.

---

## 2026-09-08 — S06 사전 프로파일 (lead, cProfile, ETHUSDT 2026-08-02~31 데이터셋, step 5m, warmup 6048, max_ticks 240, 격리 runs_root)

| 항목 | 값 |
|---|---|
| 240 틱 벽시계 | 약 64s (`run_replay` cumtime 64.48s) → **≈ 267 ms/틱**(단일 심볼) |
| `app/scan.py:_scan_symbol_sync` | 240회 44.0s = 183 ms/틱 (틱당 스캔이 지배) |
| ├ `observe/capture.py:build_symbol_frame` | 240회 24.1s = 100 ms/틱 (6TF 캔들 프레임 조립) |
| ├ `app/scan.py:_judge_frame` | 240회 19.6s = 82 ms/틱 |
| │ └ `levels/book.py:build_level_book` | 273회 15.7s = 58 ms/호출 (레벨북을 매 틱 재계산) |
| `replay/driver.py:_drive` | 1,681회 25.3s |
| `app/boot.py:close_store` | 1회 **25.0s**(런 종료 체크포인트 — 짧은 런에서 비중 큼) |
| asyncio/thread join 대기 | 스레드풀·프로액터 대기가 cumtime 상단을 차지 — 실제 CPU 는 스캔 경로 |

시사점(S06 계약 입력, 결정 아님): ①틱당 비용의 약 2/3 가 프레임 조립+레벨북 재계산 — 확정봉 캐시·증분 레벨북(변경된 봉만 갱신)이 1차 가속 후보 ②`close_store` 25s 는 런당 고정비 — 배치 런에서 store 체크포인트 전략 검토 ③30일 5m = 8,640틱 × 267ms ≈ 38분(멀티심볼이면 심볼 수 배) — S04 멀티심볼 설계 시 심볼별 프레임 조립을 공유 시계에서 병렬화할지 결정 필요. 동일 입력·경로·결과 digest 보존이 가속의 완료 조건(§11 S06).
