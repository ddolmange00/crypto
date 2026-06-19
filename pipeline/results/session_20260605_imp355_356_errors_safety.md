# 세션 결과 — 2026-06-05 (IMP-355/356 + 에러 작업 + 안전 감사)

> 봇: paper 모드 가동(PID 70131). 실거래 차단 정책 불가침. 전체 회귀 EXIT=0 유지.

## 완료 작업

### 1. 대시보드 곡선 연속화 (IMP-355) ✅ gate CLEAN
- 주인님 결정: testnet↔paper 비교 시각화 폐기(`venue_comparison` 데이터·V3 프론트 제거) → 대신 **곡선/성장률만 testnet+paper 연속**, 헤드라인 성과 숫자(win_rate/total_usdt/per-engine net-R/학습)는 paper-clean 유지.
- `crypto_dashboard_state.py`: `_continuous_curve_enabled()`·`_daily_buckets_from_positions()` + full-venue daily(`series_viz`) → status.daily/growth. `daily_curve_meta`(transition_date) → V3 전환마커.
- V3 `index.html`: passthrough 자동 연속 + afterDraw 전환 가이드선.
- 검증: 신규 테스트 2, 회귀 0, **Codex S0/S1=0**(venue-leak rejected). flag `CRYPTO_DASHBOARD_CONTINUOUS_CURVE_ENABLED`(ON).

### 2. LLM 복구 — gemini→ollama 3b 통일 ✅
- gemini 무료쿼터 완전소진(429) → `.env CRYPTO_AINC_PROVIDER_SCENARIO=ollama` + 런타임 role 4종(SCENARIO/REALTIME_A/B/UNIVERSE) `qwen2.5:3b`. 7b(25초 점유)→3b로 ollama 큐 적체 완화(IMP-328 사고 재발 차단).
- 검증: `scenario_analyzer refreshed model=qwen2.5:3b` 성공 로그. 동적 SL/청산은 LLM 무관(결정론적).

### 3. 익절 확보 + 큰 손절 회피 — 설계 확정 (IMP-356~360)
- Claude↔Codex xhigh 2라운드 + 실코드 검증. **근본 진단: fee-drag 근본=진입**(저변동 quiet을 막기는커녕 confluence score+3/block=False). 동적 SL 구조는 정상이나 MFE<0.5R라 미발화.
- 설계서 SSOT: `pipeline/improvements/ideas/IMP-356-360_exit_entry_overhaul.md`. 5 IMP(356 관측→357 low-vol게이트→358 swing proof→359 giveback→360 time-decay), observe→enforce 2단, 임계=데이터 결정.

### 4. MFE-path 관측 인프라 (IMP-356) ✅ gate CLEAN·런타임 검증
- 신규 `engine/learn/review/mfe_path_observer.py`: favorable_r 궤적 → `reports/mfe_path.jsonl`(throttle + **백그라운드 daemon writer 논블로킹 큐** = hot-path I/O 0). `trade_logger` BTC volatility_zone 기록 보강. `position_monitor` observer hook(`_freeze` skip·fail-soft). 분석 `scripts/analyze_mfe_path.py`(engine×style×regime×vol_zone cohort).
- 검증: 신규 테스트 8, 회귀 0, **Codex 2R S0/S1/S2=0**(S2 hot-path I/O → async writer로 해소, S3 맵cap·전체 fail-soft 해소 — "미세 오점도 남기지 말라"). **런타임 실측: mfe_path.jsonl 260줄 누적**(XRPUSDT 진입). flag `CRYPTO_MFE_PATH_OBSERVER_ENABLED`(ON).

### 5. 런타임 에러 작업 (3건 + Codex S2 2건) ✅
- **price_divergence paper 정합**(bot.py): paper(testnet WS 없음)면 divergence 계산/로깅 skip — 단 hybrid는 WS실패 시에도 fail-closed 보존(Codex S2 정밀화 `or _price_authority()=="hybrid"`). 스팸 62→0.
- **yfinance 로거 억제**(us_market_client): 라이브러리 자체 ERROR를 CRITICAL 억제(우리 코드는 graceful). 스팸 40+→0.
- **deribit negative 캐싱**(deribit_skew_client): 실패(None)도 TTL 캐시 → 재fetch 폭주 차단. + macro_bias 싱글톤화(Codex S2) + mock 시간폭탄 제거(동적 만기). 스팸 250→0.
- 검증: 회귀 0, **Codex S0/S1=0**(price_divergence 행동 불변), 봇 재시작 후 세 스팸 전부 0 실측.

### 6. 매매 안전 감사 (codex-safety) ✅ 이번 세션 회귀 0
- Codex xhigh 전반 감사 → 6건 실코드 판정. **이번 세션 신규 회귀 0**(MFE observer/price_divergence/venue kelly finding 없음). 발견 5건 accepted = **전부 pre-existing risk_engine/kill_switch**(실거래 차단 환경이라 실손 0).

### 7. P3 검증 — 이미 해소됨
- EventPositionReducer `broker.execute()` 버그는 이미 `submit_order` 교정 완료(테스트 19 + 회귀가드). plan stale 정정.

## 등록된 칩 (다음 세션/독립 처리)
1. **`매크로 regime dict.getattr 버그`** (task_b1a545df) — `market_data.py:23`이 dict를 getattr로 읽어 regime 영구 "neutral" 고정(IMP-075 무력화). 1줄 수정이나 전 엔진 threshold 거동 변화 → 영향 분석 필요.
2. **`risk_engine/kill_switch 안전 강건화`** (task_8435a1f7) — kill fail-open(S0), reduce_only 청산 갇힘 equity≤0/symbol밖(S1×2), heat 누락(S1), daily loss 재시작 리셋(S1). 거동 변화 → 영향 분석.

## 현재 상태 (인수인계)
- 봇: paper 모드 PID 70131, 정상. cash 4979.75, 보유 XRPUSDT. mfe_path.jsonl 260줄.
- paper 표본: 13 엔트리 / **6 청산** — IMP-357 cohort 임계(n≥10~30) 아직 미달.
- 전체 회귀 EXIT=0, 에러 스팸 0.

## 다음 작업 (우선순위)
1. **③ 엔진 배선(미착수)**: IMP-246 잔여 — Tier1FundingCliff·Tier1LiquidationReentry WS 이벤트형 2종 fast_path 배선(codex_required).
2. **IMP-357 Low-vol 진입 게이트**: paper/mfe_path 표본 누적(cohort n≥10~30) 후 `analyze_mfe_path.py`로 임계 결정 → 구현(★fee-drag 근본). 그 다음 358/359/360.
3. 칩 2개(market_data regime / risk_engine 강건화) — 독립 처리 가능.
4. P2 net-R 재평가(IMP-347/348/Phase3) / P4 IMP-351 아키텍처 정리 — 안정 구간.
