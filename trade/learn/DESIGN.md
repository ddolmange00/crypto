---
type: design
status: active
updated: 2026-07-12
component: learn
campaign: trade-rebuild Wave 4
basis: [whitepaper/07_learn.md(+정오표), flow_V2/07_learn/research.md, flow_V2/07_learn/plan.md]
---

# trade/learn — 살아있는 설계 (living map) — 최중검수 층(lookahead=S0)

> **이 폴더가 답하는 유일 질문:** "닫힌 체결에서 **오염 없는 net-R를 어떻게 회계하고, 그것을 누구에게(엔진·전략·셀) 귀속해, 어떤 prior·판정으로 되먹이나**?"
> 학습 오류 = 전 엔진 오염. 이론·판정 = 백서 07(+정오표) · flow_V2/07_learn/{research,plan,result}.md.

## 데이터 흐름

```
trade_log.json (원장 — 단일 락 _LOG_LOCK[L-A], opener/close append + entry_trade_style·entry_score 스탬프[M-E/E5])
 → position_reconstructor.reconstruct_positions (net-R SSOT — CLOSED만·leg별 cq·init_entry/init_sl 불변 기준)
   · venue 필터(ledger_venue — 학습=paper 고정) → fill-artifact 3축 가드(entry_stale·external_close·fill_divergence)
   · CleanPosition: r_multiple_net·source_engine·entry_trade_style(승격 오귀속 제거[L-C])·entry_score carry
 → 소비자: engine_health(keying=source_engine or signal[L-D] → win_prior p̂ raw) · data_rollup(by_strategy 축)
   · attribution(2-pass EXACT+FUZZY, 인과창 −2.0s~900s) · confidence_calibration · suppression_report[L-G]
 → 되먹임(trade/learn/feedback/): self_evolution(WFA purge+24h embargo) → weapon_weights_store → scan 소비
 → 판정(관측 전용): trials_ledger + suppression_report(DSR 1차·유효 N=ρ̂ 할인 + FDR 상보 — 자동 OFF 미배선)
```

- **LLM 관리 실행기(orchestrator·action_executor 등 14모듈) = engine/learn/ai_native 잔류** — 주문 경로 인접(관리 루프 소속), 학습 되먹임 아님.
- entry_decision_codec: 미등록 short-key 충돌 = raw: 이스케이프·iter per-line 격리[L-E]. sl_basis 귀속 = entry_floor/stop_floor 분리(구 'floor'=하위호환)[L-E].

## lookahead 방어 6지점 (전수 — 신규 표면 도입 금지)

attribution 인과창(−2.0s/900s, calibration 상수 공유) · WFA purge/embargo(oos=cut+24h) · shadow running-mark만 · p_win TTL 300s(과거 실현) · rollup final-close 배정 · reconstructor init 기준 불변.

## 정직 기록 (반증·판정 — load-bearing 금지분)

- **R3 γ=0.99/일 기각(§C-2)**: γ는 상수가 아니라 변화율 함수(γ=1−√(B_T/T)) — L(정상구간) 실측 전 감쇠 배선 금지. 현행 = hard cutoff 창(감쇠 아님) 유지.
- **suppression 임계 = 관측 전용**: DSR 근사(per-trade R Sharpe, annualization 없음)·유효 N(ρ̂ prior 0.8 지배 — 126→8 공격적 할인 caveat)·소표본(n 30~300) 실증 부재 — 자동 OFF 배선은 페이퍼 성적 축적 후 별도 판정.
- **keying 정합의 한계(L-D)**: 회수 = stamped 41건만, orphan 95건(source_engine 미보존 레거시)은 signal 폴백 잔존(미조회·무해 — suppression 리포트에선 'ZoneScenario' suppress 후보로 표기됨이 정합). 6월 direct(−EV era)와 7월 scenario가 동일 키 pooling — staleness는 감쇠(위 R3) 후속.
- **계층 pooling = 하이브리드만(§C-1)**: full 계층 MLE 기각(최상위 그룹 소수 붕괴) — SHRINK_K credibility 틀 유지, 확장은 by_strategy 중간 레벨 + positive-part 클립.
- **floor 라벨 소급 분리 불가**: 기존 'floor' 37건 영구 ambiguous(신규부터 2라벨).

## 잔여 게이트

| 항목 | 상태 | 해제 조건 |
|---|---|---|
| entry_trade_style/entry_score **읽기 소비 확장**(dashboard by_style·calibrate 재측정) | 데이터 축적 중 | 표시층 정합(review_optional) + n 축적 |
| 감쇠 γ 배선 | 기각(원리 확정) | L(정상구간) 실측 캘리브레이션 |
| suppression 자동 OFF | 관측 전용 | 페이퍼 성적 축적 + 대표님 판정 |
| bandit 온라인 가중(백서 신규①) | 명시 제외 | 알파팩토리 국면 재판정 |
| weighted_aggregator 홈 재고(scan hot-path 소비) | §3-J 노트 | Wave 5 소유권 정리 |
| partial-close row 라벨 full-qty(§B ⑥ — 학습 무오염, 표시만) | S3 | 표시층 정합 배치 |
| get_stats_by_engine=gross 반환 함정 | 주석 lock | 소비자 신설 시 net 강제 |
