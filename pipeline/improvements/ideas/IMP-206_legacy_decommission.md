# IMP-206 — Legacy Decommission

> Phase 7-6 (Phase 6). 정적 토글 단계적 폐기.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

AI Native가 default ON 된 시점에 — 정적 토글/하드코딩을 단계적으로 제거.
.env 50줄 → 5~10줄.

## 폐기 후보 (AI Native가 대체)

| 기존 | 대체 |
|---|---|
| IMP-035 `entry_block_utc_hour_start/end` | MarketContext.position_policy |
| IMP-061 `BE-R multiple` | LLMReviewResponse.params.new_sl |
| IMP-069 `reverse_exit_min_score` | LLMReviewResponse.action=FULL_EXIT |
| IMP-088 pyramiding 정적 R-trigger | LLMReviewResponse.action=ADD_PARTIAL |
| IMP-087 persona 정적 분류 | LLM이 EXTEND/DOWNGRADE_HORIZON으로 동적 전환 |
| Confirmation candle / Grade C 차단 | min_score_to_enter 동적화 |
| 60분 시간제한 / 1R 고정 트리거 | 전부 LLM 동적 |
| `correlation_guard` 정적 매트릭스 | rolling correlation + LLM 보정 (이미 부분 dynamic) |

## 단계적 제거 절차

1. 신규 토글 `CRYPTO_AI_NATIVE_ENABLED=1` 활성 시 → 기존 토글들 자동 무시 (코드 leftt, 비활성)
2. 1개월 운영 후 무사고 검증 → 기존 토글 코드 삭제
3. `.env.example` 새로 작성 (5~10줄)
4. README 갱신

## 검증

- AI Native 활성 1개월 무사고
- 회귀 PASS
- 누적 P&L baseline 이상 유지
