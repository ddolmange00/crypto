---
type: session_result
date: 2026-07-14
topic: Stage-2 regime-cell split + dynamic prior draft zip
status: complete
---

# session 2026-07-14 — 레짐 셀 Stage-2 분할 + 동적 prior zip

## Priority Snapshot

- **✅ ①** 레짐 셀별 Stage-2 분할 표 (n=256 paper, regime 100% 라벨)
- **✅ ②** 동적 prior 표 초안 + static zip 비교 (코드 미배선)
- **🔶 D-EV:** env 미변경 — 글로벌 `consider_restore_prior_040` 유지, **업트렌드 셀이 손실 싱크**
- **S0:** 없음 · read-only 측정
- **➡️ 다음:** 대표님 — (a) 글로벌 prior 0.40 복귀 vs (b) setup×regime 동적 prior 설계 승격

## ① 레짐 셀별 Stage-2 (venue=paper)

| regime | n | WR | avg net-R | sum net-R |
|---|---:|---:|---:|---:|
| up_trend | 115 | 0.330 | −0.262 | −30.11 |
| down_trend | 74 | 0.473 | −0.117 | −8.63 |
| up_chop | 44 | 0.341 | −0.287 | −12.64 |
| down_chop | 23 | 0.478 | −0.175 | −4.02 |

### regime × setup

| cell | n | WR | avg net-R |
|---|---:|---:|---:|
| down_chop\|revert | 14 | 0.500 | −0.262 |
| down_chop\|trend | 9 | 0.444 | −0.039 |
| down_trend\|revert | 30 | 0.500 | −0.101 |
| down_trend\|trend | 44 | 0.455 | −0.127 |
| up_chop\|revert | 42 | 0.357 | −0.240 |
| up_chop\|trend | 2 | 0.000 | −1.281 |
| up_trend\|revert | 91 | 0.341 | −0.281 |
| up_trend\|trend | 24 | 0.292 | −0.189 |

**핵심:** 글로벌 추세 WR 0.392는 **down_* 셀이 끌어올리고 up_trend|trend(0.29)·up_trend|revert(0.34)가 끌어내림**.

## ② 동적 prior 초안 + zip

규칙(초안, 미배선):

```
dyn = clamp( lit_setup + (raw − lit) · n/(n+k) , 0.25, 0.70 )
k = 150 (문헌 swing 자리)
n < 10 → lit_setup fallback
lit_trend=0.40 · lit_revert=0.55
```

### zip (cell 행 = raw vs 후보 prior)

| cell | n | rawWR | ungate | lit | dyn_shrunk | prior_draft | src |
|---|---:|---:|---:|---:|---:|---:|---|
| down_chop\|revert | 14 | 0.500 | 0.550 | 0.550 | 0.546 | 0.546 | shrunk |
| down_chop\|trend | 9 | 0.444 | 0.505 | 0.400 | 0.403 | 0.400 | lit_fb |
| down_trend\|revert | 30 | 0.500 | 0.550 | 0.550 | 0.542 | 0.542 | shrunk |
| down_trend\|trend | 44 | 0.455 | 0.505 | 0.400 | 0.412 | 0.412 | shrunk |
| up_chop\|revert | 42 | 0.357 | 0.550 | 0.550 | 0.508 | 0.508 | shrunk |
| up_chop\|trend | 2 | 0.000 | 0.505 | 0.400 | 0.395 | 0.400 | lit_fb |
| up_trend\|revert | 91 | 0.341 | 0.550 | 0.550 | 0.471 | 0.471 | shrunk |
| up_trend\|trend | 24 | 0.292 | 0.505 | 0.400 | 0.385 | 0.385 | shrunk |

### fit (n-가중 MAE vs cell raw WR)

| prior | weighted MAE |
|---|---:|
| static un-gate (0.505/0.55) | **0.149** |
| static lit (0.40/0.55) | 0.139 |
| dyn shrunk k=150 | **0.099** |

## 산출물

- `pipeline/results/stage2_regime_prior_zip.json`
- `scripts/analysis/paper_stage2_metrics.py` — `by_regime` / `by_regime_setup` 출력
- `flow_V2/ENGINE_DESIGN_INDEX.md` — D-WR/D-EV 행 갱신

## 미적용 (대표님 게이트)

- `.env` PRIOR / k **미변경**
- `win_prior.py` regime 키잉 **미배선** (초안 표만)

## Rollback

- 측정 스크립트 확장만 롤백 시 해당 함수 diff revert
- prior 정책 무변경이므로 런타임 롤백 불요
