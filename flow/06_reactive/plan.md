---
type: design
status: active
updated: 2026-07-05
component: reactive
tags: [crypto, reactive, plan]
---

# 06_reactive — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).

## 개편 슬라이스
1. **reactive 경로 정식화** — WS 다근거 트리거 → `execute_signal` 즉시 진입 경로를 flow 문서에 정식 서술(현재 뼈대 미표현). Tier1 3신호 + multi_tf scalp/day의 공통 계약을 명문화. 원본 상세(TF별 S/R 차등·style-aware 게이트 분류표 등 미흡수분)는 git `e67614a^:flow/decide/signal/{STYLE_SEPARATION_DESIGN,TF_STYLE_SR_REDESIGN}.md` 에서 이 슬라이스 착수 시 흡수한다(P0-1b lock).
2. **다근거 게이트 명문화** — 단일근거 발화 방지 규율(볼밴 스퀴즈 + 청산맵 + 뉴스 동시 정렬)을 dispatcher/신호 계약으로 고정. 현재 개별 신호 임계로 흩어진 것을 수렴.
3. **born_pct 되돌림 강제 해제** — 반응형은 급변 순간 진입이라 스윙 계획형의 born_pct 되돌림 대기를 강제하지 않는다(신호 좌표 존중). 되돌림 강제는 05_scenario에만 잔존.
4. **빈도제한·타이트 SL 규율 잠금** — `tier1_dispatcher` 쿨다운(300s)·우선순위(liquidation>obi>funding)·타이트 SL(R:R 2.0)을 회귀가드로 고정(FOMO 재발 방지).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
> ⚠️ **흡수 소스 빈약**(마스터맵 명시): reactive는 기존 flow 대응 폴더(decide/thesis)가 얇아 대부분 신규 서술이다.
- `flow/STYLE_SEPARATION_DESIGN.md`(단타/스윙 게이트 분리·아카이브 git `e67614a^:flow/decide/signal/STYLE_SEPARATION_DESIGN.md`) — "스캘핑=초~분, style=엔진 소유" 원칙만 distill. 상세 스타일 소유권은 05·06·07 3분할(마스터맵 §3).
- `flow/TF_STYLE_SR_REDESIGN.md`(TF/스타일/S-R·아카이브 git `e67614a^:flow/decide/signal/TF_STYLE_SR_REDESIGN.md`) — "진입 TF-blind 병합 S/R + scalp 고정 = TF 미스매치(조기청산 뿌리)" 교훈 → 반응형은 신호 TF 좌표 존중.
- [[project_open_path_trade_style_scalp]] — swing 신호도 진입 시 scalp 60min time-stop 부여 이력(reactive style 소유권 정합 근거).

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지** — 반응형을 별도 컴포넌트로 분리한 결정이 정당(계획형 born_pct 대기와 즉발은 다른 계약). 기존 4슬라이스 유효.
- **⚠️ 정식화 슬라이스 1에 확정 항목 추가**: 실구현 감사는 "WS 2경로(kline-consumer·fast-path)는 enqueue-only 로 시나리오 큐 합류"를 실증했고, structure.md 는 "tier1_dispatcher→Executor.execute_signal 직행(큐 미경유)"을 서술 — **두 서술이 가리키는 경로가 같은지 실코드 file:line 으로 확정**(tier1 직행 경로의 현행 여부·게이트 통과 지점 명시). 어느 쪽이든 발주는 executor→risk_engine 단일 수렴이라 안전 불변식은 무영향, 다만 문서 정합은 lock 필요(§3-J 애매 방치 금지).
- **배정**: F10 funnel 상류 계측(P5-4)이 reactive 경로 진단 사각도 해소. 07 슬라이스 5(반응형 게이트/사이징 정식 배선)와 계약 공동 소유.
- **모델 티어**: 경로 확정 probe = Opus · 정식화 문서 = Opus.
