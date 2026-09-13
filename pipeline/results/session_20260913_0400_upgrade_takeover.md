---
type: session_result
status: in_progress
updated: 2026-09-13
tags: [crypto, v3, takeover, upgrade, dx, desk, data, strategy]
---

# 2026-09-13 04:00 — 코덱스 인수 + 매매 시스템 업그레이드 (lead = Claude Fable 5.1)

대표님 지시(2026-09-13 04:1x, 원문 요지): "코덱스 작업 종료하고 여기서 이어간다(한도 소진). 기존 계획에서 방향을 틀어
진행 중인 것을 파악해 쭉 진행. 수집 데이터 무결 수집 + 매매 필요 데이터 추가 수집(청산 히트맵 등 조사분 활용) ·
UIUX 스킬(impeccable)로 새 데이터 화면을 깔끔·세련되게 · GPT 리서치 + 코덱스 astra xhigh 검수 + opus/sonnet 일꾼,
내가 지휘자(토큰 효율) · 전략/시나리오/선후관계 파이프라인 조사·개선 · TF별 데이터 활용 + **변화율**(단일 수치 → 매매 참고 가능) ·
차트 작도(빗각) · 봉 개수 확대 · 차트 매매기록 롱/숏 방향 표시 · 매매 아쉬운점 전부 분석 · 섀도우 매매 분석 체계 ·
자가발전 시스템 + 그 과정·할 일이 한눈에 보이는 페이지 · 커밋·재가동 자유 승인."

## 0. 인수 실측 (04:1x KST)

| 항목 | 실측 |
|---|---|
| 코덱스 | 03:43 KST 이후 소스 수정 0 (한도 소진). 결과 문서 `session_20260911_desk_exposure_execution.md` = "DX00~DX09 진행 중" |
| 작업 트리 | 미커밋 155파일 변경(+28,389/−2,287) + 신규 76파일(소스 10·테스트 55·문서/번들). 마지막 커밋 `d9e52681` |
| 봇 | PID 27508, 09-11 09:41 KST 기동(1d18h). **부팅 직후부터 `_record_cash_observations` 가 매 manage 틱 실패** — `'CaptureReceiptIntent' object is not callable` 146,636회 + `terminal capture error cannot precede its expectation` 73,318회. cash 관측 경로가 42시간 눈먼 상태(진입·청산·보호 경로는 정상 로그) |
| S12 A/B 러너 | PID 41884/17256/44228/33404 생존, arm-a replay DB 계속 갱신 중 |
| 데스크 | :9103 PID 18804(04:18 KST 재기동), 5페이지 렌더 확인 |
| 코덱스 채널 | `codex exec -m gpt-6-astra` ping OK · `codex --search exec -m gpt-5.6-luna` 리서치 OK(R1·R2 산출) |
| GPT web(Chrome) | Claude in Chrome 미연결 → GPT 리서치는 codex CLI(웹검색)로 대체 |
| 회귀(코덱스 트리, 샤드 병렬) | C(learn/manage/risk) 1 failed/3373 passed · B(infra/execute) 15 failed/1781 passed · 소비자 1 failed/986 passed · A(app)·D(observe/replay/scenario/…) 진행 중 |

## 1. Goal Contract

- **목표 결과**: (a) 코덱스 트리가 전 회귀 green 으로 커밋되고 봇이 그 코드로 재기동돼 cash 관측 오류가 로그에서 0이 된다.
  (b) 관측 계층이 TF별 level·velocity·acceleration(변화율) 벡터와 추정 청산 히트맵(공개 데이터 기반, ESTIMATE 라벨)을
  생산·영속하고 Desk 관찰 페이지가 이를 표시한다. (c) 봉 수집 창이 엔진(구조·지표)과 Desk 차트 모두에서 확대된다.
  (d) Desk 차트에 롱/숏 방향이 구분되는 매매 마커와 빗각(회귀 기울기)·자동 추세선 작도가 표시된다.
  (e) 09-11 감사 + R2 로드맵 1~5(현금경로 포획률·트리거 시점 전제 재검증·FVG 출생/현재 사실 분리·펀딩 포함 BE·전체 경로 MFE/MAE)가
  구현·검증된다. (f) 섀도우 매매 분석 체계(가족/레짐/시나리오/레이어별 기대값·PF·MAE/MFE·포획률·비용 분해)와
  자가발전 페이지(드리프트·실패원인·실험 후보·승격 상태·할 일 보드)가 실데이터로 동작한다. (g) 5페이지가 impeccable 기준으로 재정돈된다.
- **검증**: `.venv-win/Scripts/python.exe -m pytest tests/auto_trade -o addopts= -q`(샤드 병렬 동일) · `pytest tests --ignore=tests/auto_trade` ·
  `node tests/desk_chart_harness.mjs` · `node tests/desk_navigation_harness.cjs` · `./ctl bot status` + 재기동 후 `logs/v3_runtime.log` 에서
  `cash path observation failed` 0건 · 브라우저 실화면 스크린샷(1440/375) · codex astra xhigh REFUTE(슬라이스별).
- **제약**: 실거래·주문/서명·계정 코드 0(불변) · kill/심볼제한/risk-gate/duplicate-guard 우회 금지 · `.env`/키 수정 금지 ·
  S12 고정 arm·운영 원장 보존 · `git reset/checkout` 일괄 정리 금지 · 유료 API(CoinGlass 등) 가정 금지(추정값은 ESTIMATE 라벨).
- **경계**: 허용 = `00_auto_trade/src/auto_trade/**`, `tests/**`, `scripts/ops/**`, `dashboard/**`, `01_flow_V3/**`, `PHASE.md`,
  `pipeline/results/session_20260913_*`. 금지 = `data/**`(운영 DB 직접 편집), `.env*`, 타 프로젝트 디렉터리·프로세스.
- **반복 전략**: 슬라이스 1개씩(회귀 green → 커밋 → 필요 시 재기동). 실패는 로그·테스트 출력이라는 새 증거를 보고만 조정. 같은 blocker 3연속 = 보고.
- **완료 조건**: §1 목표 (a)~(g) 각각의 검증 출력이 본 문서에 인용됨.
- **일시정지 조건**: 유료 구독/키 발급 필요 · 실거래 관련 코드 요구 · 타 프로젝트 침범 · 같은 blocker 3연속.
- **증거 기록**: 본 파일 + `pipeline/results/session_20260913_upgrade_bundle/`.

## 2. 착수 게이트

- 목적(owner 발화): 위 지시 인용. 진짜 목표 = **더 정밀하게 매매해 고수익**(수집 무결·데이터 확장·변화율·차트 작도·UI 는 그 수단).
- 상위 문제(§3-K): "변화율 하나만" 예시 → **관측값이 level 스칼라로만 소비되는 클래스** 전수(OI·funding·LSR·taker·CVD·depth·price·ATR·basis).
  "청산 히트맵" 예시 → **공개 데이터로 계산 가능한데 유료로 간주돼 미구현인 원천 클래스**(추정 청산·spot CVD/basis·교차거래소 OI/funding·옵션).
  "마커 롱/숏" 예시 → **차트 위 매매 사실이 방향·레이어·결과 없이 표시되는 클래스**.
- 시스템 계층: 01 observe(수집·지표) → 02 levels → 03/04 strategy·scenario → 06 risk → 08 manage → 09 learn → Desk(scripts/ops·dashboard).
- 공통 계약: PIT(available_at ≤ decision) · SourceMetricIdentity/SourceAvailability(DX01) · MarketEvidenceState(DX02) · 단일 주문 경로.
- 동원: lead(지휘·통합·최종 검수) · 리서치 = codex luna --search(R1·R2 완료) · 구현 = opus 일꾼(배타 파일) · 대량 편집 = sonnet ·
  검수 = codex gpt-6-astra xhigh REFUTE + safety-auditor/quant-reviewer(맥락독립) · UI = impeccable 스킬.
- 검증 명령: §1 검증 항목.
- 경계: §1 경계.
- A+ 기준: ① 재기동 후 24h 로그 Traceback 0 ② 관찰 페이지에 TF×지표 변화율 히트맵 + 추정 청산 밴드가 실데이터로 렌더 ③ 차트 마커가 롱/숏·레이어·결과(R)로 구분 ④ R2 1~5 항목별 테스트 반례 존재 ⑤ 자가발전 페이지가 "다음 할 일" 을 실데이터 드리프트에서 생성.
- 관습해 명명: "코덱스 미완 트리를 버리고 HEAD 로 되돌린 뒤 새로 시작" → 기각(28K 라인 DX 구현 유실). 채택 = 샤드 회귀로 결함 클러스터화 → 일꾼 병렬 수리 → 체크포인트 커밋.
  두 번째 관습해: "청산 히트맵은 CoinGlass 키 없이는 불가" → 기각. 채택 = OI·가격·taker·펀딩으로 확률적 귀속 + 레버리지 tier prior 로 추정 분포 생성, `!forceOrder` 로 보정(R1 §1).

## 3. 리서치 산출(GPT gpt-5.6-luna + 웹검색, 2026-09-13)

- [R1 데이터 확장·변화율·무결성](session_20260913_upgrade_bundle/research/R1_data_features_gpt_luna.md) — 상위 10: spot aggTrade CVD/basis · receipt/PIT 게이트 · depth 시퀀스 복구 · Bybit/OKX OI·funding · 확률적 청산 히트맵 v1 · TF별 level/velocity/acceleration 층 · Binance 옵션 IV/GEX · coverage 대시보드 · DefiLlama 스테이블 · ETF/F&G.
- [R2 파이프라인·전략·관리](session_20260913_upgrade_bundle/research/R2_pipeline_strategy_gpt_luna.md) — 로드맵 12: ① 캠페인 현금경로 위험·포획률 ② 트리거 시점 전제 재검증 ③ FVG 출생/현재 사실 분리 ④ 펀딩 포함 BE ⑤ 전체 경로 MFE/MAE ⑥ 시나리오 log-odds + 상관 증거 dedup ⑦ 목표 노출 컨트롤러·deadband ⑧ 레이어 예산·add/re-add 불변식 ⑨ OBI/CVD/absorption 트리거 ⑩ 가족별 관리 정책 ⑪ WFO+PBO/DSR+보정 ⑫ queue-aware maker·세션/주말 드리프트.
- 내부 감사(09-11) §4.1~4.12 와 정합 — R2 1~5 는 감사 발견의 구현 순서와 동일.

## 3-b. 모델-독립 계획 검수 (codex gpt-6-astra xhigh, 05:3x KST) — [원문](session_20260913_upgrade_bundle/research/A1_plan_review_astra_xhigh.md)

accepted 13건 전부 실코드 대조 후 채택(lead 판정). 계획에 반영한 교정:
- **S0-1** 캠페인 집계 단위: `learn/calibration.py:1544` 가 포지션 행별 평균 — 캠페인 현금·위험 분모를 먼저 합산한 뒤 기대값·PF·분산(100분할 불변). **S0-2** 포획률은 R2 의 gross 식이 아니라 **기존 `learn/attribution.py:340` 현금경로 계약 유지**(Π(t)=누적 순현금+잔량 실행가능 청산가치, 종결점 포함, peak≤0/결측=null, 손실 음수 허용, R 분모 명명). **S0-3** 자가발전 자동 변경 금지 목록: 체결·비용 모형, PIT/coverage 정의, 라벨·지평·R 분모, holdout/trial, kill/risk/중복방지/endpoint — `learn/acceptance.py:601` 봉인 계약 안에서만 사전 위임 누적 범위로 파라미터 승격.
- **S1-4/5/6 히트맵**: Δ(OI×가격) 대신 **계약 수량 ΔOI** 와 가격 재평가 분리, ΔOI 를 롱/숏으로 임의 분할하지 않고 **가정별(레버리지 tier·방향 prior) 조건부 분포 + 민감도**로 표시(단일 "예상 청산 USDT" 금지). forceOrder(심볼별 1초 마지막 주문)로 레버리지 분포·전체 청산량 보정 불가 → 평가 대상 = "이 스트림에서 관측될 사건", 예측 봉인 후 미래 구간 평가, 가격 통과 소진과 관측 소진 이중 차감 금지. `leverageBracket` 은 서명 USER_DATA(`infra/market_data.py:97` 공개 allowlist 충돌) → 계정 API 추가 금지, 출처·효력시점·버전 붙인 공개 표 또는 "가상 유지증거금 가정" 명시.
- **S1-7 변화율**: 불규칙 45/90s 표본은 **실제 시간 간격으로 미분**(가속도도 시간으로 재나눔), 원천 버킷·revision 단위 dedup(정상 새 관측 vs 오래된 응답 반복 구분), 5m→1m 보간 금지, 공백·최소 독립 표본·σ=0 명시, CVD=같은 창 ΔCVD/거래량, funding 추정 rate vs 실제 정산 분리, basis 부호 단일화(`(perp−index)/index`). 기존 `app/flow_reader.py:217` 과거 기준창·lag 허용오차 계약 보존.
- **S1-8 시나리오 갱신**: 횡단 dedup 만으론 부족 — 원천 사건·파생 계보·겹치는 창 추적으로 **새 정보만 갱신**, 감쇠는 경과시간 기준, TTL·구조 무효화 > hysteresis, 상관·보정기는 과거 학습창 고정, `materializer.py:74` 겹치는 해석이라 다중클래스 강제 정규화 부적절, `exp(logit)+ε` 는 확률 하한 아님.
- **S1-9 봉 확대 위험**: `market_view.py:149` 가 전체 봉을 해시 → 앞쪽 봉만 늘어도 evidence ID 변경 → `materializer.py:138` 이 digest 차이를 새 episode 조건으로 사용 → **계산 구간 revision 과 새 종결봉 사건 ID 분리 후에만 엔진 봉 수 변경**.
- **S1-10 노출**: 목표 노출 전에 READY 청구·취소 불일치(`opportunity_gate.py:512` vs `:885`) 통일, target 은 filled·pending 차감 증분 상한으로 환산해 기존 `allocation_cap` 과 **한 번 min-combine**, gross 별도, `joint_allocation.py:2131` deadband 전 취소 생성 교정.
- **S1-11 BE**: `누적 순현금 + 잔량 청산손익 − 실제 출구비용 = 0` 을 수량·호가 깊이로 풀기(예상 funding 별도 시나리오, 보호 stop 후퇴 금지). **S1-12 MAE/MFE**: `exit_review.py:1516` 이 decision journal 소비 → 가격 경로→복기→통계 소비자 연결 + mark/contract/실행가능 현금 극값 분리·max-gap 보존.
- **S2-13 차트**: 표시용 GET 이 엔진과 다른 revision·cutoff 를 보일 수 있음 → 시점 라벨 분리, 추세선은 `SwingTouch.confirmed_at` 보존(확인 전 구간 사후 작도 금지), 확대 조회 요청 예산·429 검증.
- 추가: 42h cash 관측 결측은 재기동과 별개로 **영향 캠페인 목록·지표별 적격성·복원 불가 null** 기록(소급 금지) · 전제 재검증 전체 경로(`watcher.py:234`, birth/persistent/trigger 전제·validated_through·semantic revision → intent→예약→submit→pending) · 실험 분모·계보(미체결·거절·미종결 포함, 시장 충격 블록, 전체 시도 횟수, S12 arm, holdout 소진). 삭제 = R2 gross 포획률·bracket 계정 API·FVG birth/live 재구현(`L1 evaluators.py:30` 기구현 → 지속 전제 검증에 집중).
- **채택 순서(A1)**: receipt·사건 식별·현금/표본 단위 → 관리·노출 통합 → 파생 특징·추정 모형 → 성과 평가 → 최종 UI. 최소 검증 세트 10개 = 원문 말미.

## 4. 진행 로그

### 4.1 42h cash 관측 결측 — 증거 (05:4x KST, 읽기 전용 probe `runtime.sqlite3?mode=ro`)

| 항목 | 실측 |
|---|---|
| `position_cash_observations_v1` 행수 | **0** (테이블 생성 이후 단 한 행도 없음 = cash path 관측은 09-11 09:41 부팅 코드에서 시작부터 무효) |
| `capture_receipts` 행수 | 145,066 (실패 receipt 누적 — `cash_path_source_write_failed`) |
| 영향 지표 | 현금경로 포획률·실행가능 청산가치 MFE/MAE·cash-path coverage 는 **09-11 09:41 ~ 재기동 시각 사이 열린 모든 포지션에 대해 null**(복원 불가, 소급 금지 — A1 추가 항목) |
| 무영향 | 진입·청산·보호 스톱·펀딩 정산 원장(`shadow_account_fills` 등)은 정상 기록(로그 상 manage decision·fill 정상) |
| 처리 | 재기동 후 첫 manage 틱에서 행 생성 여부 확인(§4 후속). 영향 포지션 목록은 재기동 직후 같은 probe 로 확정해 본 절에 추가 |
| 영향 포지션(08:5x 확정, 읽기 전용 `shadow_account_fills`, 09-11 00:42Z~09-12 23:56Z 체결 보유) | **24개** — BNB short c237…(09-10 07:00~09-11 12:42, 7체결), SOL short 9981…, BTC short 0992…, ETH long b99e…, XRP long 61f5…, XRP short 66e9…, BTC short 7e18…, BNB long b7ab…, SOL long 1115…, XRP long 9935…, BNB long 50c6…, BTC short d2ac…, SOL short b0f8…, XRP short 0361…, BTC short 7d98…(재기동 시점 보유), BNB long 8aba…, ETH short 4f4c…, SOL short 7950…, BNB long 7689…, ETH short f2e8…, XRP short e99c…(9체결), ETH long a10c…, ETH short 905f…(재기동 시점 보유), BNB short cd6b…. 이들의 cash-path 지표(현금경로 포획률·실행가능 청산가치 극값·cash coverage)는 **null 고정**(소급 금지) |
| 재기동 후 검증(08:5x, 부팅 +2분) | 로그 Traceback 0 · `cash path observation failed` 0 · ERROR 0 · `position_cash_observations_v1` **32행**(부팅 전 0) — 라이브 결함 종결. 새 WARNING 1종: 매 manage 틱 `campaign_batch ApprovalConflict: exposure parent campaign …`(보호 경로 무영향, 아래 §4.3) |
| 근본원인(06:5x 확정) | 현 트리 `app/manage_execution.py:2060` 이 `expectation.receipt_intent()` 로 **@property 를 호출**(`learn/capture_completeness.py:143`) → TypeError → bare except 가 WARNING 으로 삼킴. 코덱스 미커밋 diff 의 `+` 라인(HEAD 에는 비호출형만) — 수리 일꾼(U0)에 전달, cash 관측 행 실기록 테스트 추가 지시 |

