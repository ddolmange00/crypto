# 2026-06-07 — default-OFF 금지 정책 + 검증 엔진 default ON (주인님 격노)

- item: "알고리즘 설계마다 자꾸 default OFF" 원인 규명 + 근본수정
- observed (지침 grep): **충돌 두 독트린**.
  - A(원흉): AGENTS.md §Candidate Evaluation + PHASE_STATUS Phase 4 — 신규 엔진=candidate, "default execution flags 바꾸지 마라", "백테/섀도 승격 전 OFF". → 에이전트가 신규 엔진을 _CRYPTO_*_ENABLED default OFF로 박음.
  - B(무시됨): CLAUDE.md:217 + 메모리 verified_features_default_on — "신규 기능 켜고 관측해야 검증, default OFF 박기 금지(testnet=검증환경)".
  - 함정: A는 백테 승격 요구인데 백테는 스윙/고TF 전용(feedback_backtest_vs_testnet) → 저TF 엔진 영원히 OFF.
- decided (주인님): OFF는 *다른 결과 측정에 간섭하는 것의 효과분리(A/B)* 때만. 검증 구현 엔진/알고리즘 개별설계 OFF 금지. paper=시드없음 → 싹 켜서 데이터 수집.
- acted:
  - CHARTER ⛔⛔ "default-OFF 금지" 절대규칙(격노 명시) 추가. AGENTS §Candidate 독트린 폐기 표기. 
  - 검증 엔진 11종 code default OFF→ON: support_dip_long·vwap_band_reversion·naked_poc·basis_extreme_fade·crowd_fade·crowded_squeeze·donchian·keltner·session_range·alma·liquidity_gap.
  - 효과분리 대상(전역 임계 수정자) vol_state·funding_extreme_dynamic 은 그대로(정당 OFF).
  - conftest 격리 fixture(prod ON·test OFF, 기존 패턴) + 옛 default_off 단언 테스트 8종 갱신(default-ON + 명시-OFF 양쪽 검증).
- verified: 전체 회귀 **exit0/0 fail**. aibrain 검증기 OK.
- ⚠️ **봇 재시작 필요**: 런타임이 새 code default(ON) 반영하려면 재기동. KELTNER/CROWDED는 이미 .env=1.
- reflect: 자가점검 4 — ①추측? 지침 grep으로 충돌 실증. ②band-aid? 표면 ON 아닌 정책(CHARTER)+독트린(AGENTS) 근본수정. ③검증없는 완료? 회귀 green. ④APPROVAL? paper·검증엔진·미접촉. → YES 0건.
