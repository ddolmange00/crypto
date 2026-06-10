# 세션 결과 — R1 잔존 S1/S2 청산 (부분, 2026-06-11)

> Roadmap v4 R1 트랙. Codex 쿼터 다운(9:26 reset 대기) → codex_required·learning_loop 항목은 staged, 독립 검증 가능한 항목부터 완결.

## 완료 (커밋 72c3425, 회귀 exit 0)

### ✅ F-2 — US 세션 DST 교정
- **문제**: `us_market_client._current_session()` 이 NYSE 시간을 UTC 고정오프셋(14:30=EST 겨울)으로 박아 EDT 여름(13:30 UTC 개장)에 첫·마지막 1h를 pre/after로 오판.
- **수정**: `zoneinfo America/New_York` 기반으로 교정. 순수함수 `_classify_session(now, local)` 분리(시간주입 테스트 가능). tzdata 부재 시 기존 UTC 오프셋 fallback(graceful).
- **테스트**: 신규 7건(EDT 개장/경계·EST·주말·overnight·UTC fallback). `tests/test_us_market_session_dst.py`.
- **부수 발견**: `market_session` 출력은 **현재 소비자 0**(grep 확인) — F-2는 잠재 버그 교정이지 라이브 행동변화 없음. 원 audit의 "macro bias 입력 신선도 왜곡"은 과대평가였음. **market_session 미배선 = 별도 발번**(session-risk 게이트 의도였는지 확인 필요).

### ✅ F-1 — taker_flow forming-bar drop
- **문제**: `taker_flow_client` 가 Binance klines 마지막 forming(진행중) 봉을 포함 반환 → `net_taker_imbalance` 의 `bars[-lb:]` 윈도우에 부분볼륨 유입 → SpotPerpCVD 의 div·z-baseline 이 intra-bar repaint(스캔 시점마다 가변). candle 경로(snapshot.candles_15m)는 IMP-250로 이미 forming-drop인데 taker_bars만 불일치.
- **수정**: `limit+1` fetch 후 `[:-1]` drop(IMP-250 candle 경로와 동일 계약). `drop_forming` 파라미터(default True) + cache key 분리.
- **시너지**: `divergence_baseline.record` 의 연속중복 dedup(line 85-86)과 결합 → 봉당 closed div 1샘플만 기록(과거엔 forming이 매번 미세히 달라 dedup 무력화). baseline이 오히려 깨끗해짐.
- **테스트**: 신규 2건(forming drop·cache key 분리) + 기존 추출테스트 3건 `drop_forming=False`로 의미보존.
- **독립 검증(Claude quant-lens, Codex 대체)**: **S0/S1=0**. off-by-one **없음**(taker·candle 경로 동일 `[:-1]` 계약, 같은 closed 봉서 종료). S2 transition-contamination(과거 forming-포함 288샘플 baseline ↔ 신규 closed 혼입)은 deque maxlen 288 자연 rollover ≈72h로 자가소멸, **재시드 불요**(자연 rollover가 ~5h dormancy보다 기회비용 낮음). 유일 recorder=`a5_positioning_observe._observe_cvd`(read+record), spot_perp_cvd=read-only — 둘 다 drop_forming=True 정렬.

## 판단 보류 (수정 안 하는 게 옳음 — 근거 명시)

- **SC_N_SAMPLES 1→3**: 봇 기동 시 `gemini 429(quota)` 관측 = LLM 가용성이 현재 지배적 문제(audit: LLM ~100% 다운). 관리 리뷰 호출을 3배로 올리면 쿼터 고갈을 악화 → **현 1 유지가 옳음**. sanitize/tier/kill 게이트가 backstop. 쿼터 헤드룸 확보 후 재검토.
- **suppression.py 배선**: `should_suppress` 의사결정 경로 소비자 0. 배선은 "성과 나쁜 엔진 자동억제"=전략 변경 → observe-first 벳팅([[feedback_trading_algo_vetting]]) 필요. R1 즉시수정 아님. `.env` 오신 주석만 정정(R0에서 완료). 배선 or 제거는 R7/벳팅 프로그램.

## Codex 대기 (쿼터 복구 후 — §6 learning_loop / §3 broker_adapter 게이트)

- **IMP-340/341** (broker_adapter S1): 보호주문 write-back skip 시 orphan 거래소 STOP 미취소 + SL no-retreat 가드. codex_required, 최고위험 → 설계만 하고 Codex safety sign-off 후 구현.
- **attribution decision_id EXACT 승격 + weekly_review 입력 정화**: learning_loop(§6) = Codex review+quant 둘 다 필수. confidence_calibration 의 EXACT 패턴을 attribution.py에 이식 + weekly_review에 venue·window·fill-guard.

## 발번 대기 (investigation/hygiene)
- position desync 2건(executor.py:907 stale 체결가 / 비영속 orphan BTC@67500 주입경로 미규명)
- market_session 미배선(F-2가 교정한 출력이 어디에도 안 쓰임 — 의도 확인)
- kelly.py dead 모듈(프로덕션 소비자 0, kelly_sizing가 라이브) — reference-only 마킹 or 제거

## 다음
Codex 9:26 reset 후: ① 병합분(74206ac·5a0348f·beec531) learning_loop/risk confirmatory ② IMP-340/341 safety → 구현 ③ attribution EXACT review+quant. 그 전까지 R2 enforce 직렬 1순위(D3 rvol_tod) 착수 가능.
