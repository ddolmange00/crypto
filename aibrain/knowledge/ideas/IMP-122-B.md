---
imp: IMP-122-B
title: Analytics Script Link Journal 우선 매칭 (IMP-122 짝)
status: done
phase: unassigned
impact: critical
tags: []
source: REGISTRY.md
depends_on: [[IMP-122]]
created: 2026-06-06
updated: 2026-06-06
---

# Analytics Script Link Journal 우선 매칭

IMP-122 가 link journal 인프라 만들었지만 `llm_entry_param_analytics.py` 가 여전히 시간 윈도우 매칭만 사용 → link 데이터 미활용. 해결: `load_links_index(path)` 가 links journal 을 `{(decision_ts, symbol): trade_id}` dict 로 로드, `match_applied_entry()` 가 link 우선 lookup(매칭→`linked_*_position` reason), 미링크 시 시간 윈도우 fallback. link 있지만 trade row 없음→`linked_trade_id_not_found`. CLI 신규 `--links-journal`. 신규 5 단위테스트. 회귀 0(전체 2156 PASS). conftest 에 `_disable_be_fee_aware_in_tests` autouse 추가. `.env` 활성화: IMP-118/119/121/123/087 모두 ON, 봇 재시작 PID 56467. 코드 완료(2026-05-26).

> 상세: pipeline/improvements/REGISTRY.md (IMP-122-B)
