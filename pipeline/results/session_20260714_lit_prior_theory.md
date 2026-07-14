---
type: session_result
date: 2026-07-14
topic: literature theory prior table (no paper raw)
status: complete
---

# session 2026-07-14 — 문헌 이론 prior (paper 불신)

## Priority Snapshot

- **✅** setup base-rate 문헌 밴드 재확인 (trend 0.40 · revert 0.55)
- **✅** regime×setup **이론 표** (페이퍼 raw 미사용)
- **⚠️** 레짐 delta **크기**는 문헌 부호만 확정 · 수치는 band 안 판단값
- **S0:** 없음 · env/코드 미적용
- **➡️** 대표님: 이론 표 채택 여부 · wiring 범위

## 산출

- `pipeline/results/stage2_lit_prior_theory.json`
- `flow_V2/04_entry/research.md` 날짜 절 append
- 이전 `stage2_regime_prior_zip.json` 의 경험적 dyn_raw/shrunk 는 **신뢰 부족으로 결정 입력 제외**

## 이론 표 (요약)

| setup | regime | prior |
|---|---|---:|
| trend | up/down_trend | 0.45 |
| trend | up/down_chop | 0.32 |
| revert | up/down_chop | 0.62 |
| revert | up/down_trend | 0.45 |

## Rollback

문서·JSON only — 런타임 무변경.
