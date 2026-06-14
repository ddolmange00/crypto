# S급 적응형 트레이딩 에이전트 — 청사진 (북극성 SSOT)

> 대표님 비전(2026-06-14): "신호 찾는 봇"이 아니라 **시장 지도를 그리고, 미래 경로를 예측하고, 좋은 구간에서 기다렸다가, 확인되면 진입하고, 틀리면 즉시 시나리오를 갈아엎는 적응형 에이전트.**
> 토대 = [[TF_STYLE_SR_REDESIGN]](per-TF 추세·S/R·스타일). 이 문서가 그 위 *시나리오·예측·행동·자기검증* 계층의 권위. 기존 TARGET_ARCHITECTURE 를 흡수·정밀화.
> ⚠️ 대부분 **씨앗 존재**(greenfield 아님) — 통합 + 갭 신설 + enforce. 0-A: 목표/임계는 정설(measured move)·구조·데이터-도출, 직관/외부 성공률 하드코딩 금지.

## S급 최종 루프
```
Market Map → Projection → Scenario Tree → Thesis → Action Policy
→ Wait Zone → Confirm → Adaptive Entry → Dynamic Management
→ Thesis Invalidation → Replay Learning   (→ Dashboard Brain 이 전부 반영)
```

## 10 컴포넌트 + 현재 씨앗 + 갭
1. **Market Map (시장 지도)** — 현재가 아닌 지형 전체: 큰/작은 S/R·청산 클러스터·볼륨노드·갭·이전 스윕·추세선/채널·패턴 목표가·변동성 확장구간. 씨앗: confluence_zone_map(S/R·vpvr)·liquidation_map(추정)·per-TF S/R(신규)·chart_patterns. 갭: 단일 통합 맵 산출.
2. **⭐ Projection Engine (미래 경로)** — 롱/숏 아닌: 여기까지 갈 확률·여기서 막힐 확률·뚫리면 다음목표·스윕 시 되돌림목표·실패 시 무효화가. 씨앗: scenario_probabilities(A_hold/B_sweep/C_break, study 실현율)·entry_quality room. 갭: 경로·목표 풍부화(확률형 경로 N개).
3. **Scenario Tree (분기 관리)** — A 거부{A1 즉시하락/A2 위꼬리스윕후하락/A3 거부실패돌파} · B 돌파{B1 리테스트성공/B2 페이크아웃/B3 과열추격} · C 지지재테스트{C1 반등/C2 스윕후반등/C3 붕괴}. 씨앗: scenario_probabilities(평면 A/B/C). 갭: 서브분기 트리 + 시장 따라 갱신.
4. **Thesis Engine (진입 논리)** — 모든 주문은 Thesis(근거 문장 + 무효화 조건) 필수. 설명 안 되면 주문 금지. 씨앗: **ThesisBuilder(구축됨)**. 갭: 근거/무효화 문장화 완성.
5. **⭐ Action Policy (행동 정책)** — 항상 1개 상태: IGNORE/WATCH/WAIT_ZONE/READY/ENTER/MANAGE/EXIT. 대시보드가 "왜 대기/진입조건/무효화"를 보여줌(대표님 "뭘 기다리는지 모르겠다" 해소). 씨앗: _panel_action(*표시만*). 갭: 진짜 결정 상태머신.
6. **Adaptive Execution (적응형 실행)** — 1차(zone 도달+확인)·2차(예상 스윕 후 복귀)·취소(zone 전 구조변경)·추격금지(zone 지나치고 RR악화→WAIT_RETEST). born_pct 97% 추격 방지 핵심. 씨앗: scenario_queue(WATCH→APPROACH→1/2차)·over_extension(추격금지). 갭: retest/취소 분기.
7. **⭐ Polarity Flip Engine** — 저항 돌파→유지→리테스트 성공→**저항이 지지로 전환** → 시나리오 자동갱신(104.2k 저항→지지·롱 리테스트 후보). 씨앗: **없음(확인된 갭)**. 갭: 신규.
8. **⭐ Trap Detector (페이크아웃)** — 돌파 후 거래량 실패·청산만 먹고 되돌림·스윕 후 빠른 복귀·돌파했는데 OI감소·follow-through 없음 → Breakout Quality Weak / Trap Risk High → 추격금지·반대 시나리오 준비. 씨앗: over_extension_gate·liquidity_trap_risk·breakout quality(부분). 갭: 명시적 trap 감지·출력.
9. **Thesis Invalidation Exit** — 가격 SL 전 *논리* 깨지면 청산. 허용=상위TF 지지이탈·MSS 반대전환·polarity flip 실패·스윕 thesis 실패·Tradeability 급락. 금지=1m 흔들림·RSI약화·작은 vol감소·5m 눌림. 씨앗: **position_thesis(#3a/#3b 구축)**. 갭: enforce + 허용조건 확장.
10. **Replay Learning (복기)** — 손익만 아니라: 예측경로 vs 실제경로·thesis·무효화·진입위치·기다린시간·놓친구간·조기청산·MFE/MAE 저장 + 질문(예측 틀렸나/진입 늦었나/zone 나빴나/청산 빨랐나/확률 과신?). 씨앗: cohort·reconstructor·feature_ic·daily_retro·would_thesis_exit. 갭: 예측-vs-실제 경로 복기.

**+ Dashboard Brain** — 위 전부를 반영(Market State·Main Scenario·Action·기다리는 구간·진입조건·무효화·다음 분기). 씨앗: observe_panel+ladder(구축). 갭: Action/Projection/분기 반영.

## 우선순위 (대표님 지정 혁신 코어 4)
**Projection Engine + Action Policy + Polarity Flip + Trap Detector** — 이 4개가 "생각하는 척"을 "진짜 경로 읽고 기다리는 봇"으로 바꿈.

## 빌드 순서 (의존성)
1. **토대 먼저** (TF_STYLE_SR_REDESIGN P0~): per-TF 추세·S/R·스타일 — Market Map·Projection 의 입력.
2. **Market Map 통합** (씨앗 통합) → **Projection Engine**(경로·목표) → **Scenario Tree**(서브분기) + **Polarity Flip** + **Trap Detector**.
3. **Action Policy 상태머신** → **Adaptive Execution**(retest/취소/추격금지).
4. **Thesis Invalidation enforce** → **Replay Learning** → **Dashboard Brain 반영**.
- 전 단계 codex_required 게이트(S0/S1=0). 봇 LIVE → 관측→cohort→enforce. 임계=데이터-도출(0-A).

## 진입 시스템 완성 로드맵 (2026-06-14 진단 — 4-에이전트 워크플로 w2lo4sut2)

> 진단 결론: **진입 구조는 다 깔렸고 키스톤(생각→주문 veto)은 배선+실차단 확인**. 비전 ①~⑥ DONE,
> ⑦ S-Tier 만 PARTIAL. 미완 본질 3가지 = (a) thesis veto 의 snapshot 약점, (b) 데이터 있는 게이트
> (반등·끝물·regime)가 observe 에 머묾, (c) S-Tier 예측층(Polarity Flip/Trap/Projection N-path) 미구현.
> 27단계 진입 파이프라인 맵·비전 대비표·결함목록 = task w2lo4sut2 output(전문). ⚠️ 포지션 관리(타임스톱/
> 트레일/partial/SL)는 진입 완성 후 검수(대표님 작업순서). enforce 게이트는 전부 forward cohort n≥30 +
> /codex-quant 후(0-A, 직관 임계 금지). 실거래 차단·kill_switch 는 thesis veto 후 최종게이트 불변.

| R | 작업 | 의존 | 위험 | 상태 |
|---|---|---|---|---|
| **R0** | ThesisBuilder snapshot 약점 차단 — 결손 시 un-validated 발화 skip(defer)+WARN. 키스톤이 결코 반쪽(D2만)으로 발주 안 함 | none | S2(행동 무변경, 라이브 mark⟹snap 불변상 ~unreachable) | ✅구현+회귀 5070 / ⏳Codex 게이트 대기 |
| R1 | reversal_entry_gate observe→enforce (반등 보존 정합, support_bounce_study 5y +0.315% 근거) | R0 | S1(추세전환 오탐→역추세롱) | 대기(cohort+codex) |
| R2 | over_extension_gate observe→enforce — **blanket 금지**(over_extension_enforce_refuted 반증), ext×flow 2-factor 또는 size_down 만 | R0 | S1+반증이력 | 대기(block-vs-pass cohort+quant) |
| R3 | regime_direction_soft(DEMOTE) forward 검증→done 승격 (롱차단 7149→0 해방 net-R 확정) | R1 | S1(키스톤, 코드무변경 관측) | 대기(cohort) |
| R4 | vol_of_vol_freeze_gate observe→enforce 평가 | R2 | S2 | 대기 |
| R5 | Projection Engine 확률형 N-path (현 평면 A/B/C 단일경로 → 서브분기 expected_net_R) | R3 | S2(과적합, reconstructor net-R SSOT) | 미착수 |
| R6 | **Polarity Flip Engine** (코드0) — 저항돌파→지지 자동전환 zone 갱신 | R5 | S2(신규모듈, /gpt-structure) | 미착수 |
| R7 | **Trap Detector** (코드0, 명시) — bull/bear trap·fakeout 감지 | R5 | S2(신규모듈) | 미착수 |
| R8 | D4 eligibility veto 승격 (현 observe defer) — fade −EV 격리·+EV 포켓 보존, blanket 금지 | R0 | S1 | 대기 |
| R9 | Replay Learning 경로-vs-실제 비교 루프 (learning_loop §6) | R5 | S1+learning(lookahead 엄격) | 미착수 |

진입측 결함(진단): S1×1=scenario revert churn(설계상 correct, TTL 문서화 권장) / S2=snapshot 약점(R0 처리)·stop_floor sl_basis 문자열 결합 취약·D4 defer / S3=regime 이중평가(목적상이, 모순아님).

## 미룸/연구중
- 연속 horizon화(TF_STYLE §7) = 별도 연구. 진행중 워크플로: scenario-prediction-research(패턴목표·역할전환·경우의수) → 본 §2·3·7·8 설계 채움. Codex 토대-검증 → §토대.
