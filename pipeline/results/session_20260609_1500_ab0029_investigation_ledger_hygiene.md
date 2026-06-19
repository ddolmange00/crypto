# Session Result — AB-0029 조사(오진 규명) + mistake_ledger 학습 위생 수정 (2026-06-09)

> 주인님 "AB-0029 엔진 다양성" 트랙 → 다중에이전트 조사 + Codex 적대검증 결과 **핸드오프 프레이밍이
> 오진**으로 확정. 즉흥 구현 대신 조사부터 한 것이 오진 처방을 막음([[feedback_trading_algo_vetting]]).
> 조사가 발견한 측정 오염(#1 ledger fake-win)을 먼저 수정. 실거래 차단·observe 불변.

## 0. 한 줄 요약
ledger `Breakdown|down_trend|SHORT|rvol=lo` 손실(n=13 meanR-0.199)의 진짜 원인은 **추세정렬 부재(오진)
가 아니라 capitulation/거래량 확인의 구조적 부재**. 표본 부족(n=13/3일·date-confound)으로 enforce 불가
→ observe 누적. 조사 중 발견한 **ledger fake-win 오염(#1)을 수정**(45→44행, mid 버킷 +0.071→-0.395 교정).

## 1. AB-0029 조사 — 다중에이전트 + Codex (코드변경 0)
**방법**: 4 병렬 researcher(데이터정합·엔진근본·게이트인벤토리·선행연구) workflow `ws5bsuc23` + lead
독립 정독(breakdown_signal.py) + Codex 적대검증(thread 019eaad0).

**진단 (Codex CONFIRMED)**:
- **핸드오프 "추세정렬 진입" = 오진**: 손실 13/13 전부 `trend_misaligned=false`(1h trend_1h=bearish=이미
  추세정렬). 추세정렬 게이트는 **0건 차단**. (단 trendmis는 1h 축약 필드 — Codex caveat)
- **진짜 근본원인 = capitulation/거래량 확인의 구조적 부재**: breakdown_signal.py:137(트리거 close<EMA20
  완화, prev.low 이탈 제거)·:158-161(거래량 게이트가 strong_buy 만 차단)·reversal_candle.py:208-221
  (저거래량 데드캣을 healthy=True 채택). + 대상심볼(BTC/ETH/SOL/XRP/**BNB**, Codex 정정)이 btc/major_alt
  tier라 IMP-269 small_alt rvol floor 미적용=**커버리지 GAP**.
- **선행연구 3겹 정합(재유도 불필요)**: support_bounce_study(미붕괴 지지선 숏 -EV, 판별축=추세 아닌
  '접근의 성격')·feedback_short_edge_unproven(순수숏 5yr 백테 순손실, 보류)·breakdown funding gate(저빈도
  비근본). **ledger=새 현상 아니라 기존 결론 라이브 재확인.**
- pack join: 13건 exit_reason 이 HARD_SL_HIT 3(fakeout 반등 SL피격, 큰손실)+ TIME_STOP 다수(소액 bleed).

**처방 평결**:
- ❌ 신규 추세정렬 엔진(핸드오프 AB-0029 프레이밍) = 오진+short_edge_unproven 충돌.
- ❌ 광범위 rvol 게이트 즉시 enforce = 과적합(n=13/3일·date-confound +0.77/-1.20/-2.16·비교군 붕괴).
- ✅ 유지: SR support-short capitulation enforce(이미 라이브).
- ✅ 권장: ①ledger fake-win 위생(완료) ②Breakdown 진입봉 rvol/capitulation **observe 라벨**(임계 미설정,
  측정용 — 미래 작업) ③ledger row 에 symbol/exit_reason 추가.
- **enforce 선결**: cohort n≥30 + exit_reason 분해 + Codex S0/S1=0 + down_trend 숏 net-R CI 0 제외.

## 2. #1 mistake_ledger 학습 위생 수정 (커밋 beec531 — 완료)
**문제**: ledger(자가발전 판단 패널)가 fill-artifact 로 오염. a17d0fed(entry_stale_fake_win, net+1.00)가
rvol=mid 버킷을 +0.071 로 부풀려 'rvol=lo 가 드라이버' 거짓 인상 생성(실증).

**수정 (Codex 검증 — 두 artifact 의미 분리)**:
- `entry_stale_fake_win`=가짜 이벤트(실제 진입→청산 아님) → occurrence 전량 제외.
- `external_close_estimate`=실제 청산·P&L 미검증 → occurrence 보존·net_r/outcome 만 제외(전량제외 시
  손실 ghost-drop 편중 survivorship 편향 방지 — Codex S2 반영).
- `_learning_artifact_kind(rec)` + record_occurrence 2-tier. per-artifact 정책 reconstructor 가드 상속(SSOT).
- `update_mistake_ledger.py --rebuild`(pack SSOT 재유도 atomic) → 라이브 청소 **45→44행**(a17d0fed 제거),
  mid 버킷 **+0.071→-0.3948**(음수 교정 — rvol 층화 신호 더 약해짐 = 더 정직).
- master rollback `CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=0`.

**검증**: ledger 테스트 16 + 전체 **4373 passed 0 fail**. Codex review+quant(high) **S0/S1=0**, accepted
S2 2건(과다제외 분리·rebuild atomicity) 해소. S2 defer(문서화): worst_bps 범위밖(pack 미직렬화)·rebuild
M5 동시실행 레이스(수동 op). consumer None-safety 확인. **Codex 재검증은 quota 소진(Jun 11 복구)으로
self-verify 보강** — 리팩터는 Codex 권고 직접 구현.

## 3. 다음 트랙 (재정렬)
- **신규 AB 권장** (AB-0029 갱신 아님 — AB-0029=무관한 엔진스위트): 「Breakdown 저거래량/capitulation
  진입품질 observe 라벨 + ledger row symbol/exit_reason 확장」. AB-0032 "반복실수→AB 제안"의 첫 실사례.
- 핸드오프 §0 "AB-0029 추세정렬 진입 게이트" 표현은 본 손실과 무관 → 정정(추세정렬 게이트는
  LongShortRatioExtreme|up_trend|trendmis=True 손실군의 별개 트랙).
- AB-0025 observe(뉴스 force-refresh)는 라이브 누적 중. exit-gate enforce 표본대기 계속.

## 4. 핵심 파일
- 조사: workflow `ws5bsuc23` 결과 + Codex thread 019eaad0 / engine/decide/signal/breakdown_signal.py
- 수정: engine/learn/review/mistake_ledger.py · scripts/update_mistake_ledger.py · tests/test_mistake_ledger.py
- 측정 SSOT: engine/learn/review/position_reconstructor.py(apply_fill_artifact_guard) · daily_retro_pack.py(B+ raw)
