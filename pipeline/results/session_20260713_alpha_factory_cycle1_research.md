---
type: session_result
date: 2026-07-13
campaign: 알파 팩토리 루프 (post trade-rebuild)
cycle: 1 (조사)
status: research-complete — 착수 순서 판정 대기
---

# 알파 팩토리 cycle 1 — 이중트랙 조사 종합

> §7-8① 이중트랙(외부 investigate ×2 + 내부 researcher) 병렬. 모든 load-bearing 주장 lead 가 0-A 실코드/실데이터 대조.

## 🔴 결정적 발견 — "성적표 음수 = 알파 부재"는 거짓. 측정 환경이 깨졌다.

W29 성적표 전 엔진 net R 음수가 알파 품질 신호가 **아님**을 내부 조사가 file:line 으로 규명, lead 가 검증:

1. **"주간" 성적표가 실은 누적 전체** (코드+실증 이중 CONFIRMED)
   - `trade/learn/weekly_review.py:181-182` `run_weekly_review` → `load_raw_trades(tpath)` = trade_log **전체를 date-window 없이** 로드. `week_label`은 파일명/제목 전용. 프로덕션 호출부 `self_evolution_scheduler.py:120-121`도 window 없음.
   - **실증**: `2026-W27.md` vs `2026-W29.md` net R **byte-identical**(MaxPainPin -0.8995·LSRFlatFunding -0.5056·FearGreedExtreme -0.3322 등 10+ 엔진). 진짜 주간 코호트면 불가능. → 오래된/레거시(pre-fix·pre-source_engine·EXEMPT) 매매가 값 지배.
2. **귀속 붕괴** — ZoneScenario 셀 net R -0.2482 **n=95(38%)** = source_engine 비어 원엔진 복원 실패. n_linked_decisions 114/251 → **137(55%) 미링크로 loss 분류 제외**.
3. **unprofiled_default 30(45%)** = `_PROFILE_EXEMPT` 엔진(차트패턴·MaxPainPin·TrendlineBounce·AlBrooks 등)이라 설계상 귀속 불가. W29 최악 엔진 대부분이 이 집합 → "나쁜 알파" vs "측정 불가 알파" 구분 불가.

**판정: 성적표 음수 = 귀속 아티팩트 + 시스템 드래그 혼합 우세. 이 성적표로 "전략 OFF" 판정 금지 — 귀속·windowing 을 먼저 고쳐야 D10(나쁘면 OFF)이 성립.**

## 근본 = payoff<1 시스템 드래그 (전 엔진 공통, 알파 문제 아님)
- W29 실측: conviction 0.6-1.0 버킷 **WR 53.3%인데 avg_net_r -0.1642** = 절반 넘게 이기고도 손실 = winner<loser. payoff 0.68(session_20260708). PROGRESS.md:43-47 손익비대칭 **B-0/B/D/E 루프 미완**.
- **payoff<1 시스템에선 어떤 신규 알파도 구조적으로 net 음수 강제.** 알파 사냥이 아니라 이 뿌리 제거가 선결.

## 외부 알파 조사 (적대검증 — 뻔한 알파는 공짜 edge 아님)
| 알파 | 판정 | 프로젝트 적용 |
|---|---|---|
| OFI/마이크로구조 | HFT(1~2초)·중소알트 한정, BTC/ETH 메이저 fee 후 edge≈0. Book-level true OFI=L2 호가 필요=계산 불가 | 1m+ taker CVD 는 약함·decay. confluence 입력만 |
| 펀딩/베이시스 방향 | **forward R²=0, 방향예측 REFUTED**(Presto). carry=yield이지 방향 아님 | soft prior 만 — 기존 LSR/regime observe 와 정합(신설 불요) |
| 청산 캐스케이드 fade | 소진 후 V-반전 CONFIRMED, momentum 추종 REFUTED(소매 트랩). 크기 미검증·낙하칼 | 기존 capitulation/approach observer 확장 |
| 크로스에셋 lead-lag | 동시상관 CONFIRMED, **SPX→BTC 선도 진입알파 REFUTED**(양방향·15초). DXY 역상관 레짐flip | 신규엔진 부적합. macro soft-prior 유지(DXY 상수화 제거 권고) |
| **옵션 감마/GEX** | **peer-reviewed CONFIRMED**(FRL 2026) — Deribit 만기 V자 반전, ATM OI 높고 net gamma<0 최강. max-pain 단독=조건부/반증 | **max-pain 너머 저활용 데이터. Deribit 공개 API로 net GEX 부호 업그레이드 = 최강 net-new 후보** |

## 신규 알파 후보 랭킹 (측정 복구 후 착수)
1. **Deribit 만기 감마(GEX) 반전** — 근거 최강(peer-reviewed), 저활용 데이터, 발화조건 명확. fee-adjusted 크기는 paper 검증 필요.
2. 청산 소진 반전 — 기존 observer 확장(신설 아님).
3. (크로스에셋·펀딩·마이크로구조 = confluence/soft-prior, 대부분 기존 존재 → via-negativa)

