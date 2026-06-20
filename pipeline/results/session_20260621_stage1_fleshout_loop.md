# Session — Stage 1 살붙이기 자율 루프 (이론적 완성)

> 2026-06-21 /loop 자율 루프(대표님 완전 자율권: 도구/에이전트 자율설치 + 웹서치+박사검수 + 매매흐름/파일흐름 재설계 + 이론완성까지 무개입).
> 5컴포넌트 점검(audit) → 보완 백로그(P1~P6) → 백로그 우선순위 자율 구현. 게이트(실거래/정책급/enforce 데이터)만 멈춤.

## Priority Snapshot
- ✅ **점검 완료**: 5컴포넌트 audit → 백로그. 본질 = 신규 primitive 아니라 "연결·라벨→분기·죽은코드 종결".
- ✅ **연결/기능추가/정리 커밋** (아래 slice-tree). 매 슬라이스 full 회귀 EXIT=0.
- ➡️ **다음**: ⑤ carry chain(P2 종가/P3 CVD) observe → 그 후 enforce(S4/S5)=게이트.

```
Stage 1 살붙이기 루프 — 배치 1~2
검증: 매 슬라이스 pytest 전체 EXIT=0 · safety_invariant/prompt_drift PASS

├─ P2  ② √N_eff 합의(boost_v2) entry_decision carry ─────────── ✅ 85254cc (observe·byte-identical)
├─ P1  ⑤ scenario별 무효화 reason 세분 + 라우팅 A→A′ 설계 ──── ✅ ed91c1c (predicate 불변·archetype 라벨)
├─ P4  ④ named-scenario 불요확정(MR로) + 죽은주석 제거 ──────── ✅ 27b01b5 (import=re-export 계약 유지)
├─ P5  ③ grade_zones offline-only 명문화 ────────────────────── ✅ 27b01b5 (라이브 미연결=의도)
├─ P6  stale 주석 정정(fee_edge default·entry_evidence·SR경로) ─ ✅ 27b01b5 (fee_edge OFF→ON 오독수정)
├─ ⑤-P2  종가 사이드카(intrabar wick 제거, S4 선결) ─────────── ✅ c03349b (observe·Codex front-load S0/S1=0)
├─ ⑤-P3  CVD manage-time 배선 ───────────────────────────────── 🔵 다음 (carry-gap: divergence≠CVD)
└─ enforce(S4/S5)·②A 실교체·AUC ───────────────────────────── ⛔ Stage 2(데이터·SL 게이트)
```

## 핵심 발견(루프 중)
- **W3 entry_params**: B5 fire 경로서 architecturally dead → 링크=오귀속(S1) → 미배선 유지(Codex front-load가 적발, revert). 부활=설계결정.
- **P4 import**: audit가 "죽은 import"로 판정했으나 **re-export 계약**(test_scenario_contract_boundary)이라 제거 시 회귀 → full 회귀가 잡음 → 복원+주석. (audit grep이 re-export 소비 놓침 — 검증의 가치.)
- **P3 market_state(①)**: 단순 carry 불가(confluence 리포트가 bot_scan 미보유) → "리포트 1회계산+thread"(중복계산 캐싱과 묶음) 재설계 필요 = 별 슬라이스.
- **⑤-P2 종가확인(c03349b)**: 배선맵 워크플로 → 5사이트 구현. closed_close=15m 마감봉(drop_forming default ON), `_monitor_snaps` 재사용(fetch 0), default None=하위호환(mark 폴백 byte-identical). 발화율은 *바뀜*(wick 제거, byte-identical 아님) = 의도된 observe 정밀화. Codex front-load(일몰 전): invalidated_by_scenario 반환=journal+logger 전용, 실청산 L812+ mark 기준 별도 → observe-safe 확정. S4 enforce 선결 충족.

## 검증 정책(루프)
- record-only/byte-identical/비런타임(주석) = Codex 생략(낭비 차단). codex_required(order-path/risk/SL/learning enforce) = Codex/deep-review 필수.
- 매 슬라이스 full 회귀 EXIT=0 + safety_invariant. 도구/에이전트 자율설치 = 8범주 vet 유지(위험시 reject).

## 게이트(대표님/Stage 2)
- ⑤ S4(무효화 청산)·S5(구조 SL): codex_required 최고위험 → 대표님+Codex(S4 선결=P2 종가확인).
- ② A 실교체(count-ladder→√N_eff): AUC>0.55=Stage 2.
- W3 entry_params 부활: 설계결정(기본 은퇴).
- 임계·AUC·net-R 전부 봇ON cohort 후(이론완성 다음).
