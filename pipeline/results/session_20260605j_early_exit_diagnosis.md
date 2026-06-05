# 세션 결과 — 2026-06-05 (세션 j: 조기청산 opportunity cost 진단 인프라)

> 봇: paper 가동(PID 22183). read-only 분석 도구 — 주문/리스크/학습 무변경. 회귀 0.
> 트리거: 주인님 통찰 — "자리 좋은데 왜 일찍 청산하고 더 나쁜 자리에서 FOMO 재진입하나(=감정매매)".

## 1. 주인님 진단 (데이터 입증)

16:44·18:28 ETH 거래 분석:
- **16:44 ETH 숏**(Day15m/swing): MFE **+4.28%** → TRAILING_SL **+1.40%** 청산 = **2.88%p 반납**.
- **17:28 재진입**(44분後, 1668.29 = 더 나쁜 자리) → **18:28 TIME_STOP −1.04% 손실**.
- 18:28 청산(1684) → 현재 ETH 1663 = 숏 들고 있었으면 **+1.23% 더**(추세 조기절단).
- 18:28 swing 이 60분에 끊긴 이유: `resolve_max_hold`(IMP-289) — Day15m swing 은 native 60분 시작,
  **proof(`is_hold_proven`, MFE~0.5R) 미달이면 60분 유지**. MFE 0.57% proof 미달 → 60분 TIME_STOP.
  설계대로지만 **추세 초입을 못 기다림**.

→ 근본 = **조기청산**(트레일 타이트 + TIME_STOP proof 미달), 재진입은 증상.

## 2. 구현 — 조기청산 진단 도구 (read-only)

**신규** `scripts/analyze_early_exit.py` (2축):
1. **capture gap**(trade_log 즉시): exit_reason × engine × style 별 `capture_ratio=pnl_pct/mfe_pct`
   (낮을수록 조기청산) + `left_on_table=mfe−pnl`(버린 이익%). mfe>0.1% 청산만 capture.
2. **post-exit drift**(`--with-postexit`, 1m 캔들 join): 청산 후 N분(15/30/60/120) 방향 유리
   best move% = "들고 있었으면 더 먹었을" 추세 지속.

## 3. 데이터 결과 (전체 169 청산)

**capture (MFE 대비 실현 비율)**:
| exit_reason | n | capture | 버린이익 | 해석 |
|---|---|---|---|---|
| HARD_SL_HIT | 51 | −245% | 0.80%p | 손실 |
| **TIME_STOP** | 50 | **−12%** | 0.34%p | MFE 났는데 0 이하 청산 |
| **TRAILING_SL_HIT** | 41 | **−20%** | 0.53%p | 추세 러너 죽임(16:44 패턴) |
| TP1_HIT(의도익절) | 14 | **69%** | 0.22%p | 양호 |
| TP2_HIT | 5 | **76%** | 0.20%p | 양호 |

**post-exit drift (TIME_STOP n=10, 청산 후 favorable)**:
- 15분 +0.39% → 30분 +0.51% → 60분 +0.68% → **120분 +1.16%**
→ TIME_STOP 청산 후에도 추세 지속(주인님 18:28 = +1.23% 전형).

**결론**: 의도익절(TP1/TP2)은 capture 69~76% 양호, **트레일 SL·TIME_STOP 이 MFE 대거 버림 + 청산 후 추세 지속** = 주인님 진단 데이터 확정.

## 4. 검증
- 신규 `tests/test_analyze_early_exit.py` 6건(capture 수식·mfe 제외·low_sample·percentile·venue·구조) + 전체 회귀 0.

## 5. 다음 (데이터 근거 조정 — 추측 금지)
이 도구가 트레일/proof/TIME_STOP 조정의 SSOT. 표본(exit_reason×engine n≥30) 누적 후:
1. **트레일 SL ATR mult 확대**(추세 러너 살림) — TRAILING_SL capture 가 너무 낮은 engine
2. **proof 기준 재검토 / TIME_STOP 추세 연장** — TIME_STOP post-exit drift 가 큰(추세 지속) cell
3. observe→enforce, 단일 플래그. IMP-358(swing proof)/IMP-360 과 통합 검토.
- 사용: `python3 scripts/analyze_early_exit.py [--with-postexit]`.
- 롤백: 분석 도구(실행 중단=롤백, 무변경). [[feedback_promote_preserve_scalp_profit]]