## 5-SSOT 플러그인 배선 체크리스트 (신규 엔진 1개 = ~8지점, TrendlineBounce 템플릿)
1 엔진파일 `trade/strategy/engines/<name>_signal.py` · 2 registry `registry.py:183-228 _CRYPTO_ENTRY_PLUGIN_SPECS`(끝 append)+라벨 · 3 sl_basis `trade/levels/basis.py` · 4 thesis `trade/entry/thesis_type.py ENGINE_THESIS`(DESIGN.md:93 구경로 stale) · 5a scenario `zone_scenario.py:162 _route_scenario_type` · 5b profile그룹 `cross_engine_confluence.py:41` · 6 profile `engine_profile.py _PROFILES` 또는 `_PROFILE_EXEMPT` · 7 전략소속(R_research catchall 자동) · 8 roster 핀 `tests/test_engine_roster.py`. (roster/thesis/sl_basis 테스트가 fail-closed 강제.)

## 권고 (착수 순서 — 대표님 판정 대기)
신규 알파 사냥·엔진 OFF 판정 전 **측정 뼈대 복구가 선결**(뼈대는 전략을 감당하도록 다듬는다 = 북극성):
1. **성적표 주간 windowing** — `run_weekly_review` date-window(ts 7일) 슬라이스. 현 누적은 신규 알파를 레거시에 묻어 음수로 위장.
2. **귀속 정합** — ZoneScenario 38% source_engine 붕괴 + 55% 미링크 실제 원인(fire 시점 공백 vs pre-fix 레거시) 실측 후 복구.
3. **payoff 비대칭(#1 근본)** — PROGRESS.md B-0/B/D/E 완주. payoff<1 이면 신규 알파도 음수 강제.
→ 그 후 **Deribit GEX 반전 엔진**을 첫 실알파로 5-SSOT 등재.

---

## 실행 결과 — 슬라이스1(성적표 windowing) 완료 (대표님 "측정 뼈대 복구 먼저")

**변경:** `filter_positions_by_close_ts` 에 배타 상한 `max_ts` 추가([cutoff, max_ts)) → `build_learning_positions` 스레딩 → `weekly_review._iso_week_bounds`('YYYY-Www'→[월,다음월) UTC) + `build_weekly_review`/`run_weekly_review` window 스레딩(ISO주 라벨→정확 windowing, 비-ISO→rolling lookback 7일 `CRYPTO_WEEKLY_REVIEW_LOOKBACK_DAYS`).

**실데이터 실증(read-only):**
| 지표 | 누적(구 버그) | W28 windowed(신) |
|---|---|---|
| n_positions | 252 | 48 |
| n_linked | 115 (46%) | 48 (**100%**) |
| ZoneScenario 셀 | -0.2482(붕괴) | **+0.1219**(건강) |
| Breakdown net R | -0.16 | -0.65 (실제 주간) |

**핵심 발견 2건:**
1. **슬라이스2(귀속 복구) 불필요** — 55% 미링크·38% ZoneScenario 붕괴는 거의 전부 **레거시 아티팩트**(source_engine 배선 이전 pre-fix). windowing 이 이를 제거 → 최근 주 귀속 100% 링크. via-negativa(이미 해결된 것 안 고침). 연구원 "window 먼저 → 측정" 권고 적중.
2. **payoff<1 시스템 드래그는 진짜**(측정 아티팩트 아님) — windowed W28 도 전 엔진 음수(CupAndHandle -0.99·Breakdown -0.65…). 다음 실작업 = PROGRESS.md 손익비대칭 B-0/B/D/E 루프(별도 캠페인). 이게 안 풀리면 어떤 신규 알파도 구조적 음수.

**⭐2-lens REFUTE 가 S2 프로덕션 회귀 적발 → 같은 슬라이스 봉합:** quant-reviewer 가 잡음 — 스케줄러(`self_evolution_scheduler.py:148`)가 `week_label(now)`=**현재 주**를 KST 월 01:00 발화 시 넘겨, windowing 활성화되면 **매주 빈 성적표**(현재 주 방금 시작 + UTC 하한이 8h 미래). lead 가 앞서 "W29 windowed=0" 관측했으나 스케줄러 연결을 놓침 → 2-lens 가 커버. **봉합**: ① 스케줄러 `week_label(now - timedelta(days=7))` = 직전 완료 주 ② `_iso_week_bounds` **KST 프레임**(라벨·trade ts 정합, ±9h smearing·미래하한 제거). 실증: 스케줄러가 넘길 W28(KST) = **52 포지션·100% 링크·16엔진**(비어있지 않음 ✓). safety-auditor·quant 둘 다 라이브러리 apply-now·S0/S1=0.

**검증:** windowing TDD 15 테스트 PASS(ISO경계 KST·filter 상한·windowing 통합·누적 회귀보존·스케줄러 직전주 wiring) · 전체 pytest EXIT=0 · build_learning_positions 전 소비자 max_ts default ""=no-op(사이징 무누출) · 2-lens REFUTE S0/S1=0(safety+quant 수렴, S2 프로덕션 회귀 즉시 봉합) · lookahead 3가설 rejected(retrospective windowing).

**잔여 S3(defer):** ① KST 라벨↔UTC/KST 경계 미세 smearing(KST 통일로 대부분 해소) ② 빈/파싱불가 close_ts 보수 제외(closer ts 상존이라 저위험). **다음:** payoff 비대칭 B-0/B/D/E 루프(신규 알파의 구조적 선결) → 그 후 Deribit GEX 엔진.