### 4.3 재기동 후 라이브 경고 1종 (08:5x KST) — U0-b 로 이관

- `manage tick: 1 position(s) errored … ('campaign_batch', 'ApprovalConflict: exposure parent campaign is missing or ambiguous')` — `infra/exposure_targets.py:614`. 원인 가설(코드 대조 전): 구 코드에서 태어난 보유 포지션 2건은 캠페인 원장(`trade_campaigns_v1` 0행)에 부모가 없어 캠페인 배치가 매 틱 실패(보호 경로는 무영향, 캠페인 관리 액션 차단 + 5s 마다 경고). 처리 = U0-b 항목 D(레거시 포지션의 pre-campaign 경로 1회 disposition 또는 boot reconcile 시 `legacy_migration` 합성 루트 결속 — 설계 노트 대조 후 택1, identity/현금 불변).

### 4.4 체크포인트 커밋·재기동 (08:4x~08:5x KST)

- 커밋 `77c8f00c` (661파일, +103,668/−2,367; bundle 기계 산출물 json/patch/junit/sqlite/zip/소스 사본은 .gitignore). 최종 회귀(트리 정지 상태, `C:/pt/*` basetemp): app `1466 passed` · infra+execute `1796 passed, 1 skipped` · learn+manage+risk `3401 passed` · 나머지 `3 failed, 3087 passed`(replay 궤적 3건) · 소비자 `995 passed, 1 skipped`.
- `./ctl bot restart` 08:5x KST → PID 15092, 하트비트 정상, kill_entries=0, 보유 2. 데스크 재기동 PID 32868(`/api/status` 200). 실사고 교훈: `--basetemp=C:\\pt\\D`(Git Bash 백슬래시) → 드라이브 상대경로 `C:ptD` → 레포 루트에 pt* 5개(3,641 tmp dir) 생성 → 삭제 후 커밋; 메모리 `feedback-pytest-basetemp-windows` 기록.

### 4.5 대표님 09:3x 지시 — 빗각 14봉 하드코딩 → U9 클래스 교정 착수

- 인정: 빗각 창 = `TREND_ATR_PERIOD=14` 결박(엔진 `indicators.py:492·629` + 차트 `desk_data.py:3736` 이중 결박). 클래스 = TF 무관 봉수 고정 시간지평(H).
- [R3 리서치](session_20260913_upgrade_bundle/research/R3_horizons_gpt_luna.md)(GPT luna+웹): 14=ATR 관례이지 추세각 기간 아님 · 알고리즘 값 = log-close OLS β(시간축=실제 timestamp)+ATR 정규화+HAC t-stat/R² · N 30/50/100 · TF 별 S/M/L 지평표 · 지표 관례(RSI/ATR/ADX 14 등)는 per-bar 유지 · 피벗 k TF 별 2/2/3/3/4/4/5 · 보관 1m 2d…4h 1y…1d 3y · 증분 동기화 규칙.
- [전수 인벤토리](session_20260913_upgrade_bundle/maps/horizon_census.md)(researcher): H 35행(무기 전개 ~95 상수, TF 파생 2곳뿐) · P 15행(~55 상수, warm-up 배수 중앙화) · S 11(10/11 이 20) · F 31(per-TF 표 4개) · K 8. 정체성 영향: frame_id(전체 봉 해시)·evidence digest(`slope_lookback` 포함)·episode key·LevelBook id·replay 요구세트·warm-up 계약 버전.
- 설계 = [01_observe/plan.md#u9-horizons](../../01_flow_V3/01_observe/plan.md#u9-horizons). 착수 = U9-a(워크트리: `observe/horizons.py` 정책 SSOT + `observe/regression.py` 빗각(S/M/L, timestamp 회귀, HAC t) + 차트 drawings 3지평·TF 별 피벗 k). U9-b(엔진 소비자 이관·캔들 이력 저장소·fetch 파생·정체성 분리·replay 버전)는 U4 착륙 후.

### 4.6 impeccable 크리틱 (dual-agent, 10:0x KST) — [스냅샷](../../.impeccable/critique/2026-09-13T00-15-38Z__scripts-ops-desk-shell-html.md) · [사본](session_20260913_upgrade_bundle/research/critique_desk_20260913.md)

- 점수 **20/40**(Acceptable 하한). AI slop 아님(반사 1·2차 회피, side-stripe 1건 `:1209`). B 검출기의 low-contrast 는 흰 배경 가정 오탐(A 실측 대비 7.79~17.59:1 PASS) — 진짜 문제는 **크기**(관찰 9~10px 요소 26+·<12px 51 가시).
- P0 ① 관찰 차트 price-line 라벨 14개가 플롯 우측 60% 덮음 ② TV iframe 이 휠·키 `3`·Tab 가로챔(집 차트와 15m BTC 중복 ≈900px) · P1 ③ KILL 버튼 위계·토글 상태/동작 미분리 ④ 내부 문자열(`ValueError…`, 경로, `_README` blob) 노출 · P2 ⑤ font-size 24종·radius 6종·`:root` 2벌·죽은 CSS.
- 접근성: `aria-live` 0, H2 0, `<main>` 0, `aria-current` 0, `title` 37. 자율 판정(대표님 부재): U8 = P0 2건 → P1 2건 → P2 스케일 통일 순, 판단→근거→원천 위계 유지, "빈칸 수를 세어 보여주기" 채택.

### 4.7 U7 섀도우 분석·자가발전 페이지 착륙 (10:4x KST, 커밋 `192153a9`)

- 워크트리 패치 `C:/pt/U7.patch`(8파일 +2,322/−13) 적용: `dashboard/shadow_analytics.py`(episode=position_id 단위 롤업 → 10축 그룹·7d/30d/all PIT 창·KST 일 롤업·미종결 분리·MAE/MFE 두 basis 분리·드리프트(순환 블록 부트스트랩 σ, 2σ×2창, ≥20 episode, metric 극성)·실험 registry(`data/replay/trials.sqlite3`)·자동 변경 금지 정책표·할 일 보드(severity×recency)), `/api/self_improvement`, 자가발전 영역 재구성(진단→성과 분해→registry/정책→기존 graduation/roster). 변경 금지 = 새 mutation 0.
- 검증 인용(lead 재실행): desk 6파일 `386 passed in 120.89s` · `node tests/desk_chart_harness.mjs` 59/59 ok. 일꾼 실데이터 smoke: 107 episode, 10축 합계 대사 일치, 렌더 undefined/NaN 0.
- 생산자 갭(정직 표기): `mark_path_*` 0/107(재기동 후 리뷰부터 생성), `cash_capture.v2` 23행 전부 `liquidatable_cash_path_not_recorded`(08:48 재기동 전 cash 미기록 — 이후 리뷰부터 측정), `excursion_basis` 51/107 미선언, `scenario_kind` 조회 불가(JSON 내부만), `policy_version` 8/107, trial ledger 런타임 경로 없음(오프라인 CLI만). 데스크 재기동 PID 60872(`/api/self_improvement` 200, 212KB).

### 4.8 라이브 사고 — watch 워커 사망 → kill 래치 (09:30~09:36 KST) → 핫픽스 `56dcc53d` (10:1x KST)

- 증상: 09:30:44Z 부터 `loop watch tick failed: TimeoutError`(4s 예산) 연속 5회 ×6 → 00:36:56Z `critical worker watch exhausted its restart budget; tripping kill authority` → `kill_entries=1 reason=worker_critical:watch` → 신규 진입 차단(보호 경로 정상). 데스크 헤더 KILL 표시로 발견.
- 원인(로그+코드 대조): 구 코드 태생 보유 포지션 2건이 `inventory_layers_v1` 부모 행 없음 → `infra/exposure_targets._owners:614` 가 `exposure parent campaign is missing or ambiguous` 로 **발행 전체 거부**(49회) + `runtime physical clock is newer than exposure decision`(2회, µs 동률). 그 발행 실패 경로가 4s 예산을 넘겨 watch 틱 사망.
- 핫픽스(lead 직접, 3곳): `_owners` 레거시 부모 = `campaign_id=None` owner 로 유지(수량은 노출에 계속 반영, >1 캠페인만 ambiguous; 바인딩 없는 working order 는 `_legacy_parent_of` 로 표현) · `_merge_desired_sources` 레거시 증가 명시 거절 · `_assert_runtime_visible` 1ms 허용(`RUNTIME_CLOCK_TIEBREAK_TOLERANCE_SECONDS`). owner dict 는 `ExposureAllocationInput(**owner)` 로 splat 되므로 추가 키 금지(첫 시도에서 41건 실패로 확인). 테스트 3건 추가. 검증: exposure 파일 `83 passed`; gate/watch/campaign/ledger/risk `413 passed in 498.63s`.
- 조치: 재기동(PID 38832, 10:09 KST) → `kill-clear --metric worker_critical` → kill 정상. 재기동 후 3분: watch 실패 0·발행 실패 0·Traceback 0. 잔여 = manage 레인 캠페인 배치가 레거시 BTC short 에 대해 매 틱 `physical lifecycle requires a nonempty campaign identity`(보호 무영향) → U0-b 항목 D(레거시 부모 1회 disposition 후 배치 제외).

### 4.9 U6 시나리오 log-odds 가중치 착륙 (10:2x KST, 커밋 다음 절 참조)

- 패치 `C:/pt/U6.patch` 적용(base 707b5293, 현 tip 과 충돌 0): `scenario/weights.py`(순수 reduction `Σ c·2^(−Δt/half_life)` ±3.0, 클러스터×window_revision 1회 기여, 경과시간 감쇠, TTL/구조 > hysteresis, window_revision = 종결봉 `<tf>@<close_time>` — A1-9 해소), `ScenarioHypothesis` 추가 필드(`log_score`·`evidence_share`+`not_probability`·`status`·`dwell_cycles`·`evidence_ledger`…; digest 는 시계 평가값 제외 → 감쇠만으로 revision 생성 0), scan seam +15. 검증(lead 재실행): scenario+store+scan `476 passed in 39.55s`; 일꾼 app 스위트 `1466 passed`. 잠재 S2: DX03 `weight` 와 `evidence_share` 공존(Desk 는 evidence_share+not_probability 표시로 이관 예정), `hypothesis_sets` reaper 없음. 모델-독립 검수 미실시(다음 astra 라운드 대상).

### 4.10 astra 코드 검수 A2 (11:0x KST) — [원문](session_20260913_upgrade_bundle/research/A2_code_review_astra_xhigh.md) · accepted 18(S0 7 · S1 8 · S2 3), 전부 반례 재현

- **U2(learn)**: S0-1 `calibration.py:1300` COALESCE 관계 보충이 과거 조회 통계를 바꿈(available_at 유지) → revision 별 적용 필요 · S0-2 캠페인 표본 계약이 조건부(관계 없으면 position 별 회귀, 부분 종결 부모 포함) · S0-3 `exit_review.py:357` mark-path 평단이 REDUCE 후 ADD 에서 틀림(115→110) · S1-10 v1 committed proof 저장소의 v2 이행 경로 없음(brick 은 올바른 보호).
- **U7(desk analytics)**: S0-5 position 단위 집계 = 캠페인 분할 불변 아님 · S0-6 체결 `visible_at` 미검사·현금관측 상한 없음(PIT 누수) · S0-7 capture supplement(철회) 무시 → `read_reviews_with_cash_capture` 재사용 · S1-12 GET 이 쓰기 가능 store 생성(스키마 설치·v2 rebind) · S1-13 청산 `net_pnl=None`→0 본전 처리 · S1-14 ≥20 검사가 지표 유효 표본 아님(z −4056) · S1-15 펀딩 절댓값(수취를 비용 악화로).
- **핫픽스(exposure)**: S0-4 1ms 허용이 미래 봉인 행 통과(available_at 엄격·HWM 만 허용 → `_book()` 현재 테이블 읽음) → 행 단위 written/visible 엄격 검사 추가 · S1-8 `campaign_id=None` owner 가 `ExposureAllocationInput` 검증(`risk/models.py:1199`)·`manage_execution.py:1847` 정렬·`exposure_targets.py:718` 축소 목표에서 실패 → 레거시 owner 는 target 행에서 제외(inventory 만) · S1-9 `_legacy_parent_of` skip 이 pre-ledger ADD 잔량을 버림(140→100).
- **U6(scenario)**: S1-11 `materializer.py:168` 이 매 scan 새 객체 → 원장/dwell 초기화(감쇠 0.4445 vs 0.4546) · S2-16 64개 퇴출이 dedup 기억 삭제 · S2-17 `scan.py:1204` 장애 TTL 경로가 state/weight 만 갱신·Desk 가 `weight` 표시 · S2-18 TF 간 동일 원천 dedup 미확정.
- Desk 차트 = apply-now. 처리: 핫픽스 S0-4/S1-8/S1-9 는 lead 즉시 재핫픽스 + U0-b 통보, U2·U7·U6 은 fix-worker 3명(F1/F2/F4) 워크트리 배정, 검증 목록 10개는 각 워커 완료 조건에 편입.

### 4.11 2차 전체 회귀 (커밋 `c42d33c5` = 핫픽스+U6, 11:0x~ KST, `C:/pt/*2`)

- app `1 failed, 1465 passed in 1815.75s` — 실패 = `test_loops_architecture.py::test_cadenced_loop_never_overlaps_ticks_and_records_failures`(1ms 간격·4ms sleep 타이밍 테스트, 5샤드+일꾼 동시 부하에서 `assert 2 == 1`) → 격리 재실행 `1 passed in 1.91s` = 부하 flake(코드 결함 아님) · infra+execute `1799 passed, 1 skipped` · learn+manage+risk `3401 passed` · 소비자 `1032 passed, 1 skipped` · 나머지(D) 진행 중.

### 4.12 2차 kill 래치(10:4x KST) → 핫픽스 2 `76e67baf` (10:5x KST)

- 검수 S1-8 예견대로 재발: 후보 발행 시 레거시 owner 가 `ExposureAllocationInput(**owner)` 로 들어가 `campaign_id must be non-empty text` ×30 → watch 5연속 타임아웃 → kill epoch 71. 핫픽스 2 = 게이트 미커버 owner 루프에서 `campaign_id None` 제외(inventory 는 portfolio 포지션으로 이미 가격 반영) · `_owners` 레거시 ADD 잔량 보존 · `_assert_runtime_visible` 행 단위 `written_at/visible_at > cutoff` 엄격 거절("sealed in the future") · `_campaign_add_origins` None-safe. 테스트 +2, exposure `84 passed`, gate+watch `72 passed`. 재기동 PID 16872 + `kill-clear --metric worker_critical` → kill 정상(10:51 KST).
- 미해결 가설: 발행 실패 경로가 왜 4s 예산을 넘기는가(정상 발행 소요도 미측정) — 재기동 후 `slow blocking operation watch` 로그로 실측 예정; 초과 시 `DEFAULT_WATCH_TIMEOUT_SECONDS`(4.0, 코드 기본값·dial 없음)/interval 쌍 조정 검토.

### 4.13 3차 kill 래치(manage 워커, 10:5x KST) → 핫픽스 3 `888e6a10` (11:03 KST)

- 핫픽스 2 후 manage 레인이 레거시 BTC short 의 캠페인 계획을 공동 배분·발행 끝까지 실행(`campaign_increases 4.46~8.94s`, CPU 3.4~4.5s)하고 원장에서 실패 → 4s manage 예산 5회 초과 → `worker_critical:manage` kill(epoch 72). 핫픽스 3 = `effect_store.parent_has_campaign_layers()` 값싼 probe + `_execute_joint_campaign_plans` 가 배분 전에 레거시 부모 계획 제외(포지션당 1회 WARNING, 이후 무음; 긴급/보호 경로 무영향). 테스트 probe +1, manage campaign/cash/allocation `140 passed in 318s`. 재기동 PID 61244 + 래치 해제(11:03 KST).
- U9-a 착륙 `143bafd1`(observe+desk `1465 passed`, 하니스 61/61), 데스크 재기동.
- 2차 회귀 D 완주: `3 failed, 3112 passed in 2851s` — 실패 3건 = 알려진 replay 궤적 테스트(U0-b 조사 중), S06 정체성 테스트는 편집 중에도 통과.

### 4.2 U0 수리 클러스터 진행 (06:5x KST)

- **replay 샤드 41F/17E 의 정체**: 54건 = **Windows MAX_PATH 260**(`LongPathsEnabled=0`, 내 `--basetemp` 121자 + fixture 깊이 145자) — 코드 결함 아님; 1건 = `learn/trials.py` `clock=lambda` 기본값이 spawn ProcessPool 에서 pickle 불가(S18 시계 주입 × S06 병렬 레인 충돌) → 모듈 함수 `_utc_now` 로 교정; 3건 = U0 인프라 클러스터(위 2060 + `infra/exposure_targets.py:182` + `infra/trade_campaign_ledger.py:2102`). 검증: `test_dataset.py` 짧은 basetemp `37 passed`, `test_date_selection.py` `42 passed`, s06 pickling `1 passed`, learn trial 3파일 `88 passed`, replay 전체(짧은 basetemp) `6 failed, 500 passed`(그중 3 = 동시 편집으로 `run_id` 흔들린 flake, 격리 재실행 `3 passed`; 3 = 인프라 클러스터). **규약: replay 포함 회귀는 `--basetemp=C:\pt\<x>` 처럼 ≤114자.**
- **U1 Desk 차트 완료(일꾼 보고, lead 대조 전)**: `_fill_markers` → `{ts, price, entry, action, side, quantity, net_r, close_reason, label}`(limit 60) · `_CHART_TFS` 표시창 `{1m:360, 3m:360, 5m:480, 15m:480, 1h:600, 4h:480}` + `_LIVE_LEVEL_LIMITS` 분리(기존 값 유지) · 요청 TF 만 대용량(poll weight 15 유지) · `drawings`(회귀 빗각 = 엔진 `normalized_slope`×ATR 재사용, 스윙 피벗 추세선 = `confirmed_swing_highs/lows` + `LevelConfig.swing_pivot_k`, `confirmed_at` 전 파선/후 실선) · `chart_cutoff` 캡션 · 마커 = 롱 ▲(상승색)/숏 ▼(하락색)/추가 0.7배/청산 ● 색=net_r 부호 · 기본 가시 150봉(`setVisibleLogicalRange`) · wire 캔들 `t/o/h/l/c/v` 로 절단(139~176KB → 44~56KB). 검증 인용: `node tests/desk_chart_harness.mjs` → `59 ok, 0 실패`; desk pytest 8파일 `317 passed in 82.55s`; 확장 스윕 `606 passed in 112.60s`. navigation harness 는 playwright 미설치로 미실행. 데스크 재기동(06:5x, PID 55604, `/api/observe` 200). lead 실화면 대조(07:1x): 15m 480봉·롱/숏 마커·`회귀 빗각 14봉 · -0.03 ATR/봉`·지지/저항 추세선(확정 전 파선)·cutoff 캡션 렌더, 콘솔 오류 0.
- **U2 측정 계약 완료(일꾼 보고, 07:2x)**: U2-1 표본 단위 = 캠페인 episode — `calibration_observations` 에 추가형 열 `risk_cash`·`episode_id`(write-once), `_episodes()/_fold_episode()` 가 (episode_id|position_id, correlation_cluster) 로 **현금/현금 재합산** 후 통계·n_eff·digest fold(싱글턴 = 기존 행 byte-identical), `_CODE_DIGEST` v1→v2(라이브 calibration 커밋 증거 0행이라 rebind 경로). **단 `trade_campaigns_v1` 이 라이브 runtime.sqlite3 에 아직 없어(구 코드 가동) 재기동 전까지는 잠재 수정.** U2-2 = **변경 없음**: 현 트리 `exit_review.py:1634/1670` 이 이미 `derive_cash_capture`(metric_version `cash_capture.v1|v2`, basis `position_lifecycle_net_cash_quote`, peak≤0→None, 음수 허용, `legacy_ratio` 보존)로 배선돼 있고 반례 테스트(`test_cash_capture.py:66` capture==1.0, `:332` −0.6) 존재 — 감사 §4.1 의 `:1312` 는 stale 워크트리 사본이었음. U2-3 `manage/payoff.py::campaign_breakeven_price`(`C + q(X−E) − qXf = 0`, f=왕복비용/2, `projected_funding_cash` 별도 kw, None 반환; **스톱 생산자에 미배선** — 테스트로 잠금; 반례 91 vs 101 재현). U2-4 `excursion_stats.derive_mark_path_excursion` + 라벨 `decision_samples_entry_r`/`mark_path_entry_r`, 평단 스케줄(수량 변경 시각 분할)·원 진입 위험 고정, coverage `mark_sampled`+max_gap+sample_count, `ExitReviewRecord` sparse 필드 8개. 검증 인용: `tests/auto_trade/learn tests/auto_trade/manage` → `2790 passed in 86.01s`; 소비자 5파일 `172 passed in 50.56s`; 전체 `1 failed, 7611 passed, 1 skipped in 1441.13s`(1F = 긴 basetemp MAX_PATH, 짧은 basetemp 재실행 `1 passed`). 인프라 후속(소유권 밖): `marks_after` 의 `(symbol, observed_at)` 인덱스+이벤트 상한 파라미터, `campaign_position_map(as_of)` 경량 생산자(매 calibration 틱 전체 projection 회피).
- **U0 인프라 클러스터 완료(일꾼 W1 보고, 07:4x)** — 단일 설계 "가시성 fence 는 raw 시계 기록, 저장 written_at/visible_at 는 기록 대상 사건 좌표에서 floor, 동일 replay 는 시계 샘플 없는 no-op, 동일 identity 의 다른 payload 만 conflict"를 전 지점에 적용. 근본원인 10건: ① `scenario_store._record_leg_runtime_receipt`(raise→floor, floored 값 attest→raw, replay 무비교→read-then-compare no-op, seal raise→`MAX`) ② `test_charter_persistence` 가 wall clock 2번째 store 로 fence 를 미래로 ③ `test_notify_wiring` 무시계 runtime(→06 `intent_stale`) ④ boot_reconcile/cash_path 테스트가 ADD 미달 사이즈 parent ⑤ `effect_store:9775` 캠페인/노출 재검이 kill TOCTOU 가드보다 앞서 `KillReTripConflict` 분류 상실 ⑥ `effect_store:4913` digest 업그레이드가 `layer_close_selections_v1` 미반영 ⑦ `test_exposure_targets` blanket `_seal` 패치 ⑧ **`manage_execution.py:2060` property 호출(라이브 결함)** → 수정 + `logger.error` 승격 + `test_wired_capture_manifest_still_writes_the_cash_row_on_a_manage_tick`(되돌리면 재현 `1 failed`) ⑨ `exposure_targets:186` `type is` → `isinstance`(PlaybookDecision) ⑩ `trade_campaign_ledger:2102/2123` µs 동률 raise→floor. 검증 인용: `tests/auto_trade/infra tests/auto_trade/execute` → `1796 passed, 1 skipped in 390.58s`; `tests/auto_trade/app` → `1466 passed in 1042.87s`; replay `test_driver.py -k "not s06"` → `3 failed, 88 passed`. 잔여 = `app/opportunity_gate.py:843` µs 동률 raise(lead 가 07:5x 직접 수정: 1ms 허용오차 + `now=max(now, actual)` floor, `MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE`) — 그러나 3건은 그 뒤에도 **궤적 수치 assertion**(예: `markout -0.392 < -1.0`)으로 실패 → 시계 가드가 아닌 리플레이 거래 궤적 드리프트(코덱스 DX05/06 사이징·노출 변경 영향 추정, 미확정) — 별도 조사 항목으로 이관. 잠재 동류(미관측): `trade_campaign_ledger.py:2391/2416/2578`, `exposure_targets.publish` raise 잔존 · `scenario_leg_runtime_receipts_v1` 소비자 0(생산자 전용 §3-O).

### 4.14 핫픽스 4(가설 세트 CAS 스키마 드리프트) · U4 착륙 · U9-b 디스패치 (11:1x~11:5x KST)
- **라이브 결함 발견(로그 기반)**: 10:50 부팅 이후 매 스캔 틱마다 `ValueError: hypothesis set revision conflict` ×2(`scan.py _advance_evidence_expiry` + `_judge_frame`) — **BNBUSDT 만**(부팅 세그먼트별 0/0/64/64건, 11:03 부팅 후 30 트레이스백).
  - 실측(`runtime.sqlite3` 읽기 전용): BNBUSDT `hypothesis_sets` 97행(seq 101, 마지막 as_of 01:45:32Z=10:45 KST) — 이후 한 행도 못 씀. 다른 4심볼은 08:49 이후 1행(빈 세트).
  - 원인: 저장 `set_digest`(5a4205e699e5…)는 U6 이전 스키마로 계산된 값이고, 현행 `ScenarioHypothesis.digest` 는 U6 believed 필드(status/dwell/evidence_ledger/…)를 포함 → 같은 행을 재구성·재해시하면 70bcc32eff69… → CAS(`record_hypotheses`: `prior.set_digest != digest(previous)`)가 영구 거부. 빈 세트는 어떤 스키마에서도 같은 digest 라 다른 심볼만 살아남았음.
  - 수정 `b47fd203`: CAS 질문을 "저장 문자열 일치"에서 "**작성자가 최신 행을 읽었는가**"로 — 문자열 불일치 시 최신 행을 현행 스키마로 재해시해 비교(`_stored_set_revision_matches`). 진짜 stale 작성자는 여전히 conflict. 테스트 `test_schema_drift_in_stored_digest_does_not_freeze_the_symbol` + 뮤테이션(수정 되돌리면 `1 failed`) 확인. `66 passed`.
  - 재기동 11:2x(런처 PID 46096 / 봇 PID 49792) 후 실측: `scans=16 conflicts=0 errors=0 tracebacks=0`, BNBUSDT 행 97→105(seq 109, as_of 02:28:45Z).
- **U4 착륙** `27eb52f3`: `C:/pt/U4.patch`(23파일, +3,428) 3-way 충돌 0. 메인 대상 회귀 `2366 passed in 120.94s`(observe·strategy·scan·flow/observation store·desk). 워커 자체 회귀 5,180 passed(base 77c8f00c). 신규: `observe/kinetics.py`(시간 지평 SSOT, 부족 기록), `liquidation_prints_v1`, `openInterestHist` 생산자(+1 GET/심볼/틱), obs snapshots `(symbol, observed_at)` 색인, `wilder_atr_series`. 소비자(데스크 UI·무기)는 아직 없음(S3, U5 에서 소비).
- **U9-b 디스패치**(opus, worktree, base 27eb52f3): b1 = 캔들 이력 저장소(`infra/candle_history.py`, 증분 sync·예산제 백필·PIT·gap·데스크 동일 저장소) → `C:/pt/U9b1.patch`; b2 = 엔진 소비자 정책 이관(S/M/L TrendFacts, evidence digest=쓴 창, RV/O5/RS 시간 선언, `_derive_fetch_limits` 정책 파생, replay 버전, LevelBook/피벗 k, 데스크 엔진 표, grep 게이트, census 처분표) → `C:/pt/U9b2.patch`. 브리프 = scratchpad `brief_U9b1_candle_history.md`/`brief_U9b2_policy_consumers.md`.
- **관찰 페이지 실화면 확인**: 15m 차트에 S/M/L 빗각 라벨 렌더(`15m 빗각 S · … ATR/봉 · t …`), 범례에 `빗각 — insufficient_history:15m:L:2016/479` 표기 = L 지평은 이력 저장소(b1) 착륙 전까지 정직하게 "못 그림". 콘솔 에러 0.
- **호스트 부하 관측**: 워커 5~6개의 pytest 동시 실행(python 프로세스 42개, CPU 평균 25%) 중 봇 `lease_acquire 2.1~2.5s`·kill 틱 3.7~3.9s·manage 1-consecutive TimeoutError 2회(에스컬레이션 없음). CPU 가 아니라 sqlite/디스크 경합으로 판단(가설 — 실측은 부하 해소 후 대조). 5연속 시 `worker_critical` 트립 가능 → 모니터링, 트립 시 kill-clear+재기동.

### 4.15 astra A3 검수(핫픽스 4·U4·F2) 수신 · 후속 F 배정 (12:1x~12:3x KST)
- 채널: `codex exec -s read-only -m gpt-6-astra xhigh`, 브리프 = 번들 `research/A3_brief.md`, 산출 = `research/A3_code_review_astra_xhigh.md`(13.9 KB). **S0 없음.** 판정: 핫픽스 4 apply-now(단 forward-schema 행은 TypeError → 사유 있는 ValueError 로 보완 = **핫픽스 4b 커밋**, `10 passed`) · U4 fix-then-apply · F2 fix-then-apply.
- U4 accepted(S1 5·S2 6 중 지정 9건 → U4 워커에 `U4b.patch` 재배정): z_window 부족인데 z 발행(#2) · CVD 결측 후 과거 변화율을 최신값으로(#3) · 청산 프린트 UNIQUE 가 서로 다른 원천 메시지 병합(#4) · 저장 실패 시 큐 선배출로 유실(#5) · 봉 순번 미분이 시간 공백 무시(#6) · stride 기준선 위상 고정·지평별 유효 표본 수 미보고(#7) · OI hist 원시 producer 심볼 검증 부재(#8) · 청산 reader received_at 경계(#10) · kinetics 가 frame identity 밖이라 스냅샷 저장 충돌(#11). rejected(재현 확인): ATR recurrence 404 prefix 동일 · 자기 프레임 값 추가는 lookahead 아님 · openInterestHist allowlist·weight 0(1000회/5분).
- F2 accepted(F2 워커에 `F2b.patch` 재배정 — 1차 resume 은 worktree 검증 실패, 재시도): 미체결 주문 남은 캠페인을 종결 표본으로 집계(#1, S1) · 캠페인 보유시간이 마지막 부모 기준(#9, S2). rejected: 캠페인 0행 grain 불변 · ADD 위험 이중계상 없음 · economics revision cutoff 선적용 · 지표 σ 독립 · graduation GET 쓰기 없음.
- F4 리뷰 서브에이전트(opus refuter + test-auditor) 지적을 F4 에 반영 지시: 64 ledger cap 이 느린 TF 증거 영구 축출(S2-1) · `per_cluster_cap` 창별 적용(S2-2) · W1/MO1 half-life 누락(S2-3) · reaper 미배선 → `ticks.py` 삽입 권한 부여(S2-4) · carry-list 핀(M1~M3) · reducer 예외가 durable write 를 건너뛰는 자기 결함. F4 가 쫓던 replay 3건은 base 부터 red(U0-b 가 시계 원인으로 해결) 임을 통지.
- 라이브: 재기동 후 `scans=91 conflicts=0 errors=0 manage_timeouts=7 escalations=0`(kill 정상). 실무 메모: Bash 에서 worktree 로 `cd` 하면 세션 cwd 가 그 worktree 로 바뀐다 — `git -C <path>` 만 쓸 것(12:2x 실사고, 즉시 복귀).

### 4.16 U0-b·F1·F2b·F4 착륙 · 전체 회귀 가동 (12:4x~13:1x KST)
- **U0-b** `79a747a5`(리베이스 `C:/pt/U0b2.patch`, 12파일 +559/−31): replay 3건 원인 = 노출 발행이 +1µs 시계 타이브레이크에 "clock precedes its evidence" 로 매 manage 틱 raise → campaign batch 가 삼켜 선언된 부분 청산 미실행. `visibility_clock.CLOCK_TIEBREAK_TOLERANCE_SECONDS` SSOT(1ms, byte-identical) + 레거시 부모 durable 영수증 `exposure_legacy_parents_v1`(핫픽스 3 스킵 지점에서 1회 기록). 수렴표: 핫픽스 2/3 메커니즘 유지, 워커의 zero-binding 경로 폐기(4.5~8.9s 재진입 방지). 메인 검증 `637 passed in 521.45s` + replay 3건 `3 passed, 90 deselected in 409.83s`.
- **F2b** `bcffada0`: 미체결 주문·비플랫 상태 캠페인은 open_episodes(사유 포함), 캠페인 보유시간 = 부모 전체 span. `369 passed`, 데스크 재기동 후 자가발전 페이지 렌더(108 에피소드·이상 후보 1·결측 2·승격 후보 1).
- **F1** `63404ec3`: calibration 보충 테이블(과거 cut byte-identical)·캠페인 단위 admission SSOT·mark-path 기준가 reduce 반영·v1→v2 증거 마이그레이션(각 proof 의 data_as_of 로 재판정). lead 추가 = `GraduationCandidate.grain/episode_count` 제안 payload 왕복(구 payload 는 `unrecorded/0`). `917 passed`(learn) + 데스크 승격 6 passed.
- **F4** `93e15fe2`: 11필드 belief carry·`EvidenceWindowGate`·cap 128/보관기한 축출·terminal reducer·1w half-life·`per_window_cap` 개명·reaper `ticks.py` 배선·gate 를 digest 에서 제외. 테스트 충돌 2파일(U4/F2 와 같은 자리에 append) 양측 보존으로 해결, `_ScenarioStore` stub 확장. `664 passed` + node 59 ok.
- **전체 회귀 가동 13:14:22 KST**(5 프로세스 BelowNormal, 로그 `C:/pt/reg{A..E}.log`; 모니터 2개: 샤드 요약행·봇 kill 신호). 회귀 green 이면 `./ctl bot restart`(U4·U0-b·F1·F4 라이브 반영) + 데스크 재기동.
- 라이브 calibration 레인: 재기동 후 오류 0(5분 주기 fold 정상) — A2 #10 "v1 store brick" 은 라이브에서 미발현(F1 마이그레이션은 예방).
- U5(추정 청산 분포) 워커 디스패치(base 93e15fe2). A4 astra 검수(U9-a 회귀/정책 + F4 가중치) 브리프 작성.

### 4.17 astra A4 검수(U9-a·F4) 수신 · 처분 (13:3x KST)
- 산출 `research/A4_code_review_astra_xhigh.md`(14.4 KB), 판정 = U9-a fix-then-apply · F4 fix-then-apply. 순수 함수 56 테스트·차트 하니스 61/61 통과 실측.
- **S0 #1 accepted → lead 즉시 수정**: Desk 파서 `closed = close_ms <= fetched_at_ms` 인데 `CandleBar.close_time = close_ms+1ms`(exclusive) → 취득 시각과 같은 ms 에 "닫힘" 판정된 봉(마지막 1ms 미종결)이 회귀·피벗 입력에 들어감. 수정 = strict `<` + ±1ms 경계 테스트. (표시 전용, 엔진 capture 는 별도 경계.)
- **S0 #2 accepted(정상 생산자 도달성 미확인) → F4b**: `record_hypotheses` 가 `created_at` 만 검사 — 미래 `entry.at`/`last_update_at` 행이 저장·소비될 수 있음(hand-built 반례). 쓰기 검증 + reducer 거부 + 시계 역행 가드.
- S1 #3 reaper 가 보존기간 내 과거 조회의 기준 행 삭제 → F4b(기간 시작 이전 최신 행 + 미봉인 시 최신 visible 행 보존). S1 #4 pre-F4 reader 가 F4 행(`evidence_gate`) 을 TypeError → F4b 판정(동시 배포 계약 명문화 vs 선언적 forward-compat). S1 #5 cap 도달 시 gate-only 증가가 durable 아님(기본 113<128 미발현) → F4b(gate 델타를 digest 에). `WEIGHT_POLICY_VERSION` v1 유지 문제 → F4b bump.
- S2 #6 3m 표시창 480 = 진행봉 포함 시 479 확정봉 → M 부족 → lead 즉시 481 + U9-b1 계약("확정봉 + 진행봉 여유"). S2 #7 `window_bars` vs `bars_in` 비정수 지평 계약 → U9-b2 통지. S2 #8 캔버스 fallback 라벨 미표시 → U8. `policy_digest` 가 K_UI/HAC 미포함 → U9-b2 통지(회귀 구현 버전 결합). retention 표: 1m/3m 이 L+warm-up 150봉 부족 → U9-b1 통지(백필 목표 = retention + warm-up).
- rejected(확인): OLS/HAC 공식·NumPy 대조 t=1.8023 일치 · resolve 하한 방향 · 피벗 k 지연 · 새 종결봉 영구 차단 없음 · 11필드 carry · 실제 5창 producer ±0.75 cap.

### 4.18 astra A5 검수(U0-b·F1) 수신 · 처분 · 재기동 보류 (13:4x KST — 시각은 `date` 실측으로 정정)
- 산출 `research/A5_code_review_astra_xhigh.md`(16.8 KB). 판정 = U0-b fix-then-apply · F1 fix-then-apply(평균단가 수정은 apply-now).
- **S0 #1(U0-b)** `trade_campaign_ledger.py:1162 _available_at` 가 source_cutoff/written/visible 최댓값 전체에 1ms tolerance → +500µs 미래 source 행 허용 + `_dispatch_selection` 이 호출자 cutoff 를 미래로 전진. → **U0-c**(source 는 strict, 물리 stamp 만 tolerance; cutoff 전진 상한 = decision_at).
- **S0 #2(F1)** T2 supplement 관계가 walk-forward T1 prefix 검증에 유입(운영 floor 100 재현: raw 0.0→0.8, walk_forward False→True, ARMED 제안). → **F1b**(prefix 마다 as-of 관계).
- S1 #3(U0-b) ADD disposition 이 보정 stamp 를 물리 fence(`attest_visibility_clock`)에 기록 → seal 이 raw 전달 시 "visibility clock regressed" ValueError(시계 역행 없이도). → U0-c(fence=raw, row=floored). S1 #4·#5·#6(F1: pending 주문 미반영 admission·migration 최신 선택 `ORDER BY id`·재판정을 v1 observed_at 로 저장) → F1b. S2 #7(legacy receipt 첫 실패 미재시도) → U0-c. S2 #8(내가 넣은 grain/episode_count 가 proposal key 를 바꿔 동일 proof 중복 행 + recorded_at 우선 reader 가 구 A 로 신 B 가림) → F1b(키 = proof identity, 두 필드는 저장만). S2 #9(replay oracle 이 production 의 1e-9 step snap 누락) → U0-c.
- rejected(확인): 동일 stamp UNIQUE 충돌 없음 · legacy 재시작 중복 없음(PK+DO NOTHING) · 보호 lane 누락 없음(P0/P1 은 skip 전 실행) · sizing/risk 가 legacy 를 0 취급하지 않음(`project_heat` 전 포지션 합산) · 평균단가 LONG/SHORT 케이스 정확.
- **라이브 calibration 저장소 probe(읽기 전용)**: `calibration_monotonicity 0행·calibration_transitions 0행·code_digest 이미 v2·observations 103행` → F1 migration 은 라이브에서 no-op, S1 #5/#6 라이브 미발현. **재기동 보류 사유 = U0-b S1 #3(ADD disposition seal 실패)·S0 #1** 이 새 코드로 라이브에 들어가므로 U0-c 착륙·회귀 후 재기동.
- Desk 수정 `bc88491b`(A4 S0 #1 닫힘 경계 strict · 3m 481) 커밋, 데스크 재기동(`/api/observe?tf=3m` 200).

### 4.19 전체 회귀 green · U4b 착륙 (14:1x KST)
- 전체 회귀(13:14 가동, 5 프로세스 BelowNormal): A `4781 passed in 168.50s` · B `1832 passed, 1 skipped in 639.23s` · C `2841 passed in 1790.49s` · D(replay) `506 passed in 2984.33s` · E `2 failed, 1067 passed, 1 skipped in 376.08s` — E 의 2건(`test_desk_trade_journal…[21]`·`test_windows_detached_grandchild…`)은 격리 재실행 `7 passed`(부하 flake; 원인 미상 — 매매일지 페이지 경계 테스트는 시각 의존 가능성, 미확인).
- **U4b** `ccb16939`(`C:/pt/U4b.patch` 20파일 +918/−124, base 27eb52f3): A3 지적 #2~#8·#10·#11 전부 반영 + `observed_until` 소비자 배선(exit_review mark reader). 메인 대상 회귀 `2526 passed in 272.08s`. 테스트 충돌 1파일 양측 보존.
- 대기: `C:/pt/F4b.patch`(14:04 도착, 보고 대기) · `C:/pt/U9b1.patch`(12:58 파일, 워커 보고 대기 — 검증 요약행 확인 전 적용 금지) · U9-b2 · U5 · U0-c · F1b.
- 라이브: `scans=222 manage_timeouts=17 escalations=0 errors=0`(부하 중 1회성 타임아웃 누적, 연속 최대 1).

### 4.20 F1b·F4b 착륙 · U5·U9-b1 도착 (14:2x KST)
- **F1b** `2d818241`(base bc88491b, 5파일 +794/−42): A5 S0 #2(walk-forward 가 각 cut 을 as-of 로 재조회 — 100쌍 반례가 floor 100 에서 잠김) · #4(pending 주문·coverage 미완 캠페인 차단 + `calibration_admissions_v1` 철회 이력) · #5(migration 최신 = `(observed_at,id)`) · #6(재판정은 migration 시각 + lineage 열) · #8(proposal key = pre-grain identity). 메인 `930 passed`(learn) · 데스크 승격 6. 라이브 저장소 복제본: metadata 이미 v2·evidence 0행 → migration no-op(open 0.055s).
- **F4b** `280efbc9`(base 901cf652, 5파일 +429/−39): A4 S0 #2(미래 stamp 증거 쓰기·소비 양쪽 거부, 공용 predicate `future_state`) · #3(reaper 가 기간 이전 최신 행·최신 sealed 행 보존) · #5(digest 가 gate 델타 포함) · #4(읽기는 tolerant+WARNING, CAS 재해시는 strict — 핫픽스 4b 가드 유지) · `hypothesis-weights-v2`. 메인 `681 passed`. 뮤테이션 7건 0 생존.
- **U5** `C:/pt/U5.patch`(12파일 +3,734, base 93e15fe2) 메인 적용 충돌 0: `observe/liquidation_estimate.py`·`infra/liquidation_estimates.py`·scan 배선(추정 + 예산제 평가 lane)·bootstrap(bracket 포트를 스캔·리스크가 공유)·Desk 히트맵 패널·`evidence_kind="estimate"`(+`eligible_for_decision` 무조건 False). 가정 13개 표(전부 `unverified initial`, payload·series·화면 3곳 노출). 빠른 묶음 `1656 passed` + 하니스 2종 OK, infra 전체 진행 중 → 커밋 예정. 워커 실측: 틱 비용 중앙값 26.7ms(예산 0.067%), 라이브 `liquidation_prints_v1` 테이블 부재(U4 빌드 재기동 전) → 평가는 재기동 후 축적. `self-reviewed, no cross-model` — 승격 전 모델독립 검수 필요.
- **U9-b1** `C:/pt/U9b1.patch`(12파일 +2,597/−66, base 27eb52f3, 14:20 재생성) 도착: `infra/candle_history.py`(1,271줄) · capture 가 저장소에서 창을 읽고 REST 는 증분(limit 3) · 별도 non-critical 백필 루프(15s/4요청) · 데스크 표시 창 정책 파생(+5 여유, 진행봉 회계) · 백필 목표 = retention + warm-up 150(1m 3,030 · 15m 3,030 · 1h 2,310 …) · ±1ms 배타 경계 테스트. 워커 검증 `4644 passed`(+격리 flake 1) · replay 3건은 base 부터 red(값 동일) + byte-identical 트라젝토리 통과 · store/REST 프레임 byte-identical. 합성 5심볼×7TF 87,675행 15.2MB, 읽기 최악 44ms. 설계 이탈 2건(received_at = 동기화 수신시각 — 노후 가드 보존 · 가시성 seal 대신 monotonic 수신시각) 사유 수용. U5 커밋 후 적용(scan/bootstrap/desk 충돌 예상).

### 4.21 U5·U9-b1 착륙 · U9-b2 도착 (14:4x KST)
- **U5** `120775de`: 메인 infra 전체 `1693 passed, 1 skipped in 422.48s` + 빠른 묶음 `1656 passed` + 하니스 2종. bootstrap 의 bracket 포트 생성 순서 이동(exchangeInfo 공개 GET 1회, 의존성 불변) 확인. `liquidation_estimates.sqlite3` 신규 평면.
- **U9-b1** `005f17f7`: 대상 묶음 `1737 passed in 146.54s` + 하니스. 충돌 2파일(`desk_data.py`·`test_crypto_desk.py`)은 U9-b1 의 정책 파생 표시창(`_display_window_bars` = max(빗각 L·구조 L·CVD L)+5)을 채택 — 내가 넣은 3m 481 리터럴은 상위 해법에 흡수. A4 S0 파서 경계 수정은 유지(`closed = close_ms < fetched_at_ms` 확인).
- 안전 훅 경고 2건(`desk_data.py:4778·6528` "mainnet endpoint string") 실확인 = 공개 현물 시세 GET(`api.binance.com/api/v3/ticker/price`, 기존 코드) — 주문·서명 경로 아님(오탐).
- **데스크 재기동 보류**: U9-b1 데스크는 봇의 `candle_history.sqlite3` 를 읽는다 — 봇이 새 트리로 재기동해 백필하기 전에 데스크만 재기동하면 표시 창이 "저장소 부재" 사유로 비게 되므로 **봇·데스크 동시 재기동**(U0-c 착륙 후).
- **U9-b2** `C:/pt/U9b2.patch`(185 KB, 36파일, 14:26) 도착 — 보고 대기. dry-run 충돌 = `app/scan.py` 1파일(U4b·U5·U9-b1 과 같은 구간).
- 라이브: `scans=259 manage_timeouts=17 escalations=0 errors=0`.

### 4.22 U0-c 착륙 · 전체 회귀 #2 가동 (14:5x KST)
- **U0-c** `7a55af47`(base 730bb8d2, 7파일 +291/−58): A5 S0 #1(evidence 시계 strict·물리 stamp 만 tolerance, dispatch cutoff 는 주문 자신의 approved_at/prepared_at 로 floor — 미래 snapshot 거부, manage 부분 청산은 유지) · S1 #3(fence=raw, row=floored; 전 floor 지점 재감사) · 잔여 후보(`_record_leg_runtime_receipt` 가 stored stamp 반환 → `apply_leg_event` event=raw+1µs 재현·수정) · #7(legacy receipt 성공 후 등록) · #9(oracle 에 step snap). 메인 `896 passed in 467.32s` + replay 3건 `3 passed, 90 deselected in 337.13s`. 워커 잔여 위험: replay `VirtualClock` 이 lane 사이에 정지해 +1µs 타이브레이크가 생기는 구조적 원인은 후속(정정 시 tolerance 전부 제거 가능) · `legacy_parents()` 데스크 소비자 사양만(`crypto_reader._attach_position_plans` 에 `campaign_reason`) — 미배선.
- **재기동 보류 해제 조건 충족** → 전체 회귀 #2 가동 14:59:51 KST(5 샤드 BelowNormal, base 7a55af47). green 이면 `./ctl bot restart` + 데스크 재기동(동시) → 재기동 후 검증 항목: cash 관측 지속 · `candle backfill` lane 로그·`candle_history.sqlite3` 행수 · `liquidation_prints_v1` 생성 · kinetics/추정 청산 series 기록 · hypothesis conflict 0 · manage 틱 시간 · kill 상태 · 데스크 15m L 빗각 렌더.
- U9-b2: 패치는 14:26 도착, 보고 미수신(상태 문의 발송). 회귀 #2 종료 후 적용(scan.py 1파일 충돌) → 대상 테스트 → 다음 재기동 주기.

### 4.23 U9-b2 보고 수신 (15:2x KST) — 회귀 #2 후 적용 예정
- `C:/pt/U9b2.patch`(189,801 B, 15:15 재생성, 36파일 +1,555/−274, base 27eb52f3). 워커 검증: 비-replay `6119 passed in 1439.08s` · replay `3 failed, 506 passed`(남은 3건 = base 의 6건 부분집합 = U0-b/U0-c 가 메인에서 해결한 시계 원인; S06 3건은 green 전환) · 오라클 재생성 0 · 뮤테이션 2건(리터럴 되돌리기 → 게이트 FAIL, 지평 조용히 단축 → 2 FAIL).
- 이관 요지: `build_trend_facts` → `regression.trend_angle_readings` S/M/L(실 timestamp 축·HAC t), `TrendFacts.slope_atr_per_bar` = **M 지평**(부족 시 None), `formula_version=trend_policy_horizon_v3`, `BAR_FLOW_LOOKBACK 14 → CVD_DIVERGENCE M(50)`, evidence digest = 쓴 창(L)만, LevelBook 구조 창 전 TF 100(`STRUCTURE` M)·피벗 k `PIVOT_K`(H1/H4 4), `_derive_fetch_limits` = `horizons.required_window_bars` 단일 fold(REST 상한 500) + `_derive_policy_window_bars`(무상한, 저장소 계약), replay `KLINE_REQUIREMENT_SET_VERSION`(가산 optional — 기존 번들 무효화 없음), 데스크 엔진 표 S/M/L, census 처분표 64행 전부 기재. 1m 14봉 대조: 구 값 +0.0796 ATR/봉(표본 미달인데 값 생성) vs 정책 S −0.0030(t −1.07) / M +0.0048(t +14.69) — 구 14봉은 M 의 16.7배 크고 S 와 부호 반대.
- 미이관(사유 있음): `_HURST_RETURN_WINDOW=480`(null sigma 가 n=480 측정 결박 → U9-c 재측정) · RV 백분위 기준선은 S 계급 유지(H1/H4 시간 역할 거부표 근거) · 무기 lookback 19종·blueprint retest/holding·detector TTL → U9-c · markout → U2.
- **병합 판정(lead)**: U9-b1 착륙 후이므로 `app/scan.py` 에서 저장소 경로에는 `_derive_policy_window_bars`(무상한)를 먹이고 500 상한은 REST 폴백에만 남긴다. 라이브 정체성 변경 예상: frame_id 전 프레임 · evidence ref/digest · 시나리오 episode key · LevelBook level id(1m 신규 진입 — 창 8→100 으로 `minimum_candles` 통과; 열린 BTCUSDT short 의 앵커 후보 증가) · O5 revision 불변.
- 순서: 회귀 #2 green → 봇·데스크 재기동(b1 백필 시작) → U9-b2 적용·병합 → 대상 테스트 + replay 3건 → 회귀 #3 → 재기동 #2.

### 4.24 회귀 #2 green · 봇·데스크 재기동(15:31 KST) · 사후 검증 · U9-b2 병합 (15:3x~15:4x KST)
- 회귀 #2(base 7a55af47): A `4804 passed` · B `1881 passed, 1 skipped` · C `2910 passed` · D `506 passed in 1829.45s` · E `2 failed, 1076 passed`(실패 2건은 **진짜 red** — 라우트 계약 stub 에 U5 키 부재 + `chart_cutoff` 키 집합 고정 → `4b63cca7` 로 교정, 두 파일 `81 passed`).
- **재기동 15:31:07**(런처 PID 32520 / 봇 PID 54736), 데스크 동시 재기동(200). 150초 사후 검증: `scans=5 errors=0 tracebacks=0 conflicts=0 manage_timeouts=0` · 경고 = 부팅 MarkUnavailable 2, 첫 동기화 중 `slow candle history` 3~4(0.7s, 백필 쓰기 경합·이후 0) · legacy 부모 skip 1. cash 관측 5,626행·최신 06:35Z(경로 정상). `liquidation_prints_v1` 테이블 생성(0행 — forceOrder 이벤트 대기) · `liquidation_estimates_v1` 25행(5심볼×5스캔, 평가 0 — 지평 미도래) · `candle_history.sqlite3` 8.5MB→백필 진행.
- **백필 실측(BTCUSDT, 6분 만에 전 TF 완료)**: 1m 3,032(목표 3,030) · 3m 2,551 · 5m 3,030 · 15m 3,030 · 1h 2,310 · 4h 2,340, gap 0, `backfill_complete=1` 전 TF. 백필 lane 15s/틱 3요청, 총 요청 수십 회.
- **U9-b2 병합**: `app/scan.py` 충돌(import) 양측 보존 + 이음새 구현 — 저장소가 있으면 `self._fetch_limits = _derive_policy_window_bars + margin`(무상한; 콜드 sync 는 `SYNC_MAX_LIMIT=1500` 자체 상한, 부족은 소비자가 기록), 저장소 없으면 REST 상한 `_derive_fetch_limits`. 메인 대상 묶음(observe·levels·manage·strategy·scan·bootstrap·replay dataset·candle store·desk) `4638 passed in 163.17s`. replay 궤적 3건 + S06 실행 중.

### 4.25 U9-b2 착륙 · 전체 회귀 #3 가동 (15:5x KST)
- U9-b2 메인 replay 확인: 궤적 3건 + S06 2건 `5 passed, 88 deselected in 633.30s` → **커밋 `0bea3831`**(36파일 +1,555/−274 + lead 이음새). 이로써 대표님 09:3x 지시(14봉 빗각 퇴출·TF 별 지평·전수 교정·수백~수천 봉)의 엔진 측이 코드에 들어갔다 — 라이브 반영은 재기동 #2 후.
- 회귀 #3 가동 15:53:11 KST(base 0bea3831, 5 샤드 BelowNormal). green → `./ctl bot restart` + 데스크 재기동 → 사후 검증(정책 창 서빙: `insufficient_history` 사유가 L 까지 0 인지, frame_id/evidence 재키잉 후 시나리오 재생성, LevelBook 1m 진입, 열린 BTCUSDT short 의 구조 앵커 변화, manage 틱 시간).
- 데스크 실화면(재기동 #1 후): 관찰 15m 차트 헤더 "2022봉(기본 시야 150봉)", 회귀 도면 S/M/L 3개 렌더(API: 15m L 3주/2016봉, 1m L 2일/2880봉, 4h L 60일/360봉, `drawings_reason=None`, `chart_cutoff.source=candle_history`).

### 4.26 회귀 #3 green · 재기동 #2 (16:27 KST, U9-b2 라이브)
- 회귀 #3(base 0bea3831): A `4804 passed in 150.88s` · B `1881 passed, 1 skipped in 473.34s` · C `2943 passed in 1356.59s` · D `509 passed in 2018.36s` · E `1078 passed, 1 skipped in 258.38s` — **실패 0**.
- 재기동 #2 16:27:18 KST(런처 PID 36852), 데스크 동시 재기동(200). 160초 사후 검증 결과는 §4.27.
- 재기동 #1 구간(15:31~16:27) 관측: `scans=30+ manage_timeouts=0 errors=0`; `database is locked` 3건(회귀 #3 기동 순간 16초 창, 스냅샷 저장소 busy timeout 1s, fail-soft 재시도) · `slow candle history` 23건(0.5~0.7s, 회귀 디스크 경합 중) — 회귀 종료 후 재발 여부 §4.27 에서 확인.

### 4.27 재기동 #2 사후 검증 — U9 지시 라이브 (16:3x KST)
- 160초 검증(봇 PID 59348): `scans=4 errors=0 tracebacks=0 locked=0 conflicts=0 manage_timeouts=0 history_short=0`. 스캔 cadence 45s 정상(07:28:11 → 07:30:55Z 5회).
- **정책 창 라이브 서빙 실측**(`/api/observe` 엔진 스냅샷 `trend[].angles`): 1m S 120/M 720/**L 2880** · 3m 80/480/**2400** · 5m 96/576/**2016** · 15m 64/288/**2016** · 1h 72/240/**1440** · 4h 36/126/**360** — 전 TF S/M/L `status=ok`, `slope_lookback` = 정책 M(720/480/576/288/240/126). 예: 1m S 2h 기울기 −0.29 ATR/봉(t −7.8), M 12h +0.017. **"1분봉 14개 빗각" 은 라이브에서 소멸.**
- 부팅 첫 틱에만 `slow candle history` 6건(최대 XRPUSDT 4h 8.1s, BTC 15m 2.3s — 콜드 캐시/첫 연결; 첫 스캔은 44s 내 완료) — 이후 틱 재발 0. **관찰 항목**: 정상 상태에서 재발하면 저장소 읽기 색인/쿼리 점검(잔여 위험). 백필 lane 은 이미 완료 상태라 부팅 후 요청 0.
- 다음 슬라이스 디스패치: **U9-c**(무기 19종·blueprint·TTL·organ 창 시간 선언, 등록 다이얼 2종 초 단위, Hurst 512 재측정, replay VirtualClock lane 전진) · **U8**(impeccable 5페이지: P0 라벨 겹침·TV iframe, KILL 위계, 캔버스 fallback 라벨, 신규 표면 5종 통합, 모션·a11y). U3 브리프 작성 중.

### 4.28 라이브 부하 사고 — 데스크 관찰 라우트가 디스크 독점, manage 4연속 타임아웃 (17:5x~18:4x KST)
- **증상**: 재기동 #2 이후 `manage_timeouts` 31(1연속 23·2연속 6·3연속 1·**4연속 1** — 5 에서 kill 래치)·`database is locked` 34(스냅샷 저장소 `record_market_evidence` BEGIN IMMEDIATE, busy 1s)·`slow candle history` 400(최대 8s)·scan 틱 TimeoutError 1·watch 실패 2. 디스크 큐 길이 14~20.
- **원인 실측(5초 I/O 샘플·인프로세스 타이밍)**: ①데스크 프로세스가 **877 MB/5s** 읽기 — `/api/observe` 한 번에 `observe_extras` 2.1~8.2s, 그중 `source_evidence_read_model` 3.0s(심볼당 series ~255개 × history 361행; `source_availability.sqlite3` 가 **1.40 GB**(11:0x 368 MB → 하루 ~1 GB 성장: `rest_response` raw 65 MB/h(DX01 receipt raw 영구 보관) + U5 추정 격자 raw 26~30 MB/h)). 12초 폴링(내 Browser 탭 포함)이 매번 재계산 → 디스크 포화. ②워커 pytest 동시 4묶음(U3 2·U9-c 2) + 타 프로젝트 프로세스(stockbot 461 MB/5s — 손대지 않음). ③봇 자체는 정상(데스크 정지 시 manage 타임아웃 0, 저장소 외부 읽기 12~28ms).
- **조치**: 워커에 "묶음 1개씩" 지시 + pytest 우선순위 Idle + U3 묶음 2개 일시 중단(재개) · 데스크 정지로 원인 확정 · **데스크 수정 `6910f12a`**(`source_evidence_read_model` 심볼별 60s 서버 캐시 + 격자 series 는 현재 행만 투영, 데스크 suites 288 passed) · 내 Browser 탭 종료(폴링 클라이언트 제거) · 데스크 재기동(수정 반영 후 I/O 재측정 §4.29).
- **미해결(후속 슬라이스 U10 = 관측 저장소 보존 정책)**: `source_availability.sqlite3` 의 raw 응답 영구 보관(하루 ~1 GB) — raw payload 보존기간(예: 7일) + revision/receipt 는 유지, U5 격자 raw 는 `liquidation_estimates.sqlite3` 만 보관하고 series 에는 요약만; 데스크 read model 의 series 상한·history 축약; 스냅샷 저장소 busy timeout(1s) 하의 lock 처리(재시도 한 번); 봇 프로세스가 아닌 다른 프로젝트의 디스크 사용은 대표님 판단 영역.
- **교훈(메모리 반영)**: 데스크 폴링 비용은 봇 안전과 직결 — 무거운 read model 은 서버 TTL 필수, 검증용 브라우저 탭은 확인 후 닫기, 워커 회귀는 직렬, 타 프로젝트 프로세스는 관측만.

### 4.29 사고 후속 실측 (18:4x KST)
- 데스크 정지 상태에서도 manage 타임아웃 지속(18:36~18:43 5건, `flow_reads` 1.3~1.6s·`position_marks` ~1s·`campaign_increases` <1s = I/O 대기) → 데스크가 유일 원인은 아님. 5초 I/O 샘플: **타 프로젝트 `coupangwings-ai` Next.js server.js 2.6 GB/5s(≈520 MB/s)** — scope red line(관측만, 대표님 보고) · 봇 자체 346 MB/5s(스캔 틱 저장소 읽기 — 별도 점검 대상) · 워커 replay pytest 201 MB/5s · stockbot 22 MB/5s. 디스크 큐는 1~0 으로 완화 국면.
- 18:25 의 데스크 재출현(PID 23628 → 소멸)은 원인 미상(내 조작 아님) — 이후 데스크 프로세스 0·API down 확인 → 캐시 수정판으로 수동 재기동(§4.29 측정 아래).
- 후속 슬라이스 **U10**(관측 저장소 보존·데스크 read model 상한·봇 읽기량 감사) 브리프 예정.

### 4.30 manage 레인 사망 사고 — 공분산 패널 읽기(`marks_by_tick`)가 틱당 3~4s CPU · 핫픽스 5 (18:5x~19:2x KST)
- **증상**: 18:48 `worker_critical:watch` 킬 → kill-clear + 재기동(18:50:50, PID 43448, epoch 73) 후 **1분 안에 watch/manage 레인 재사망**(09:51:59Z/09:52:14Z), 18:55:25 **`worker_critical:manage` 재래치**(epoch 74). 09:51:51Z 에 ETHUSDT short 신규 체결(`scenario-f031faeafd9d3ce5d09b:leg1`, qty 2.407) → `units=2`. 재기동 #3(19:05:03, PID 58528)에서도 동일: manage 틱 `campaign_increases=2.75~4.2s / cpu 2.6~3.4s`(벽시계≈CPU = 계산·in-process sqlite), 4s 예산 초과 반복 → 5연속 → 워커 사망 → 재기동 예산 소진 → 킬. **exit 레인은 생존**(`protective_eval_watermarks` 두 포지션 모두 3m 최신까지 평가) → 하드 스톱 보호는 유지된 채 관리(트레일·ADD)만 정지.
- **원인 실측(py-spy 0.4.2 `record --nonblocking -r 50 -d 75`, PID 58528, 19:06 KST)**: reducer 스레드 2,509 표본 중 manage 공동 캠페인 경로 2,223, 그중 **`observation_snapshots.marks_by_tick` 2,037(92%)**. 경로 = `_execute_joint_campaign_plans → allocate_management_intents → _resolve_covariance → _ObservationCovarianceSource.__call__ → marks_by_tick`. `__call__` 은 캐시 키(`tuple(rows)`)를 만들기 위해 **매 호출 3일치 패널을 읽고**, 그 SQL 은 `SELECT *, ROW_NUMBER() OVER (...)` 로 행 전체(레벨·플로·기네틱스·시장관 JSON ≈8 KB/행, 오버플로 페이지)를 창 함수 코루틴에 실었다(라이브 27,386행 → 27,361행 반환). 읽기 전용 실측: 라이브 형태 0.98s/4,023행(visible 만) · 좁은 컬럼 0.35s · **좁은 컬럼 + covering index 54 ms/27,361행**(sqlite 3.49.1). 어제(09-12)까지 `units=2` 느린 틱 n=수백 건에 `campaign_increases` 국면이 0건 = 이 경로는 **원장-출생 부모가 있을 때만** 돈다 — 오늘 핫픽스 3 이 레거시 BTC 부모를 건너뛰고, 09:51 ETH 가 첫 원장-출생 부모가 되어 잠복 비용이 처음 라이브에 노출됐다(U4 `kinetics_json`·시장관 JSON 으로 행이 더 두꺼워진 것도 가중).
- **핫픽스 5(코드)**: `infra/observation_snapshots.py` ① `_migrate` 에 covering index `idx_observation_snapshots_symbol_tick_marks(symbol, tick_as_of, observed_at, captured_at, seq, written_at, visible_at, mark_price)` 추가(additive·idempotent, 부팅 시 기존 DB 에 생성 — 라이브 27k 행 즉시) ② `marks_by_tick`·`marks_after`·`kinetics_samples` 의 내부 창 코루틴을 `SELECT *` → 필요한 컬럼만(의미 불변). 테스트: `test_marks_by_tick_reads_the_panel_from_a_covering_index`(풀 핸들에 trace callback 을 걸어 **저장소가 실제 발행한 문장**을 `EXPLAIN QUERY PLAN` → `COVERING INDEX idx_…_symbol_tick_marks` 필수 — `SELECT *` 회귀·인덱스 삭제 = red) · `test_an_existing_database_gains_the_tick_panel_covering_index_on_open`. 기존 레거시 보존 테스트의 자체 인덱스 제외 목록에 새 이름 추가. `pytest tests/auto_trade/infra/test_observation_snapshots.py` `48 passed` · bootstrap/exit_review/cash-path 묶음 `228 passed`(수정 전 2 red 는 위 두 테스트 자체 결함) · scan 묶음 `62 passed`.
- **재기동 #4(19:16:20, PID 48432) 사후 실측**: 2분 내 manage decision 45건 · **틱 실패 0(전 레인)** · 느린 틱 1건(2.14s, `campaign_increases=1.36s/cpu0.55` — 패널 갱신 시 `_estimate` 재계산 포함). py-spy 45s(19:19): reducer 525 표본(직전 75s 2,509), `marks_by_tick` **76**(직전 2,037), 공동 캠페인 경로 231 ≈ 틱당 0.5s. 19:19:22 `kill-clear --metric worker_critical` → kill tick `kill_entries=False epoch=74`, 열린 포지션 2 유지.
- **남은 위험**: ① manage 4s 예산 대비 공동 경로 ~0.5s + 패널 갱신 ~1s — 포지션 3~4개에서의 비용은 미실측(관찰 항목). ② `_ObservationCovarianceSource` 는 여전히 매 틱 패널을 읽어 캐시 키를 만든다(이제 ~50 ms) — 워터마크 기반 조기 반환은 U10 에 이관. ③ reducer 단일 스레드에서 2s+ 작업이 kill/exit 틱을 줄 세우는 구조(`slow blocking operation kill … queue-wait 5.66s`)는 그대로 — 예산 초과 작업의 분리는 별도 판단. ④ 이번 사고의 "부하 = 타 프로젝트 디스크" 가설(§4.28~4.29)은 **부분 원인**이었고 주원인은 봇 자체 CPU 였다 — §4.29 의 인과 표기를 이 절로 정정.

### 4.31 핫픽스 5 이후 — 부하 감수성 재확인 · U3 검증 · U8 스크린샷 · 검수 채널 가동 (19:2x~19:4x KST)
- **부하 재발(19:25~19:39)**: 내가 띄운 replay 부분집합(메인, BelowNormal)+U3 대상 테스트(wt_head)+codex A6 와 **데스크 LLM 브리프 잡**(`crypto_desk.py` 30분 주기 `_LLM_REFRESH_SECONDS=1800` → `scripts/llm/ollama_desk_brief.py --content-only`, 4초 샘플 **~1.06 GB 읽기** + Ollama llama-server 0.94 GB; `ollama_desk_brief.sqlite3` **5.3 GB**)이 겹치자 manage 틱 8.2s(`flow_reads` 4.18s/cpu0.16 = 대기)·**3연속 타임아웃**(10:26:36~46Z) 재발, 10:31 2연속·10:38 1회. 스냅샷 저장소 `database is locked` **6건**(`record`/`record_market_evidence`, busy 1s) = 그 틱의 심볼 스냅샷 **유실 6건**(무결 수집 위반 — 잠금 시 1회 재시도/busy 상향은 U10 ⑤에서 근거 있는 변경으로 처리). 조치: 실행 중 프로세스(브리프 잡 2 PID·pytest 2트리)에 psutil `ionice(IOPRIO_LOW)`+BELOW_NORMAL 수동 적용(재기동 시 원복) · U10 브리프에 6-b(브리프 잡 읽기량·store 보존·`_detached_popen` 우선순위) 추가 · 레인 에스컬레이션 Monitor 가동.
- **U3 검증(적용 전)**: 워커 최종 보고 회수(`subagents/agent-a4bec949e35c9ab0c.jsonl`): READY 청구 통일(`_ready_claim`, 관리 레인이 READY 열을 heat 에 안 물리던 결함 — 라이브 재계산 1e9 vs 999,999,900), `PremiseSet` 3축(birth/persistent/trigger)+`validated_through`+`semantic_revision` 을 `payload_digest` 밖에 실어 주문 정체성 불변, `disposition_reason` 컬럼(additive), 레거시 부모 일반 축소는 pre-campaign `_execute_plan` 로 **실행**, deadband 순서 교정(라이브 dormant). 2렌즈 REFUTE: accepted-fixed 8 · 문서화 4 · rejected 7 · uncertain 2 · **S0 0**. 워커 요약행 768/351/208/115/71/26/188 passed + replay s06 2 passed + 궤적 3 passed. lead 재실행(`C:/pt/wt_head` = 0bea3831 + U3): `1277 passed in 492.40s`(entry·risk·entry_execution·opportunity_gate·manage_campaign_execution·scenario_store·dashboard). 메인 적용은 replay 부분집합(소스 해시) 종료 후.
- **검수 채널**: astra A6(핫픽스 5·U9-c·U9-b2 이음새·U5·U8 — `research/A6_brief.md`, 19:28 가동) · A7(U3, wt_head 대상 — `research/A7_brief.md`, 19:37 가동).
- **U8 실브라우저(1440×900)**: 브리핑·관찰·자동매매·백테스트·자가발전 5페이지 모두 오버플로 0, 관찰 차트 S/M/L 빗각 라벨(15m L 1주·2016봉 −0.44 ATR/봉·t −2.5) 렌더, 자동매매 KILL 위계 분리, 자가발전 이상 후보/다음 할 일 보드 렌더. **375 모바일**: 홈 상단 상태 문자열("PUBLIC READ · ORDER CAPABILITY 0")이 시계와 **겹침**(P2, 축약/줄바꿈 필요) · 관찰 페이지 첫 로드에서 "자료를 읽는 중 처리되지 않은 오류" 카드가 떴다가 재시도 후 복구(서버 `/api/observe` 는 200·1.03s·**4.3 MB**/응답 — 12초 폴링 × 4.3 MB 가 데스크 읽기 432 MB/4s 의 주원인, U10 ③ payload 상한 근거). 브라우저 탭은 확인 후 닫음.

### 4.32 A7(astra xhigh, U3 슬라이스) — S0 1 · S1 2 · S2 2 → 착륙 보류, 워커 재작업 (19:5x KST)
- 산출 `research/A7_code_review_astra_xhigh.md`(wt_head = 0bea3831 + U3 대상). **S0 accepted(재현)**: `entry_execution._premise_refusal` 이 `CoherentSnapshotRegistry.current(t)` 로 받은 스냅샷의 **지식시각(captured_at=t+10s)을 검사하지 않고** 전제(persistent: trend→range)를 취소 — 결정시각 t 에 알 수 없던 시장 상태로 취소(룩어헤드) + maker 취소를 t 로 기록(`entry_execution.py:2397/2485`, `snapshot_registry.py:109`). **S1-2**: pending 전제 취소가 `"invalidat" in reason` 부분문자열 매칭으로 구조적 INVALIDATED 로 오분류, `disposition_reason` 미전달(`:2547/2554`), taker fallback 도 사유 유실(`:2865`). **S1-3**: 관리 레인 READY 청구가 이미 `PARTIALLY_CONSUMED` 예약을 가진 READY 를 다시 청구(모집단 중복: `opportunity_gate.py:903/1730`, reader `scenario_store.py:2763` 는 state=READY 만) → 재현: portfolio 잔여 400/200 → 200/0, `select_one` → `portfolio_or_capacity_conflict`(정상 ADD 차단). **S2-4**: validation JSON 판독 불가(digest=None)를 trigger 변경으로 취소. **S2-5**: 최초 봉인 UPDATE 와 함께 `disposition_reason` 변경 가능(불변식 열 누락, 현 writer 경로엔 없음). 기각: byte-compat(1,802B 왕복 동일·digest 동일), 레거시 reduction 이중 실행, min-combine 반복 scaling, deadband zero shielding. 추가: `validated_through` 가 **비교되지 않음**(메타데이터일 뿐), dashboard `except sqlite3.Error: pass`, premise read 의 debug-only fallback. astra 자체 pytest `178 passed, 2 deselected`.
- 처분: U3 는 S0 해소 전 착륙 금지(review_stack §3). U3 워커(컨텍스트 유지)에 A7 전량을 전달해 `C:/pt/U3b.patch` 재작업 지시 — S0(스냅샷 `captured_at/visible_at ≤ 결정시각` 검증 + 취소 스탬프 = 지식시각) · S1-2(명시 이벤트 매핑 + pending/fallback/복구 사유 전달) · S1-3(READY 청구 = 미예약 잔량만, intent/reservation 식별자 dedupe) · S2-4/5 · `validated_through` 를 계약답게(미래값 거부 + 재검증 시 갱신, 정체 미게이트 명시) · `except: pass` 제거. 각 반례 = 회귀 테스트.

### 4.33 U10 워커의 라이브 저장소 복제 프로브가 레인을 굶김 — 즉시 차단 (19:59~20:02 KST)
- 19:59:46 4초 I/O 샘플: `C:/pt/copy_src.py`(U10 워커가 `source_availability.sqlite3` 1.5 GB 를 `C:/pt/U10_source_copy.sqlite3` 로 복제, 일반 우선순위) **1.30 GB/4s 읽기** → 봇 scan 레인 3연속 타임아웃(10:59:52Z, 스캔이 1~3 심볼로 축소)·watch 3연속(11:00:16Z). 조치: 해당 PID 를 IDLE/VERYLOW 로 강등 → 누적 읽기 12.9 GB·쓰기 6.6 GB(복제본 360 MB — 행 단위 복제 + 저널)로 판단해 **PID 지정 kill**(62108/56788, cmdline 에 `copy_src.py` 확인 후). 11:01:22Z 부터 카운터 리셋(scan 1→2 연속·manage 1 연속 잔존 — 봇 자체 511 MB/4s + 데스크 469 MB/4s 배경 부하). 킬 래치 미발동(`kill_entries=0`).
- 워커 지시 갱신: 프로브·복제·스크립트도 `C:/pt/lowprio.py` 경유 의무, 라이브 store 전체 복제 금지(표본 `LIMIT`/`backup(pages,sleep)` 만), 무거운 단계 전후 `tick failed (N consecutive)` 확인·N≥3 이면 중단. 공통 규율(`brief_F_common.md`)에 부하 절을 추가.

### 4.34 A6(astra xhigh: 핫픽스 5·U9-c·U9-b2 이음새·U5·U8) — S0 0 · S1 6 · S2 7 → U5b 워커·U10 확장·lead 소수정 (20:0x KST)
- 산출 `research/A6_code_review_astra_xhigh.md`(기준 `d575f4ba`). **확정**: 핫픽스 5 = 실제 covering index(발행 SQL 계획 `USING COVERING INDEX idx_observation_snapshots_symbol_tick_marks`, 테이블 OpenRead 없음; `_migrate_identity` 후 생성·legacy fixture 보존·seq 101) · U9-c 무기 5종 표본(+L4 M3 26봉·BM3 M5 40/4/12봉) 값 불변 102 파라미터 0 변경 · 다이얼 2종 등가(540s=3봉, 179.9s 거절·180/540 허용, 구 키는 새 키·`N*180` 안내 ValueError) · Hurst 512 는 `condition_revision`/frame_id 불변(정수 revision) · VirtualClock lane 전진으로 정상 replay 에서 +1µs 합성 조건 제거(`ticks.py:1524` fallback 은 frozen/역행 시계에서만) · estimate 결정 차단 유지(`observe/models.py:197`, `source_availability.py:382`, 소비자 우회 없음).
- **U5 S1 5건(accepted, 재현)**: ① `liquidation_estimate.py:977` 신규 유입 = Δ(OI×mark) → 가격 재평가가 유입으로 둔갑(OI 1000→1000·가격 100→110 → 10,000; OI 감소에도 8,900) ② `:984`+`scan.py:2462` 소진/감쇠 `apply_decay_and_consumption()` 미배선(OI 1000→1100→1000 과 →1100→1100 잔존 동일 9985.57) ③ `scan.py:2520` vs `flow_observations.py:714` µs/ms 경계(`decision_at+1µs` 를 ms 내림 + `>=`) → 결정시각 print 재포함 → 평가기 거절 → 실패 항목이 LIMIT 2 를 영구 점유(저장 0·대기 3) ④ 추정치당 평가 3(1h/4h/24h) vs 호출당 예산 2 → 부채 누적(40회 합성 스캔 1→7→16) ⑤ `liquidation_estimates.py:289/297/454` 평가 저장 API 가 봉인 시각 미검사(12시 추정·14시 봉인·13시 평가 → `evaluations(as_of=13시)` 점수 노출; 정상 `due_evaluations()` 경로는 안전, 소비자 미발견). S2: ⑦ assumptions 전체(표본 수·ATR·bracket as_of 포함)를 정의 digest 에 해시 → 매 틱 새 series identity(데스크 `desk_data.py:740` 전 identity 열거 → 작업량 증가) ⑧ 배선 평가에서 ATR 미전달 → `price_err_atr_median` 항상 None ⑫ S06 cache-hit assertion 이 513봉 Hurst 분기 도달을 증명 못 함(fixture H1 240봉).
- **데스크 S1 ⑥(bot 안전)**: `desk_data.py:839` `liquidation_estimate_read_model()` TTL 없음 + **쓰기 생성자 호출**(`_initialize`+`_seal_visibility` = BEGIN IMMEDIATE + 미봉인 행 UPDATE 를 데스크 프로세스가 수행). S2 ⑨ `shell.html:3475` 마지막 포지션 닫힘 후 우측 상세·journal 요청 세대 잔존 ⑩ `desk_data.py:757` 최신값 None 이면 grid history(361) 재읽기 ⑪ 부분 series 실패가 정상 표로 렌더(U8 이전부터). 테스트 안티패턴 ⑬ `test_manage_config_tuning.py:465` 은퇴 키 테스트가 생산 목록을 순회.
- **U9-b2 이음새 정정(rejected 주장)**: store `sync()` 는 500 분할이 아니라 최대 1500 요청(`candle_history.py:795`) — Binance `/fapi/v1/klines` 공식 max limit 1500 이라 위반은 아니나 "REST 500 상한" 서술·weight 주석(500 → weight 5)은 틀림 → 주석 정정. cold store 에선 `insufficient_history`+None 으로 정직(짧은 창 위장 없음).
- 처분: U5 ①~⑤·⑦·⑧·⑫ → **U5b 워커**(opus, worktree `agent-a51595c026bcdf149` @ 09a03bb4) · 데스크 ⑥⑩⑪ + covariance 캐시 설계(PRAGMA data_version + 시간 경계) → **U10 워커 확장** · ⑨ + ⑬ + U9-b2 주석 → lead. tolerance 17곳 표는 U0-d 후보로 기록.

### 4.35 reducer 레인 연쇄 타임아웃 재발 → 데스크 정지 + 핫픽스 6(레인 상한 4s→10s) + 재기동 #5 (20:0x~20:2x KST)
- **경과**: 11:07:11Z manage 3연속 → 11:07:16Z 4연속 → 11:08:41Z **manage·exit·entry 동시 3연속**(단일 reducer 스레드 줄서기) → 11:09:56Z manage 5연속 → 워커 사망·supervisor 재기동 → 11:10:21Z/11:11:46Z/11:12:26Z 다시 3~4연속(재기동 예산 5/900s 소진 임박). 4초 I/O 샘플(11:08Z): 봇 자체 540 MB/3s(스캔 레인 `_refresh_macro_relations→macro_observations.history_all` 133표본·`_kinetics_history` 106·`source_availability.append` 55 — py-spy 30s 1,075표본) · **stockbot `stock_analysis_worker.py` 392 MB/3s(타 프로젝트, 불가침)** · 데스크 164 MB/3s · **kwater 프로젝트 세션의 `capture.js --fps=30`+ffmpeg libx264(CPU ~50%, 불가침)**. 느린 manage 틱 = 4.21s(`campaign_increases` 1.97/cpu0.89 + record_decision 0.65 + position_marks 0.49 …) — 전부 대기(I/O). 즉 봇의 4s 상한이 호스트 과점유 아래서 레인을 죽이는 구조.
- **조치 1 — 데스크 정지(20:10:35)**: 데스크 프로세스 트리(pythonw 59908→34844 + 브리프 자식) PID kill. 배경 잡(direction-recorder 5분·LLM 30분·notifier 10s)의 상시 읽기 제거. **데스크는 U10 착륙 후 재기동**(현재 :9103 DOWN).
- **조치 2 — 핫픽스 6**: `app/types.py` `DEFAULT_{WATCH,ENTRY,EXIT,MANAGE}_TIMEOUT_SECONDS` 4.0→**10.0**(근거 주석: 단일 reducer 줄서기·wall≫CPU 대기·`loops.CadencedLoop` 가 느린 틱을 coalesce(다음 deadline 이동, 겹침 없음)라 상한 > 간격이 안전·kill 레인 10s 주기 안). 다이얼 아님(scan 만 `APP_SCAN_TIMEOUT_KEY`); 다이얼 등록·레인 분리는 U11 후보. 테스트 묶음은 배경 실행 중(`btr1ub00r`).
- **재기동 #5 20:24:33 KST**(PID 25808, kill 정상, 포지션 2) — 사후 실측은 §4.36.
- U5b 워커 디스패치(20:2x, worktree `agent-a51595c026bcdf149` @ 09a03bb4, 브리프 `brief_U5b_liquidation_estimate_fixes.md`).

### 4.36 재기동 #5 사후 실측 — 10s 상한에서 레인 생존 (20:24~20:38 KST)
- 14분 창(11:24:33Z~11:38:25Z): manage decision **313건** · 틱 실패 **1**(직전 30분엔 20+, 워커 사망 1회) · 느린 틱 48건(최대 **9.40s** — 구 4s 상한이면 실패였을 틱) · 스캔 18회 · 킬 래치 정상 · 포지션 2 유지. 배경 부하 불변(stockbot 워커·kwater ffmpeg·봇 자체 읽기) — 즉 상한이 아니라 baseline 이 문제라는 §4.30 남은 위험 ①③ 그대로: U10(읽기량)·U11(레인 분리/다이얼) 이 baseline 을 내려야 한다.
- 진행 중 검증: 핫픽스 6 대상 테스트(`btr1ub00r`, app 묶음 광범위 선택 — 저우선순위라 느림) · A6 소수정 3건(⑬ 은퇴 키 테스트 고정 기대값 · U9-b2 kline weight/상한 주석 정정(500=weight 5 구간 바닥, 거래소 상한 1500) · ⑨ shell.html 빈 포지션 분기의 우측 상세·journal 세대 정리) 테스트(`bhaac8jbc`).

### 4.37 ETHUSDT short 보호 청산 · recovery 킬 축 일시 발동 · 핫픽스 6 대상 테스트 (20:4x KST)
- **ETHUSDT short 종결**: 11:02:11Z `manage:profit_barrier_rejection` 로 1.095 축소(시장가) → 잔여 1.312 가 11:42:00Z 봉 마감 보호 평가에서 **`protective_stop` 체결 2478.70**(스톱 2478.46, `available_at` 11:42:37.9Z, 실현 +3.58 / 순 +0.33 USDT). 열린 포지션 1(BTC 레거시 short). 
- **`recovery:protective_only` 킬(epoch 75, 11:41:34Z → 11:42:14Z 해제)**: 스톱을 지난 마크가 봉 마감 전까지 3 kill 틱 이상 지속 = 설계된 protection-debt 디바운스 트립(2026-07-21 근본 수정의 의도 거동); 봉 마감 체결 후 health 복귀로 자동 해제. 구조적 관찰 항목: 봉 마감 평가 모델에서 스톱 통과 → 체결까지 최대 1봉(3m) 지연은 설계값이며, 10s 상한과 무관.
- **핫픽스 6 대상 테스트**(loop/supervisor/worker_group/quiescence/sqlite_conn/telegram_desk, replay 제외): `2 failed, 73 passed in 262.72s` — 실패 2건은 상한 값과 무관한 부하성 후보(`test_executor_quiescence…late_root_exception` 로그 캡처 0건 · `test_sqlite_conn…four_threads_hammer` `database is locked`) → 격리 재실행으로 분류(§4.38). 광범위 선택(replay 포함) 1차 실행은 소스 해시·부하 때문에 PID kill.

### 4.38 데스크 재출현의 정체 · 핫픽스 7(데스크·브리프 잡 자기 강등) (21:1x~21:3x KST)
- **재출현 원인**: 데스크를 PID kill 해도 ~1분 내 재기동됨(21:12·21:17·21:19 — §4.29 의 18:25 "원인 미상" 과 같은 현상). 재기동 프로세스의 부모 없음(detached), 프로젝트 안에 워치독 없음(`crypto_ctl` 은 상태만, 데스크톱 앱 `desktop/windows/crypto_trader.py` 는 미실행) → **orca 루트의 제어면(`control.orchestrator.orchestrator` PID 29048, 2.5일 가동 · `control.web.server :4600`)이 프로젝트 서비스를 감시·재기동**하는 것으로 판정(타 프로젝트 프로세스 = 불가침, 조작 안 함). 재기동마다 부팅 3초 후 LLM 사이클 → `ollama_desk_brief.py --content-only` 가 **1.9~2.1 GB/3s** 읽기 → 봇 scan 3~4연속 타임아웃(12:12:59Z 3연속·12:13:44Z 4연속·12:22:44Z 3연속). "죽이면 다시 살아나며 그때마다 2 GB 버스트" = kill 은 해법이 아님.
- **핫픽스 7 `52c2afa6`**: 프로세스가 **스스로** 양보한다 — `scripts/ops/win_process.py::yield_to_foreground("desk")`(psutil: BELOW_NORMAL CPU + I/O LOW; 시스템 인터프리터면 BELOW_NORMAL CPU 만 + 사유 문자열) 를 `crypto_desk.serve()` 첫 줄에서 호출·부팅 로그 기록 · `yield_to_foreground("batch")`(Windows `PROCESS_MODE_BACKGROUND_BEGIN` = CPU/IO/메모리 저우선) 를 `ollama_desk_brief.main()` 첫 줄에서 · `detached_popen_kwargs()` 에 BELOW_NORMAL_PRIORITY_CLASS(호출자 = 데스크톱 앱→데스크, 데스크→잡; `crypto_ctl` 봇 기동은 미사용). 실측: venv `python.exe` 는 런처 스텁이라 **자식 인터프리터**가 강등된다(스텁 nice 32 유지) · batch 모드는 priority class 표시는 그대로이고 I/O 우선순위가 VERYLOW(0) 로 내려감 · desk 모드 nice 16384/io 1. 테스트 `tests/test_windows_desktop.py` 3건 추가(스텁 자식 측정, 기존 creationflags 상수 0x08004200 갱신) `53 passed, 1 skipped`.
- 21:31:40 데스크 사이클(구 인스턴스 kill → venv 런처로 기동): 새 데스크 실인터프리터 **nice=16384 / io=1** 확인. 부팅 직후 HTTP 응답은 저우선순위 + 포화 디스크에서 느림(15s+ 무응답 후 기동 완료). 재기동 #5 이후 누적 틱 실패 14(대부분 데스크 재출현 창), 킬 래치 정상, 포지션 1.
- **U10 워커에 통지**: 핫픽스 7 위에 6-b(브리프 잡 읽기 범위·store 보존)를 얹으라 지시; 21:31 kill 이 워커의 측정 실행 1건(pid 44636)을 맞췄을 수 있어 재실행 안내.

### 4.39 U5b 착륙 — 추정 청산 분포 결함 8건(A6) 수리 (22:0x KST)
- 워커 보고(`agent-a51595c026bcdf149`, base 09a03bb4): A6 ①~⑤·⑦·⑧·⑫ 전부 수정, 항목별 회귀 테스트 **뮤테이션 16/16 red**. 합성 수치: 가격만 변동 → 신규 0(재평가 10,000 별도 기록) · OI 감소 → 신규 0 · 두 궤적 잔존 9,025.5 vs 9,928.1(비율 1−100/1100) · 40회 스캔 대기 0(구 예산 2 로는 1→7→16 재현) · ATR 전달 후 `price_err_atr_median` 0.0234(직접 평가기와 동일). 상수는 `# unverified initial`(재시도 3·wall 200 ms·상한 64·페이지 8). 워커 요약행: `111 passed`·`60 passed`·`16 passed`·`197 passed(+1 자기 결함 테스트 수정)`·`163 passed`(데스크)·`31 passed`·`182 passed`. 워커 자체 REFUTE 에서 S2 1건 추가 수정(`until` 경계도 µs 스냅). 미해결 이관: 데스크 패널 `total_expected_notional`(gross) vs 그리드 remaining 표시 불일치(U10 · `total_remaining_notional` 존재) · 저장소 생성자의 write-on-read(A6 #6, U10) · replay `test_driver.py:3407` cache-hit assertion 의 false comfort(별도).
- lead: `git apply --3way` 메인 착륙(scan.py 주석 hunk 와 무충돌) → 대상 테스트 **`189 passed in 97.56s`**(below-normal CPU) → 커밋. astra A6b 재검(핫픽스 7 포함 메인 HEAD) 가동. PLAN.md:56 의 `evidence_kind="proxy"` 표기를 코드 실값 `"estimate"` 로 정정.
- 호스트 상태: 22:0x CPU 97%(사용자 게임 League of Legends 143%+렌더러 67% · claude 세션들 · stockbot 워커 2 · Orca.exe) → 봇 scan 틱이 40s 안에 BTCUSDT 1 심볼만 완료하고 4 심볼 `deadline_skipped`(13:00~13:02Z). 조치: 봇 프로세스 CPU 우선순위 NORMAL→**ABOVE_NORMAL**(psutil, 가역·재기동 시 원복 — 재기동 절차에 반영 필요). 디스크는 이제 주원인이 아님(데스크 io LOW 141 MB/3s·봇 91·stockbot 68).

### 4.40 scan 레인 4연속 → scan 상한 다이얼 120s + 재기동 #6(U5b 라이브) (22:0x KST)
- 13:06:14Z scan 3연속 → 13:06:59Z **4연속**(5 = 워커 사망). py-spy 30s(459 표본): scan 스레드의 지배 프레임 = `_refresh_macro_relations → macro_relation.read → macro_observations.history_all/_row` **106 표본** — 매 스캔 틱 macro 관측 이력 전량 재읽기·재구성(CPU). 호스트 CPU 97%(게임 등)에서 이것만으로 40s 초과. U10 에 top-3 항목으로 전달(워터마크+cutoff 키 캐시, byte-identical 테스트).
- 조치: `config/runtime_tuning.json` 에 `app.scan_timeout_seconds=120.0`(등록 다이얼, 범위 (0,600]; 간격 45s 유지 — 공분산 패널 cadence 의미 보존; 사유 `_` 주석 동봉·원복=키 삭제) → **재기동 #6 22:08:59**(graceful 20s 초과로 taskkill 자동 escalate — 스캔 그라인드; 새 PID 6956, kill 정상, 포지션 1) → 봇 자식 프로세스 ABOVE_NORMAL 재적용. 재기동으로 U5b 코드 라이브.
- 재기동 절차 메모: 재기동 후 (a) `ctl status` 의 lock PID 에 `psutil.nice(ABOVE_NORMAL)` 재적용(호스트 CPU 포화 시) (b) 데스크는 orca 제어면이 되살리며 핫픽스 7 로 스스로 양보하므로 별도 조치 불필요.

### 4.41 A6b(astra xhigh: U5b·핫픽스 7 재검) — S0 0 · S1 6 · S2 2 → U5c 이관 · U10 확장 · 핫픽스 7b (22:2x~22:3x KST)
- 산출 `research/A6b_code_review_astra_xhigh.md`(기준 180af2af). **U5b 확인**: A6 ①(수량 축: 가격만 변동 신규 0·감소 1,100·재평가 10,000) ③(µs 경계 1,000 위치 통과·3회 후 퇴역) ⑤(write-around 거절·SQL 우회도 숨김) ⑦(정의 payload = 정책 11개 수치+공식+버전, 관측 필드 없음, 충돌 없음) ⑧(ATR NULL 은 가격오차만 None — pre-U5b 도 ATR 저장, 구행 전부 NULL 전제는 astra 자기 정정) ⑫(Hurst 513 테스트는 실함수 위임 = 관측층 도달성 증거) 전부 accepted.
- **U5b 잔여 S1 3·S2 1(→ U5c, 같은 워커 재개, base 180af2af)**: ② 소진이 시간순이 아님(유입 합산 후 print 시각 무시 → 유입 전 print 가 이후 물량 소진: 10,000→9,333.3) ③ 사후 평가가 gross 분포 채점(히트맵은 remaining: [0,50] 인데 capture=1) ④ 실패 원장이 마지막 행 덮어쓰기·지식시각 없음(13시 조회에 15시 실패가 소급) + 평가 행의 물리 가용시각 부재(pre-existing) ⑧(S2) 200 ms 예산이 평가 1개 실행 후 검사 + flood 에서 지평 공정성 없음(정상 유입 굶김 주장은 rejected). 기각: 데스크 gross 합계 표시(UI 미표시), 40회 스캔 구조 테스트.
- **핫픽스 7 잔여**: ① S1 — 데스크(BELOW_NORMAL)에서 시작한 봇이 우선순위 클래스를 **상속**(`crypto_desk.py:1388/2456 → crypto_ctl.py:786`, flags 0x08000200 에 클래스 없음) ⑦ S2 — `yield_to_foreground` 의 psutil 실패가 `serve()` 를 bind 전에 중단("never raises" 위반) ⑤ S1 — LOW I/O 에서 `/api/status` 가 producer stripe 잠금을 기다림(mock: producer 보류 시 status 0회 응답; 3분 정체의 실원인은 uncertain) → U10 에 "status/keepalive 라우트는 producer 를 기다리지 않는다" 계약 추가 · ⑥ desk 쓰기 생성자(U10, U5b 가 DDL 1개 추가로 악화). 기각: "status 정체 → 오케스트레이터 중복 복제"(부모 health `/`·5분 `--ensure`, 중복 존속 uncertain).
- **핫픽스 7b(lead)**: `crypto_ctl._spawn` 봇 creationflags 에 `NORMAL_PRIORITY_CLASS` 명시(상속 차단; 상향은 ops 수동) · `win_process.yield_to_foreground` 는 kind 검증 후 어떤 예외도 반환 문자열로(`_yield_to_foreground_windows` 분리) · 테스트: ctl spawn flags == 0x08000200|0x20, psutil ionice 실패 → "priority not applied" 문자열.

### 4.42 U10 착륙 — 관측 저장소 보존·데스크 read model 상한·봇 읽기량·스냅샷 lock·FRED 달력 (23:0x KST)
- 워커 보고(`agent-a22ff3be19775aec6`, base 85e0d677, 19파일 +2,259/−85): ①raw REST 응답 보존 다이얼 `observe.source_raw_retention_days`(기본 7, (0,90], example 등재) — `prune_raw_payloads` 가 `source_raw.raw_payload` 만 비우고 같은 트랜잭션에 `source_raw_removals` 영수증, revision/receipt/visibility 행 불변(테스트), `SourceMetricRead.raw_retained`·`read_raw_payload()` 거부 사유, 스캔 틱당 예산 lane(배선 테스트); 합성 표본: raw 14.97 MB→0, VACUUM 후 −24.6%, revision/receipt 행수 불변. **주의: 라이브 store 는 이틀치라 7일 정책의 즉시 회수 0 B(무한 생산자 → ~2.6 GB 상한으로 전환)**. 재전달 payload 가 비운 행을 상속하는 잠재 결함(INSERT OR IGNORE) 자체 발견·수정. ②U5 격자 이중 보관 해소 — series 는 요약(estimate_id·셀 수·총 notional·top-5), 추정치당 120,631→1,865 B(−98.5%), 데스크는 `liquidation_estimates.sqlite3` 에서 estimate_id 로 격자. ③데스크 read model: `market_view_payload` 의 무색인 `ORDER BY COALESCE(tick_as_of,captured_at)` 전체 스캔(**콜드 110.8s** 1회 실측, `/api/observe` 당 6회) → covering index seek 0.02 ms; `source_evidence` 콜드 24.1s→1.05s·payload 3.99→0.34 MB(series 40·history 120·2 MB 상한·`partial_reason`); `observe_payload` 콜드 13.2s→5.0s; A6 #10/#11 반영. `/api/status` 는 producer 를 기다리지 않음(키별 락 + `wait=False` 최근값/warming 사유, 1s 내 응답 테스트). A6 #6 — 추정 store read-only 어댑터(생성자 DDL·봉인 미실행, 쓰기 경로 4종 거부, 테스트). ④봇 읽기: py-spy 60s(1,777 표본) top = `marks_by_tick` 139(7.8%, 핫픽스 5 후 잔여) · `macro_observations.history_all` 94 → `MacroRelationReader._macro_frame` (since,as_of) 프레임 캐시 + `idx_macro_observations_clock` → 틱당 166.6→22.7 ms(−86%, 동일성 테스트) · `flow_observations.read_window_snapshot`/`kinetics_samples` 61/41 은 소비자가 금지 파일(설계만: (symbol,cutoff) 증분 창 + 가시성 워터마크 필요). ⑤스냅샷 writer busy 1s→**5s scoped**(핸들 풀 원복) + 1회 재시도(50 ms) + `observation_writes(retried, rows_lost)` 카운터 → 스캔 요약행(뮤테이션: 구 설정에서 row 유실 1). ⑥FRED 주말/휴장 → SESSION_CLOSED(실제 피드 다운은 DEAD). 6-b: 우선순위는 핫픽스 7 에 위임(중복 제거); 브리프 잡 읽기 원인 = `desk_interpretation.drain_pending` 의 `json_extract` ×8 over 648 head × ~650 KB payload(설계: 생성 열/색인 테이블); **`ollama_desk_brief.sqlite3` 7,032 MB 보존 정책은 immutability 트리거(BEFORE UPDATE/DELETE ABORT) 계약과 충돌 → 대표님 결정 항목**(권고: source_raw 와 같은 payload 비우기+영수증, 행 보존). 요약행: `237 passed`·`163 passed`·`132 passed`·`390 passed`·**`212 passed`**(데스크 최종) 등. 자체 검수(`self-reviewed, no cross-model`; A6/A6b 교차).
- lead: `git apply --3way`(5 hunk fallback 성공) → 데스크 handoff **shell.html 자체 추정 히트맵을 `liquidation_estimate.heatmap` 로 재배선**(vendor 모델은 series 값 유지, 격자 없으면 사유 표시) → 엔진/데스크 테스트(§4.43 에 결과) → 커밋 → 재기동 #7(봇 코드 반영: lock 5s·macro 캐시·보존 lane; 데스크는 orca 재기동/수동 사이클).

### 4.43 U10 검증·커밋 · U5c 착륙 준비 · 대표님 SOL 추격숏 지시 → U12 디스패치 (23:1x~23:5x KST)
- U10 메인 검증: 엔진 묶음 `434 passed`(2 red = `test_bootstrap_runtime` scan 틱 quiescence 15s 초과 — below-normal CPU 부하 인공물, 격리 `1 passed in 10.90s`) · 데스크 6모듈 `314 passed`(1 red) → 원인 = `/api/trade` 핸들러의 `import desk_data` 가 `ModuleNotFoundError`: 인프로세스 테스트 서버에서 `scripts/ops` 가 sys.path 에 오르던 것이 `_win_helpers()` 호출의 **부작용**이었고 U10 의 non-waiting `/api/status` 경로가 그 우연을 제거 → `crypto_desk.py` 가 import 시 자기 디렉터리를 sys.path 에 고정(lead) → 데스크 전체 모듈 단독 `135 passed`, 4모듈 `179 passed`, 하니스 2종 OK. **커밋 `cd00521a`**(shell.html 자체 추정 히트맵 `liquidation_estimate.heatmap` 재배선 포함).
- U5c 워커 보고(`aba949ed…`, base 180af2af, 7파일 +844/−102): A6b #2 시간순 소진(step·print 단일 타임라인, 뮤테이션 4 red) · #3 remaining 분포 채점(3 red) · #4 append-only 실패 영수증(`recorded_at/available_at`, `attest_visibility_clock` 단조 fence, `evaluations()` 가용시각 필터, additive 마이그레이션·v1→v2 replay, 3 red) · #8 예산 선검사 + 최고(古) 의무 우선(2 red) — **10/10 red**. astra 반례 재측정: 유입 전 print → 잔존 10,000 유지(후 print 9,949.8) · A[90,92] 소진 셀 → capture 0/Brier 1.0/cells_scored 1 · 13시 대기 1건 유지(15시+ 0) · burst 90 의무 2턴 소진. `LIQUIDATION_ESTIMATE_POLICY_VERSION v1→v2`(shape 변경 = 새 series identity; metric 이름 불변이라 데스크 무영향 — lead 승인). 자체 REFUTE 에서 `desk_data.py:861` 직렬화(available_at datetime) 3줄 수정. `apply_decay_and_consumption` 은 생산 호출자 없음(잔존 결정 항목). 요약행 `211 passed`·`163 passed`·`31 passed`. lead: `git apply --3way` 메인 적용 → 대상 테스트(§4.44).
- **대표님 지시(23:3x)**: "솔라나 추격숏 왜? 지지 여러 번 리테스트 + 반등이면 롱·스탑 직전 저점인데. 전략 전부 검토, 진입 시 지지·저항 판단 로직 있나 전부 체크." lead 실측: 진입 = `RF3_crowd_fade_scalp` SHORT 99.50(15m 트리거봉 13:15~13:30Z o99.76 h99.78 l99.38 c99.52; 스탑 99.8028=1.3×ATR+wick; TP manage), 13:45Z 봉 보호스탑 99.81 손절. 3m 테이프: 99.4~99.5 지지 **4회+ 리테스트**(12:36·12:39·12:45·12:48·13:24 플러시 99.38·13:27·13:30) 후 반등 → 13:51 100.18. 13:31Z 관측 `levels_json`: supports=[97.35 4h swing] **뿐**, resistances=[99.69 1h HVN 1.0, …], nodes=[99.72 5m POC] → 구조 층이 단기 다중 터치 지지를 **전혀 만들지 않음**(LevelBook TF·`_MIN_TOUCHES_FOR_A_LINE` 구성) + RF3 는 LSR 발산·taker flip·반전 캔들만 보고 **위치 조건 없음** + 시나리오 층에 "반대 구조까지 여유/스탑 비율"·"직전 다중 터치 레벨 역방향 금지" 게이트 **없음**(grep: `opinion_anchor`·`pattern_retest`·`nearest_support/resistance` 만). 클래스 = 진입 구조 위치 판단 부재. → **U12 워커 디스패치**(브리프 `brief_U12_structure_location_gate.md`: 13:30Z 19무기 재구성 · 19×6 감사표 · 단기 다중 터치 레벨 + 시나리오 층 단일 구조 위치 게이트 + fade 계열 location_rule + 기대 롱 셋업 보강 · 최근 진입 전수 회고 수치 · 2렌즈 REFUTE).

### 4.44 U5c 커밋 `856c75d0` · 재기동 #7(00:06 KST, U10+U5c 라이브) · 데스크 사이클 (00:0x~00:1x KST)
- 재기동 #7 +2.5분: 틱 실패 0 · manage decision 46 · 스캔 5회 전부 5심볼(skip 0) · `database is locked` 0(스냅샷 writer busy 5s+재시도 라이브) · kill 정상 · 포지션 1. 봇 자식 ABOVE_NORMAL 재적용.
- 데스크: 구 인스턴스 PID kill → orca 제어면 재기동(새 코드): 실인터프리터 nice 16384/io 1(핫픽스 7), **`/api/status` 200 in 71 ms**(U10 무대기 계약 — 구 인스턴스는 저우선순위에서 3분 무응답이었음).
- U3b: 워커 패치 23:58 갱신본을 lead 가 wt_head(0bea3831)에 선적용 → 소유 테스트 묶음 + astra A7b(5 반례 재검) 병행 가동(보고서 도착 전 선행; 워커가 갱신하면 재실행).

### 4.45 A7b(astra xhigh, U3b 재검) — S0 2 · S1 3 · S2 1 → U3c 재작업 · 회귀 #4 가동 (00:2x KST)
- 확인됨(REJECTED = 수정 확인): A7 스냅샷 반례(captured_at>t 미취소·≤t 취소) · malformed validation 미취소 · 최초 봉인 불변(신규·마이그레이션 DB) · 1,802B 왕복·digest 동일 · 관측성. 
- 잔여(ACCEPTED, 실저장소+재조립 파이프라인 재현): **S0①** maker 경로 premise 취소가 `cancel_requested_at=t`(결정시각)로 기록 — 지식시계(t+10s) 재독은 declaration 분기만(`entry_execution.py:2573`, `_premise_receipt_clock`) **S0②** `apply_leg_validation(available_at=t+10s)` 를 `_intent_refusal(·,t)` 가 digest 만 보고 취소(`scenario_store.py:2470`, `entry_execution.py:2465`) **S1③** taker fallback·crash 복구 2경계에서 premise 분류·사유 유실(EXPIRED/passive_expired·INVALIDATED(`passive_canceled:` 접두 → 구 substring 분기)·사유 없음) **S1④** READY 부분체결 여전히 100 과청구(300/100, 요구 400/200 — 예약 risk_cash 는 이미 잔여) **S1⑤** 미래 `validated_through` 가 거절 아닌 진행(`premise.py:386` None 반환 → filled=1) **S2⑥** 재검증 시각이 검증 사실을 나타내지 못함(소스 없어도 갱신·성공 갱신은 메모리만). 테스트 false comfort 2건(`test_entry_execution.py:724` 분류 직접 주입, `test_opportunity_gate.py:489` positions=()).
- 처분: U3 워커에 U3c 지시(6건 + false comfort 2건, 반례를 통합 수준 테스트로). U3 착륙은 그 뒤 A7c. wt_head 의 U3b 소유 테스트 묶음은 참고용으로 완주.
- **회귀 #4 가동**(HEAD 8700c587 = 라이브 코드: 핫픽스 5~7b·U5b·U10·U5c) — `C:/pt/reg4.py` 순차 5샤드, CPU below-normal·I/O normal.

### 4.46 핫픽스 8 — 재기동 #7 후 source_availability 잠금 19건(수집 영수증 유실) → 저장소 WAL 전환 + 보존 lane 읽기 분리 (00:4x~01:0x KST)
- 실측: 재기동 #7 창에서 `database is locked` 19건 전부 `infra/source_availability.py:_writer`(재기동 #6 창 0건; 스냅샷 저장소는 U10 busy 5s 후 0건). 첫 발생 15:14:37Z = U10 보존 lane 의 부팅 첫 pass: `prune_raw_payloads` 가 `BEGIN IMMEDIATE` 안에서 3-way JOIN+GROUP BY 후보 탐색(77k revision·40k raw·1.8 GB)을 돌려 쓰기 락을 수 초 점유 → 5 심볼 capture 스레드 `append`(busy 2s) 실패 → "liquidation estimate series registration failed" = **수집 영수증/리비전 유실 19건**(대표님 "무결 수집" 위반). 부가 발견: 이 저장소만 17개 중 유일하게 **rollback journal(`delete`) 모드** — 모든 reader(데스크 read model·history·탐색)가 writer 의 COMMIT 을 막고 writer 가 reader 를 막는 구조(동시성 테스트로 확인: WAL 아니면 append 가 탐색 뒤에서 1.24s 대기).
- 조치: 회귀 #4 중단(소스 편집 필요) → **핫픽스 8 `$(git log --format=%h -1)`**: `PRAGMA journal_mode=WAL`(초기화, 다른 16개 store 와 동일) · 후보 탐색을 read-only 핸들의 일반 읽기로 분리(`_discover_raw_candidates`) · 최고(古) 가시성이 cutoff 이후면 탐색 자체 생략 · 쓰기 트랜잭션은 limit 행의 UPDATE+영수증만, 행마다 재검(리필·재사용 digest) · 테스트 3건(1.5s 탐색 중 append <1s 착륙 · 젊은 store 탐색 생략 · WAL). `131 passed`. 재기동 #8(라이브 파일 WAL 전환) + 회귀 #4 재가동(§4.47).

### 4.47 재기동 #8(00:57 KST, 핫픽스 8 라이브) 사후 실측 · 회귀 #4 재가동 (01:0x KST)
- 재기동 #8 +2.5분: 틱 실패 0 · manage decision 39 · 스캔 5(skip 0) · **`database is locked` 0 · 영수증 등록 실패 0**(재기동 #7 창: 19/19) · 라이브 `source_availability.sqlite3` `journal_mode=wal` 확인 · kill 정상(epoch 77) · 포지션 1. graceful 20s 초과로 taskkill escalate(스캔 그라인드 중 종료 — 종료 시간은 U11 관찰 항목).
- 회귀 #4 재가동 00:59(HEAD `c0367374` = 라이브 코드, 순차 5샤드, CPU below-normal·I/O normal) — 결과 §4.48.

### 4.48 대표님 우선순위 개정(02:2x KST) → 트레이더 진단(T1) · U3c 인도 → astra A7c · U15/HF10 디스패치 · 회귀 #4 최종 (02:2x~03:2x KST)

- **대표님 지시(02:2x, 격노)**: 핫픽스·인프라에 astra 낭비 금지 — astra 는 **전략·시나리오·포지션관리 검수에만**, 핫픽스는 opus 로. 우선순위 = ①전략·시나리오·포지션관리 파이프라인 개선(봇이 나쁜 자리에서 진입해 손절 — 백테가 아니라 트레이더로서 사고해 보완) ②각 과정 최적화 ③테스트는 적당히(진전 먼저). 게임 삭제 → CPU 경합 원인 소멸. 메모리 `feedback-priority-strategy-first` 기록.
- **회귀 #4 최종**(`C:/pt/reg4_summary.txt`): A 4805 passed · B 1916 passed 1 skipped · C 2992 passed · E 3 failed/1097 passed(2 부하 flake + HF9 로 봉합) · **D 1 failed/511 passed** — `tests/auto_trade/replay/test_report.py::test_report_reads_the_store_read_only`(리포트 생성이 `runtime.sqlite3`/`observation_snapshots.sqlite3` 헤더를 바꿈 — 저장소 open 경로가 쓰기). 인프라 → **HF10 opus 일꾼**(worktree `agent-HF10`, 산출 `C:/pt/HF10.patch`).
- **T1 트레이더 진단**(`research/T1_trader_diagnosis_20260914.md`, 09-06~13 청산 80건 부검): 순 −480.6 · 승 30/패 50 · 74/80 protective_stop · 롱 8/30 승 · 스탑 폭 <0.40 % 49건(승 15) vs ≥0.60 % 12건(승 8) · 패자 24/50 30분 내 스탑 · exit_reviews premature_stop 35/78(청산 후 markout 피크 중앙 +1.6R) · 패자 49 중 24 는 +0.25R 도 못 봄(추격), 18 은 +0.5R 후 풀스탑(관리) · cost_r 중앙 0.28R. 원인 5(코드 근거 file:line): ①스탑=ATR 배수/패턴 국소 극값(구조 아님) ②자리 미판단(U12) ③추격 진입(B 수용 경로·RF 반전봉 종가) ④HTF 방향은 기울기뿐(S07) ⑤관리 버퍼(0.5 ATR)가 초기 스탑보다 넓음. 처방 = U12(자리) · **U13**(구조 스탑+추격 금지, 브리프 작성 — U12 착륙 후 디스패치) · **U15**(관리: give-back 18건 원장 추적 → 잠금 규칙·앵커 되잃음 조기 청산·첫 구조 부분 익절, opus 디스패치 03:0x, worktree `agent-U15`) · U16(HTF 정렬, 측정 후).
- **U3c 인도**(02:4x, 워커 보고): `C:/pt/U3c.patch` 209 KB · 19 파일(+`entry/premise.py`, `test_premise.py`) · base `0bea3831` · HEAD `c32baaab` 에 clean apply. A7b 6건 전부 수정 주장(지식시계 취소 스탬프 · 미래 available_at 미관측 처리 · taker fallback/crash 사유 typed 매핑 · READY 청구 membership · AXIS_CLOCK 미래 validated_through 거절 · 재검증 durable 컬럼). 테스트 요약행: 56 passed · 6 passed · 229 passed(7:36) · 975 passed(3:43). 미실행: replay 부분집합·manage/dashboard 묶음·뮤테이션(지시로 중단). 신규 거동 2건(호스트 시계 역행 시 라이브 진입 취소 · READY 틱당 UPDATE 1건) → **astra A7c 검수 가동**(03:0x, `C:/pt/wt_head` = 0bea3831+U3c, 출력 `research/A7c_code_review_astra_xhigh.md`).
- 봇: 재기동 #8 PID 56528 uptime 1h38 정상(하트비트 14초, kill 0, 열린 포지션 1).

### 4.49 U12 착륙 `ff2dc023` · 재기동 #9(03:5x KST, U12+핫픽스 9 라이브) · A7c 판정 → U3d · U13 디스패치 (03:2x~03:5x KST)

- **U12 인도·착륙**: 워커 보고 — 패치 37 파일 +2164/−46, SOL 13:30Z 재구성(19 무기 × 2 방향 `scan_dispositions` 원장 실측: RF3 SHORT 만 `scenario_materialized`, A_pullback/L4/RF1/BM1/C2 `regime_not_allowed`, S_sweep `no_sweep_reclaim` 156/156 — 스윕할 SWING 레벨이 책에 없었음), 감사 집계(room 검사 0/19 · 역방향 근접 금지 0/19 · S/R role 방향 사용 3/19 · 구조 스탑 3/19 · 터치 수 1/19), 수리 = `LevelBook.near_levels`(정책 S 지평 50봉, 구조 하한 미만 TF, `rejection_count`) + `scenario/structure_location.py` 단일 게이트 4검사(degenerate_stop / held_counter_structure / no_room(손익분기 거리 유도) / no_backing_structure) + 19 무기 `location_rule` 자기 선언(AT_STRUCTURE 3 / OWN_STRUCTURE 16) + S 스탑 스윕 극단 너머 + A/S 근거리 순회. 회고 n=102: 55 거절(−0.481R) vs 47 통과(−0.217R), t=−1.42 in-sample — 효과 주장 없음; 근거리 계보 없이는 분리 소멸. 2렌즈 REFUTE accepted 13 전부 수리, S0 0. lead 재실행: `1257 passed in 76.80s` · `54 passed in 30.98s` → 커밋 **`ff2dc023`**. 남긴 판정 3: ①A_pullback `regimes={TREND}`(대표님 셋업이 transition 프레임에서 롱으로 나려면 필요 — 전략 변경, astra A8 §A 질의) ②모델독립 감사 → **astra A8 가동**(`C:/pt/wt_u12`, 브리프 `research/A8_brief.md` — 트레이더 렌즈 A~H) ③통과 후보 room/backing 수치 저장(`infra/scenario_store` 직렬화, 후속).
- **재기동 #9** 03:5x KST: 열린 포지션 2건 durable 유지 → graceful 종료 → PID **55720** (ff2dc023 = U12 + 핫픽스 9). 에스컬레이션 Monitor 재무장(consecutive failed ticks / worker death / worker_critical / kill / Traceback). 5분 후 probe 예약(structure_conflict 사유 코드·near_levels·틱 실패·slow ops).
- **A7c(astra, U3c)**: 착륙 보류 — **S0 1**(재시작 후 재검증이 로컬 캐시를 시각 하한으로 써 durable refresh 무시 → 취소 cutoff 후퇴 → 늦게 도착한 체결 검열: 0.4 → 0) · **S1 1**(taker fallback 거절 + abandon→resolve 크래시 조합에서 사유·분류 소실 — `effect_outbox.reason` 미사용) · S2 2(같은 시각에도 `BEGIN IMMEDIATE` 매번 · 운영 카운터 ≠ durable 분류) · "typed mapping" 주장 기각(`"invalidat" in reason` 잔존). A7b 6행 중 4행 REJECTED(수정 확인), 1행 부분. 호환성(legacy intent 1,346바이트 왕복·migration·downgrade read) 확인. → 같은 워커에 **U3d** 재작업 지시(6항목, 엔트리 레인 테스트만; replay 부분집합은 착륙 전 lead 1회).
- **U13 디스패치**(03:5x): worktree `agent-U13` @ `ff2dc023`, 브리프 `brief_U13_structural_stop_no_chase.md`(80건 사후 측정 → geometry primitives 단일 관문: 구조 스탑 `farther_of` · 도달 한계 DEFER · 노이즈 바닥 · 진입 이격 → 리테스트 지정가; 무기는 제안만).
- 진행 중: U15(관리) · HF10(회귀 D 1건) · U3d · U13 · astra A8. 규칙: astra 는 전략·시나리오·관리 슬라이스(U12/U13/U15/U3)에만.

### 4.50 재기동 #9 사후 · A8(astra, U12) → U12b · HF11/U14 디스패치 · 방향 충돌 실측 (03:5x~04:3x KST)

- **재기동 #9 사후 5분 probe**: PID 62392(런처 자식) 하트비트 정상, kill 0, 열린 포지션 2, 스캔 16회/5분, 틱 실패 0, slow manage 40회(2.1~3.8 s — `campaign_increases` 1.2~1.8 s/틱, 재기동 전과 동일 = U12 회귀 아님; 관리 레인 성능 슬라이스 후보). Traceback 2 = `source_availability.append` `database is locked`(추정 청산 series 등록 ETH/SOL 유실 — 재기동 #8 의 잔여와 같은 클래스) → **HF11 opus 워커**(`agent-HF11`, scoped busy+재시도 또는 in-process writer 직렬화, 유실은 영수증으로). 15분 `scan_dispositions`: candidate 4(XRP L1 LONG × RF3 SHORT 매 틱 동시 — arbiter `side_conflict` 가 rank 로 해소, 지난 7일 후보 프레임 7,418 중 양방향 동시 134(2%)), `structure_conflict` 0(아직 DEFER 사례 없음 — 누적 관찰).
- **A8(astra xhigh, U12 트레이더 렌즈)**: S0 없음(미래 봉 참조·주문 경로 신설 없음 확인) · **S1 4**: ①마크 한 틱(99.52→99.50)으로 근거리 밴드 role 이 SUPPORT→RESISTANCE 로 뒤집혀 SOL 숏이 `held_counter`→통과(`book.py:527`, `query.py:351`) ②새 DEFER 가 기존 WAITING/RESTING 진입을 철회하지 않음(`scan.py:1727`) ③LEG2/ADD 레그 미검사 ④"fade 는 구조에 붙어서만" 미구현(RF* OWN_STRUCTURE) · **S2 3**: 최소 스톱 검사가 먼 밴드 끝 기준 · 목표 겹침 제외가 과광 · 롱 발화·뮤테이션 주장 과장(근거리 생산 제거해도 24 테스트 통과). 트레이더 답: A(합성 재구성 — 숏은 `held_counter_structure` 거절 확인, **롱은 발화 안 함**: A 는 regime + 15m 트리거봉 음봉, S 는 15m 스윕/거래량) · D(runway 는 `max(cost, m×stop)` 가 맞고 근접 스윕 해석 오류 — "최근 반등" 의미 미구현) · E(fade 위치·reach 는 U13 한곳 소유) · F(책당 ~13 ms, 캐시 없음, 관리 레인 포지션마다 재생성) · G(회고 동일 표본 주장 uncertain — 거래별 판정표·스크립트 부재).
- **판정(lead)**: 라이브 롤백 없음(paper·실패 방향은 과/소차단). 재작업 **U12b**(같은 워커, `agent-U12b`@462bba8b): 근거리 레벨 polarity(피벗 극성)+"최근 반등"(마지막 거절 시각·방향·이후 종가 관통 없음) 기반 판정 · 레그별 게이트 · 최소 스톱 = 스톱 쪽 밴드 끝 · 목표 제외 = 같은 구조만 · `room_floor = max(cost, m×stop)`(m=1.0 unverified) + 47 통과 건 분포표·거래별 판정표·재현 스크립트 · 통합 뮤테이션 테스트 · **대표님 롱 셋업 구현**(A_pullback: TRANSITION/RANGE 에서 근거리 레벨 `rejection_count≥2` + 그 레벨 TF 종가 리클레임 + 직전 저점 스탑 — 전략 변경이라 A8b astra 재검수) · 피벗 사실 캐시(watermark 키). 라우팅: DEFER→기존 진입 철회 = **U3e**(U3d 착륙 후 premise `structure` 축) · fade 위치 = **U13**(backing 구조 너머 스탑 + reach = 위치 규칙, 한곳 소유 — 워커에 addendum 전송).
- **U14 디스패치**(04:1x): U12 소비자 배선 — `levels_json` 에 `near_levels` 파티션(상한·truncated 표시), 데스크 차트 근거리 레벨(구분 스타일), 시나리오 큐에 `structure_conflict:*` 사유(`agent-U14`@462bba8b, opus).
- 진행 중 워커 7: U13 · U15 · U14 · U12b · U3d · HF10 · HF11 · (astra 대기 없음). 착륙 순서(안): HF10/HF11(인프라, opus 검수) → U15/U13/U12b(각 astra 검수) → U3d(→A7d) → 재기동 #10.

### 4.51 관리 레인 py-spy 실측(04:3x KST) → U17 브리프 · Monitor 필터 정제 · 재기동 #9 30분 사후
- py-spy 40 s(PID 62392, 1,869 샘플): 관리 틱 32 % 중 `_execute_joint_campaign_plans → allocate_management_intents` 12.1 %, `_manage_position` 10.8 %. leaf = JSON encode/decode 13.3 % · 관측 저장소 창 읽기(`kinetics_samples`·`_seal_visibility`·`marks_by_tick`) 12.8 % · `source_availability._writer/_seal` 6.4 % · `exposure_targets._assert_runtime_visible` 3.3 %. `slow manage tick 2.1~3.8 s` 매 틱(포지션 2). → `brief_U17_manage_lane_perf.md`(U15·U3d 착륙 후 디스패치, 우선순위 2). 원자료 `C:/pt/pyspy_0430.txt`.
- 재기동 #9 후 30분: Traceback 6 = 전부 `source_availability.append` `database is locked`(추정 청산 series 등록 유실 — HF11 진행) · 18:19:41~43Z 4 레인(kill/manage/entry/exit) 동시 `TimeoutError`(1 consecutive, 자가 회복 — 호스트 순간 정지, 원인 미확인). Monitor 재무장: 잠금 클래스 제외, `consecutive ≥3`·worker death·kill·기타 Traceback 만.
- **호스트 포화 대응(04:4x)**: 실측 cpu 72.8 %(16코어) · 디스크 읽기 80 MB/s · 메모리 80 % · 프로젝트 파이썬 27 프로세스(워커 7 × pytest 묶음 동시) → 재기동 #9 후 40분간 4 레인 동시 `TimeoutError` 5회(최대 2 consecutive). 조치 ①봇 자식(62392) ABOVE_NORMAL 재적용 ②`C:/pt/lowprio.py` 에 **호스트 전역 heavy-run 락**(`C:/pt/heavy_run.lock`, `msvcrt.locking`; pytest/replay 만 직렬화, 프로브는 통과, 대기 로그 출력; 자가 테스트 B 가 A 를 10 s 대기 확인) ③Monitor 를 `C:/pt/lane_monitor.py`(잠금 클래스 제외, consecutive≥3·worker death·kill·기타 Traceback) 로 교체.

### 4.52 U3d 인도 → astra A7d 검수 가동 (04:5x KST)
- U3d(워커 보고): `C:/pt/U3d.patch` 235 KB · 20 경로 · base 0bea3831 · HEAD `bbe170d0` 3-way check clean. A7c 6항목 수정 + 각 revert 증명(`1 failed` × 5): ①재시작 하한 = `max(cache, durable)`, refresh 는 `max(floor, now)` ②fallback+crash 복구가 `effect_store.read_outbox_reason`(순수 SELECT, +18줄) 우선 ③no-op refresh 는 트랜잭션 0 ④premise 판정 카운터 = durable 분류(비-premise `claim_denied` 의미는 보존 — 기존 9 테스트가 잠금) ⑤`REASON_WRAPPERS`+`unwrap_reason` 테이블 ⑥clock 축은 출생 proof 만 판정(durable refresh 앞섬 = 호스트 시계 후퇴 = 전 intent 동시 → 책 전체 공급 정지 방지; 하한이 체결 검열을 막음) + 로그 4시각. 테스트: `5 passed` 신규 · `1 failed, 418 passed in 994.79s`(실패 1 = IOPRIO_LOW 타이밍 red, 일반 우선순위 격리 `1 passed`). 미실행: replay 부분집합·manage/dashboard 묶음(lead 가 합성 트리에서 1회). → **astra A7d**(`C:/pt/wt_head`=0bea3831+U3d, `research/A7d_brief.md`; U3e = 구조 게이트 DEFER 의 premise 축 질의 포함).
- 착륙 계획: U3d 는 U13/U15/U12b 와 함께 합성 트리에서 replay 부분집합 1회 후 재기동 #10.

### 4.53 HF11 인도 — source_availability 쓰기 경합의 근본 원인·실측 (05:0x KST)
- 워커 실측(로그 08:57Z→18:45Z): **유실 984건**(수집 영수증 881 · 추정 청산 series 등록 85 · 카탈로그 읽기 18), 연속 밴드 139개(최장 100 s/43연속), 실패 간격 중앙 2.2 s = 2 s busy 상한을 매번 다 쓰고 짐. 핫픽스 8 후에도 재기동 #9 이후 57건. **원인** = 프로세스 내 writer 직렬화 부재(카탈로그 `_append` 는 자기 RLock 만, scan 레인 추정 등록은 심볼별 executor 스레드에서 무락, `_seal` 이 두 번째 배타 트랜잭션) + 읽기와 공유한 2 s busy. 쿼리 자체는 인덱스 서빙(0.28~1.5 ms) — 디스크 포화(`slow candle history 2.4~4.0 s` 와 동시)가 커밋을 2 s 밖으로 밀었다. 보존 pass 는 아직 실행된 적 없음(store 가 7일보다 젊음 — `source_raw_removals` 0행). 프로세스 밖 writer 없음(데스크 read_only).
- **수리**(`C:/pt/HF11.patch`, 4 파일): 저장소 writer `threading.Lock` + busy 5 s + 재시도 1 + `write_contention()` 카운터(U10 관측 저장소와 동형) · scan 요약행 `source_writes(retried= lost=)` · 카탈로그 경고에 예외 타입. 테스트 `250 passed in 376.67s`(동시 append 4 스레드 순서 증명 + 프로세스 밖 holder 유실 카운트). HEAD 3-way check clean. → **opus code-reviewer 검수**(재진입 데드락·재시도 중복 삽입·PIT 가시성·레인 상한 내 최악 지연) 후 착륙·재기동 #10.
- 잔여(워커): `readings_for()` 가 identity 마다 연결 1개(심볼당 21~23 identity ≈ 틱당 110 open/close, 2.11 GB WAL) — 별도 성능 슬라이스 후보(우선순위 2, U17 계열).

### 4.54 A7d(astra, U3d) → U3e(HEAD 기반, 구조 premise 축 포함) (05:1x KST)
- A7d: **S0 0**(uncertain 1 — 마지막 floor 읽기와 취소 쓰기가 두 실행자 사이에서 비원자적; 부트 singleton + 단일 reducer 로 미도달) · **S1 2**: PREPARED 복구가 durable premise 사유를 버림(`entry_execution.py:998` → `claim_denied=1, reasons=[]`) · TTL 이후 복구에서 reaper 가 premise 거절을 EXPIRED 로(`:705`, `scenario_store.py:3180`) · **S2 3**: 일시 `OperationalError` 로 영구 legacy 귀속 영수증(`manage_execution.py:2730`) · `campaign_reason` 이 `/api/trade` 에서 탈락(→ U14 addendum) · 분류표 제거 뮤테이션 생존 + fallback 도달 생산 사유 다수(entry_fill_*/passive_*/campaign_*/exposure*). 확인: A7c 반례 전부 수정, no-op lock 1회, 카운터 범위 제한 타당, birth-only clock 제한 동의(단독 clock 후퇴 로그 없음), write-rate 는 틱당 배치 권고. **핵심**: 전제 재검증(`:2626`)은 저장된 선언·regime·validation 만 비교 — U12 구조 충돌은 premise 거절로 연결되지 않음 → U3e 에서 관측 가능한 `held_counter_structure`/`no_room` 만 노출 증가 거절로(전체 DEFER 일괄 거절 금지).
- 조치: 같은 워커에 **U3e**(HEAD `4ddb65b4` 새 worktree + U3d 3-way 적용 → 누적 패치): S1 2 · 분류표 테스트/생산자 표 · legacy 귀속 분리 · clock 후퇴 단독 로그 · 틱당 refresh 배치 · **구조 premise 축**(`assess_structure_location` 재사용, 라이브 LevelBook, PIT, 리스크 증가 작업만).
