# 2026-10-14 섀도우 전 코드 검수 — v62 매매 논리·세부 결함·보완 목록

> **후속(10-15 00시)**: 정민님 "권고대로 전부 승인" 뒤 수정·결정 반영 결과 = `session_20261014_pre_shadow_s1_fixes.md`(엔진 v63, STRATEGY D-75~D-85, BNB 매매 제외, 본 트리 병합, **빌드 전**). 아래 본문은 검수 당시(v62) 기준이다.

> 정민님 지시(2026-10-14): "코드적으로 봐. 더 수정할 게 있는지 보완하고 나서 섀도우 켤 거야. 코드 미완성인데 켤 이유 없다. 논리나 디테일한 부분 개선할 거 없는지 지금까지 상황에서 봐."
>
> **대상** = 섀도우에 올라갈 최신 코드 `C:/pt/wt_hier`(브랜치 v3/v61-pipeline, 커밋 6c01e557, 엔진 v62). 비교 기준 = 배포본 v59(4ca982bd). v59→v62 Rust 변경 = 220파일 +12,987/−650줄.
> **방법** ① v60 11일 재생 산출물(`C:/pt/hier_ab/bt/r6_v60_full.json`, 2026-08-20~31 CORE5)을 레이크 1분봉과 대조한 작동 분해. 성과 판정이 아니라 "무엇이 어떤 방식으로 돈을 잃게 했나"의 진단이다(11일은 성과 근거가 아님, I-14). ② v59→v62 변경분을 네 구간으로 나눠 읽기 전용 에이전트가 판독하고 lead가 핵심 주장을 원문으로 재확인. ③ lead 직접 판독.
> **하지 않은 것**: cargo·pytest·재생·상주 기동·코드 수정 0건. 승인 게이트(브리핑 → 정민님 OK → 실행)에 따라 수정은 이 문서의 계획으로만 제안한다.
>
> 표기: `read` = 코드를 직접 열어 확인 · `inferred` = 코드 추론(실행 미확인) · ★ = lead가 원문으로 재확인한 에이전트 주장.

---

## §0. 결론 먼저

**v62를 지금 그대로 섀도우에 올리면 안 된다.** 이유는 셋이다.

1. **진입 자리 자체를 잃는 결함이 있다.** 레벨 두 번째 테스트(E-2), 극성 전환 리테스트(E-3), 보조 구간 확인 진입(G-1)이 코드 경로상 거래되지 않는다. 프로 트레이더가 가장 많이 쓰는 자리들이다.
2. **한 번 걸리면 심볼이 런 끝까지 멈추는 결함이 있다(M-1·E-1).** v60 재생에서 실제로 일어났다: SOL이 08-27 00:12 UTC부터 재생 끝까지 5,748분(약 4일) 동결.
3. **섀도우가 판정하는 대상이 의도와 다르다.** 실제 위험이 명목의 8분의 1이고(§1-1), 추세 초입에서 맞는 방향이 더 작게 실리며(L-7·S-5·E-5), 라이브 손절 비용이 재생보다 낙관적이다(M-5). 이 상태의 섀도우 결과로는 전략을 판정할 수 없다.

| 분류 | 건수 | 내용 |
|---|---|---|
| 정책 변경 없이 고칠 결함 S1 | 6 | M-1(=E-1) 반대 재고 동결 · E-2 재접촉 카드 진입 불가 · E-3 전환 리테스트 소멸 · G-1 보조 구간 확인 진입 소실 · L-3 관리 BLUE_SKY · M-2 논지 프레임 필터(후보, 빈도 측정 필요) |
| 정책 변경 없이 고칠 결함 S2 | 15 | §2 표의 S2 행(S-2 재채점, M-5 라이브 슬립, M-6 NEAR_REJECT 가격, E-4 D-58 순서, E-6 수량 래칫, E-7 금지 해제, L-4, G-3~G-5, M-3, M-4, M-7, S-3, S-7) |
| 정민님 결정이 필요한 논리 문제 | 8 | D-1 추세 편향 폴백 · D-2 위험 적재(겹감액) · D-3 점수 기준확률 · D-4 역추세 두 번째 조건 · D-5 BNB · D-6 TTL 시간 청산(R8) · D-7 D-48 폭 상한과 blocking · D-8 증거금 한도·배분 키 (§3) |
| 운영·측정 | 5 | 매시 정각 1분봉 지연 · 원장 1GB 회전 · 3.1년 재생 미실행 · 상주 부수 프로세스 · v62 기본값 커널 통합 시험 공백 (§3-3) |

**하지 말아야 할 것도 확인됐다.** 손절 여유를 넓히는 것(§1-2, 손절의 79%가 방향 오류), 진입을 시장가로 바꾸는 것(§1-3, 차이 없음)은 근거가 없다.

---

## §1. v60 재생 작동 분해 — 실제로 무엇이 돈을 잃게 했나

v60과 v62는 다르다(v61에서 승자 과소 적재·역추세 분류·one-way 등을 고쳤다). 그래서 아래는 v62에서도 남는 **구조**와, v61 수정이 실제로 효과를 내는지 v62 재생에서 잴 **기준선**으로만 쓴다.

### 1-1. 실제로 담긴 위험이 명목의 8분의 1이다

| 구분(순위·정렬) | 캠페인 | 계획 R0(자본 대비, 중앙값) | 체결 기준 실제 위험(자본 대비, 중앙값) | 최대 |
|---|---|---|---|---|
| PRIMARY · WITH | 4 | 1.227% | 0.181% | 0.647% |
| PRIMARY · NEUTRAL | 16 | 0.683% | 0.092% | 0.427% |
| SECONDARY · WITH | 16 | 0.696% | 0.213% | 0.338% |
| SECONDARY · NEUTRAL | 25 | 0.479% | 0.127% | 0.230% |
| SECONDARY · AGAINST | 8 | 0.340% | 0.099% | 0.131% |
| **전체** | **69** | — | **0.131%** (p75 0.209%) | 0.647% |

실제 위험 = Σ(체결 수량 × |체결가 − 첫 비상선 E|). 명목 `risk.r_fraction` = 1%다.

원인은 감액이 곱으로 쌓이는 구조다(코드 `read`).

| 감액 | 값 | 위치 |
|---|---|---|
| 정렬 배수 m_align | NEUTRAL 0.7 · AGAINST 0.5 | `cards/policy.rs` gate_thresholds · `entry/approve.rs` |
| 순위 배수 m_rank | SECONDARY 0.7 | `crypto-campaign/src/sizing/mod.rs` |
| **SECONDARY의 SCOUT 생략** | SCOUT 40% 미사용, 다른 단계로 재배분 없음 | `crypto-scenario/src/intent.rs:348` `SecondaryNoScout` · `entry/sizing.rs:313~333` 이월 `None => Money(0)` |
| 단계 미체결 | 단계별 체결률: SCOUT 16/78(21%) · CONFIRMATION 53/111(48%) · CONVICTION 6/18(33%) | 재생 order_trace |
| 점수 등급(v60) | 하 ×0.5 | `score.rs` |

v60 재생에서 순위는 SECONDARY가 69개 중 49개였다. SECONDARY·NEUTRAL 카드의 첫 체결 위험은 1% × 0.7 × 0.7 × 0.35 ≈ 0.17%가 상한이고, 실측 0.127%와 맞는다. 일 10% 목표(I-1)는 1% 위험에서 하루 10R이 필요한데, 실제 위험이 0.13%면 같은 목표에 하루 약 75R이 필요하다. PRINCIPLES §2-1("겹겹의 감액 곱수·기본값 축소를 기본으로 두지 않는다, 감액은 측정된 근거가 있을 때만")과 정면으로 충돌한다.

v61이 고친 범위와 남은 범위:

| v61/v62 수정 | 고치는 것 | 고치지 못하는 것 |
|---|---|---|
| D-57 ① SCOUT 미체결 예산 → CONFIRMATION 1회 이월 | TRIGGERED로 **취소된** SCOUT 다리의 미체결분 | SCOUT를 **게시하지 않은** 카드(SECONDARY 전부, SCOUT 미발화 PRIMARY) |
| D-73 역추세 확인 진입 | CounterTrend 카드는 CONFIRMATION에 SCOUT 몫 추가 | 역추세가 아닌 SECONDARY |
| D-63 점수 등급 ×0.5~×3 | 좋은 자리 증액 | 정렬·순위·SECONDARY 생략 감액은 그대로 곱해짐 |

### 1-2. 손절 위치는 대체로 맞았고, 틀린 것은 방향이다

손실로 끝난 비상선 손절 47건을 손절 시점 뒤 24시간 1분봉으로 추적했다. "+1R 선도달" = 손절 뒤 가격이 원래 진입가 + 1R(진입 방향)에, 손절선 너머 1R보다 먼저 닿은 경우다.

| 카드 TF | 손절 | 손절 뒤 +1R 선도달(노이즈 손절) | 손절선 너머 1R 선도달(방향 오류) |
|---|---|---|---|
| M15 | 31 | 8 | 23 |
| H1 | 12 | 2 | 10 |
| H4 | 4 | 0 | 4 |
| **합계** | **47** | **10 (21%)** | **37 (79%)** |

손절 거리(첫 체결가 ~ 첫 E): M15 카드 중앙값 1.05 × ATR15(= 0.52 × ATR1H, 0.58%), H1 1.05 × ATR1H(1.10%), H4 1.43 × ATR1H(1.95%).

**판단**: 비상선 여유(D-44 0.1·A_pin)를 넓히는 것은 근거가 없다. 손절의 4분의 3 이상은 방향이 틀린 진입이었다. 같은 11일 BTC는 71.3k → 80.8k(+13%)였는데 종료 66건 중 55건이 숏이었다.

### 1-3. 지정가 대기 진입의 역선택은 이 표본에서 결정적이지 않다

| 단계 | 집합 | 표본 | +1R 선도달 | E 선도달 | 승 비율 |
|---|---|---|---|---|---|
| CONFIRMATION | 실제 체결분(지정가 기준) | 42 | 21 | 21 | 0.50 |
| CONFIRMATION | 실제 체결분을 게시 직후 시장가로 들어갔다면 | 42 | 13 | 29 | 0.31 |
| CONFIRMATION | 놓친 주문을 게시 직후 시장가로 들어갔다면 | 56 | 26 | 21 | 0.55 |
| SCOUT | 실제 체결분 | 9 | 5 | 4 | 0.56 |
| SCOUT | 놓친 주문을 시장가로 | 42 | 22 | 20 | 0.52 |

R = |진입가 − E|, 시장가 가정의 추가 수수료는 0.025~0.05R. 지정가는 체결된 거래의 가격을 크게 개선했고(0.31 → 0.50), 놓친 주문을 시장가로 잡았어도 0.55로 차이가 작다. **진입 방식을 taker로 바꾸는 근거는 없다.** D-57 ②(확인 단계를 최우선 호가에 매분 재페그)가 체결률을 올리는지와 체결분 승률을 떨어뜨리는지는 v62 재생에서 같은 표로 잰다.

### 1-4. 불타기·목표 도달이 거의 없다

| 항목 | v60 11일 |
|---|---|
| PYRAMID 적격 평가 | 6회(① T ACCEPT 2 · ② 눌림 재개 4), 전부 거절(RoomFail 포함) |
| PYRAMID 체결 | 0 |
| 청산 사유 | 비상선 54 · T1_REJECT_RUNNER 6(전승) · TACTICAL_TP 3 · STRUCTURE_STOP 2 · T1_BREAK_FAIL 1 |

목표까지 가는 캠페인 자체가 적어서 불타기 평가가 드물다. 그런데 평가가 되더라도 구조적으로 막히는 경로가 있다(§2 L-3).

### 1-5. BNB는 상주에서 지도가 한 번도 만들어지지 않았다

v59 실가동 원장(10-06 seed ~ 10-13) 심볼별 행: MapRevision BTC·ETH·SOL·XRP 각 228, BNB 0. LevelEvent BTC 641 · ETH 516 · SOL 608 · XRP 648, BNB 0. 원인은 §2 L-1.

### 1-6. 실가동에서 매시 정각마다 1분봉이 약 1분 늦게 들어온다

v59 상주의 실시간 구간(10-12 20:25 ~ 10-13 22:38 KST, 약 26시간) 원장 `CapabilityDegraded OHLCV_1M MISSING`:

| 심볼 | 결손 기록 |
|---|---|
| BTC | 14 |
| ETH | 16 |
| SOL | 19 |
| XRP | 25 |
| BNB | 31 |

- 105건 중 76건이 정각 직후 :01분에 몰려 있고, 26개 시간 전부에서 발생했다. 결손 지속 중앙값 56.8초, 최대 116초.
- 체크포인트(:23분 기록)와는 시각이 겹치지 않는다. 원인은 미확정이고, 정각에 도는 작업(Tape 시간 세그먼트 봉인·롤업, 로그의 `P3 Tape seal refused: P0Pressure`)과의 경합이 후보다.
- 영향(코드 `read`): 늦게 온 봉은 다음 분 단계에서 순서대로 적용되므로 트리거 계열이 지워지지는 않는다(`kernel/symbol.rs:549~551`). 대신 늦은 봉이 있는 분은 신규 진입 0(D-49·T93)이고 관리의 DATA_GAP 판정이 생겨, 매시 1~2분이 진입 불가가 된다.

### 1-7. 라이브 보조 데이터 축이 비어 있다

v59 상주 readmodel `interpretation` 축 최신 세대: 거시 레짐·서프라이즈·심리·스테이블코인·COT·OI 합산·거래소 간 축 45행 중 43행이 `MISSING`(사유 `NATIVE_READING_DISABLED_OR_MISSING_AT_ASSESSMENT` 40건 등). v62 점수 층의 OI·펀딩·포지셔닝·CVD는 상주가 5분·10초·1분 주기로 직접 받아 tail에 넣으므로 영향이 없지만(관리 담당 확인), DVOL은 라이브 갱신 경로가 없어(`entry/external.rs` 모듈 문서) 상주에서는 D-64 HighVol의 DVOL 조건이 늘 꺼진다(⚠-11).

---

## §2. 코드 결함과 논리 문제

### 2-1. lead 직접 확인

| ID | 심각도 | 내용 | 위치 | 확인 |
|---|---|---|---|---|
| L-1 | S1(정책 결정) | **BNB는 현재 잠금 아래에서 2027-03 말까지 매매 불가, 그 뒤 1년은 MAJOR 패키지도 불가.** 상주 설정이 BNB 이력을 2026-03-28부터만 읽는다. 그 이전 BNB 무기한 선물 전 구간(2019-09-08~2026-03-28)이 historical FINAL 검증 셀로 잠겨 있기 때문이다(`config/v3/holdout_ledger.jsonl` 32행 `HF1-PERP-BNB`, D-35). 지도는 일봉 365개 미만이면 `D1HistoryShort`로 NOT_READY이고(`blocking.rs:85~95`), 월봉 24개 미만이면 모든 구간 등급을 MINOR로 내린다(`blocking.rs:405` `apply_mo1_degradation`). 결과: ~2027-03-28 지도 없음 → ~2028-03-28 전부 MINOR라 `create_when grade = MAJOR`인 MAJOR_* 패키지는 BNB 카드 0, 등급 무관 SHORT_*·IND_PULLBACK만 가능. 선택지(정민님 결정, 되돌릴 수 없는 결정 포함): ⓐ 잠금 유지·BNB 제외 명시 ⓑ BNB만 최소 이력 완화(일봉 180·월봉 강등 예외 등, OBS-02 개정, 지도 품질 저하 감수) ⓒ BNB FINAL 셀을 포기(BURNED 처리)하고 전 이력으로 warm-up — D-42 이후 historical FINAL은 "선택 확인"으로 격하됐지만, 한 번 읽으면 그 셀은 다시 검증용으로 못 쓴다 | `config/v3/resident.toml:44` · `crypto-map/src/blocking.rs:85~95, 405` · `holdout_ledger.jsonl:32` | read + 원장 실측 |
| L-2 | S1(정책 결정) | **실제 위험이 명목의 8분의 1**(§1-1). SECONDARY는 SCOUT 생략 + 이월 0 + m_rank 0.7이 겹친다 | `intent.rs:348` · `entry/sizing.rs:313~333` | read + 재생 실측 |
| L-3 | S1(명세 위반) | **관리 단계 BLUE_SKY 미구현.** T를 돌파 수용(ACCEPT)한 뒤 그 너머에 blocking이 없으면 ① 재계획 요청을 만들지 않아 관리 목표가 이미 지나간 T에 남고(`changes.rs:174~176` `let Some(target) = target else { return Ok(None) }`), ② PYRAMID ① 적격 판정이 목표를 지나간 T로 대체해 목표 거리 ≤ 0 → 여지 게이트가 **항상** RoomFail이다(`advance.rs:323~325` `.map_or(target_zone(c), …)` + `risk_geometry.rs:325`). 명세 MGMT-04 "BLUE_SKY: 가상 목표(앵커 먼 경계 ± 직전 sTF 확정 레그 높이)에 TACTICAL, 러너는 k_trail"이 카드 생성(`targets.rs`)에만 있고 관리에는 없다. 가장 크게 먹어야 할 신고가·신저가 추세 구간에서 불타기·다음 익절 목표가 막힌다(I-11·I-12) | `crypto-runtime/src/kernel/campaign/manage/{changes.rs:174, advance.rs:321~331}` | read |
| L-4 | S2 | PYRAMID ① 적격의 여지 게이트를 **현재 mark**로 계산한다. 실제 주문가는 뒤집힌 구역 리테스트 띠 `min(best_bid, T.hi + 0.10·A_pin, p*)`이고 p*가 이미 주문가를 여지로 묶는다. ACCEPT 직후 mark는 리테스트 띠보다 위라 보상은 작고 위험은 크게 계산돼, 주문가 기준이면 통과할 불타기를 미리 거절한다 | `advance.rs:256~275` | read |
| L-5 | S3(계약 정리) | SC-CORE 단계표의 취소 조건 중 `StfRisk · PairTriggered · CloseAtOrBelowMid · BreakFailOrHeld · PyramidCondition`은 enum에만 있고 생산 지점이 없다(lead가 지난 보고에서 결함 후보로 적은 것). 경제적 영향은 작다: 돌파형 SCOUT는 가격이 mid로 가려면 리테스트 띠를 먼저 관통해 체결되고, 거부형 SCOUT는 5m 3봉 상자로 자연 만료되며, 짝 발화는 카드 무효 → `Ttl` 취소로 간접 처리된다(`effects/orders.rs:718~770`). 직접 배선 또는 enum·명세 정리 | `crypto-shadow/src/limit_policy.rs:59~76` | read |
| L-6 | 판단 근거 | 손절 여유 확대는 근거 없음(§1-2). 초기 E 0.1·A_pin(D-44)·추적 단계 0.25(D-62) 유지 | — | 재생 실측 |
| L-7 | S1(정책 결정) | **추세 전환 초기에 맞는 방향이 작게, 틀린 방향이 크게 실린다.** `compute_map_bias`는 일봉이 UP/DOWN이 아니면(TRANSITION·RANGE·UNKNOWN) 주봉 방향을 그대로 편향으로 쓴다(`crypto-map/src/alignment.rs:53~73`). 재생 창(2026-08-20~31) 근사 계산: 주봉 EMA20<EMA50(하락) · 일봉 EMA 상승 배열·상승 기울기(BTC 08-24부터, ETH·SOL 전 구간) · 4시간봉 상승. 일봉 구조(스윙 HH/HL, k=5) 확정이 늦어 일봉이 TRANSITION이면 편향 = 주봉 하락 → 롱 카드 AGAINST(m_align 0.5, room 1.2R, 러너 0, PROMOTE·PYRAMID 불가), 숏 카드 NEUTRAL(0.7), 출처 TRANSITION이라 rank 1행으로 전부 SECONDARY. 재생 실측 분포(숏 55/66, SECONDARY 49/69, 롱은 AGAINST·NEUTRAL)와 맞는다. v62의 D-59·D-73은 양쪽을 모두 역추세 확인 진입으로 보내지만 정렬 배수 차이(롱 0.5 대 숏 0.7)와 러너·불타기 금지는 롱에만 남는다. 가장 크게 먹어야 할 추세 초입에서 반대로 작동하는 구조다(I-12) | `alignment.rs:53~107` · `crypto-scenario/src/rank.rs:94~119` | read(규칙) + 근사(국면) |

### 2-2. 관리·보호·라이브 정합 (safety-auditor 판독, ★ = lead 원문 재확인)

| ID | 심각도 | 내용 | 위치 | 확인 |
|---|---|---|---|---|
| M-1 | **S1** | **반대 방향 재고가 생기면 그 심볼이 런 끝까지 동결된다.** 중재 규칙 5는 포지션 없는 반대 방향 카드 둘을 모두 허용하고 "첫 체결이 심볼을 점유한다"고 적었지만(`crypto-scenario/src/arbitrate.rs:17~18`), 첫 체결 때 반대쪽 **이미 걸린** 증가 주문을 취소하는 코드가 없다(대기 주문 취소 사유 `effects/orders.rs:718~770`에 반대 방향 검사 없음, 효과 게이트는 새 게시만 거부 `effect_gate.rs:302~304`). 반대쪽 사다리 다리·확인 주문이 나중에 체결되면 `record_opposite_holds`가 심볼을 `opposite_holds`에 넣고(`takeover.rs:160`) 양쪽 캠페인을 비상 청산하는데, **이 집합에서 빼는 코드가 저장소 어디에도 없다**(전 사용처가 조회·스냅샷). `has_terminal_source_pending`이 이 집합을 보므로(`state.rs:348`) 그 심볼의 신규 진입·PYRAMID·관리 평가가 런이 끝날 때까지(체크포인트에도 저장돼 재기동 뒤에도) 막힌다. **측정**: v60 재생 체결 기록에서 SOL이 2026-08-27 00:12 UTC에 숏 16.29개를 든 채 롱 단계 주문이 체결돼 양방향 재고가 됐고, 그 시각부터 재생 끝(08-31 00:00)까지가 정확히 5,748분으로 `TERMINAL_SOURCE_PENDING` 집계와 일치한다. SOL은 11일 중 마지막 4일 동안 매매가 멈췄다 | `arbitrate.rs:17~18` · `effects/orders.rs:718~770` · `takeover.rs:148~202` · `state.rs:342~358` | ★ read(해제 부재·취소 부재) + 재생 측정 |
| M-2 | S1 후보 | 관리 축 프레임이 핀된 논지 기하를 캠페인 기하와 비트 단위로 비교해 다르면 논지를 버린다(`package_axes.rs:143~156`). 논지를 핀하는 주 경로는 이 비교를 하지 않는다(`thesis.rs:210~211`). 게시 뒤·체결 전에 카드가 새 TOUCH로 재바인딩돼 기하가 달라지면, 그 캠페인은 끝날 때까지 필수 축이 Unknown → `package_unavailable` → CONFIRMATION·CONVICTION·PYRAMID·PROMOTE 0 | `manage/package_axes.rs:143~156` · `manage/thesis.rs:202~225` | ★ read(경로) · 빈도 미측정 |
| M-3 | S2 | `UnknownUnsupported` 1,687회의 정체: 체결 분부터 체결 뒤 첫 sTF 마감 직전까지 hard·soft·add 조건이 전부 Unknown이라 증가가 막힌다. 확인·확신·불타기 트리거가 모두 sTF 마감 사건이고 Unknown은 그 마감에서 끝나므로 실제 기회 손실은 작다(체결이 sTF 봉 마지막 1분일 때만 1봉 지연). 다만 "아직 관측 없음"을 UNKNOWN_UNSUPPORTED로 집계해 퍼널을 오염시킨다. 같은 표기 문제가 T TOUCH인데 TACTICAL 미체결인 정상 상황에도 있다(`matrix.rs:74`) | `management_axis_conditions.rs:116~139` · `manage/package.rs:244~251` | read · 영향 inferred |
| M-4 | S2 | 시나리오 변경(PROMOTE·REPLAN) 한 번이 거절되면 다음 변경이 성공할 때까지 매 step BUILD·PYRAMID가 막힌다(`changes.rs:284~296` 거절 기록, 해제는 `changes.rs:258` 성공 시만) | `manage/{changes,mod}.rs` · `entry/pyramid.rs:116~125` | read · 빈도 inferred |
| M-5 | S2 | **라이브와 재생의 손절·청산 슬리피지 모형이 다르다.** 라이브 현재가 경로의 보호 손절·체결가 청산은 1틱 슬리피지(`protection/eval.rs:215` `apply_adverse_slip(mark, tick, …, tick)`, `position_resume.rs:307~316`), 재생은 `exec.slip` = max(spread_p95, 0.5·ATR_1m)다. 라이브 체결가에는 5초 mark 샘플링의 관통 초과분이 따로 실리므로 실현 비용 차이는 측정해야 하지만, 모형 자체가 라이브 쪽을 낙관적으로 둔다. 판정을 섀도우에 맡기는 구조라 같은 슬립 모형으로 맞춰야 재생과 비교할 수 있다 | `crypto-shadow/src/protection/eval.rs:215` · `kernel/position_resume.rs:307~392` | ★ read |
| M-6 | S2 | T1_NEAR_REJECT 매도가가 늘 `종가 − 0.25·A_pin`이다(`best_opposite: None` 고정, `manage/input.rs:248`). 다음 1분봉 고가가 거의 확실히 그 위라 시장보다 0.25·A_pin 나쁜 가격에 maker로 기장된다. 실제 거래소라면 호가를 가로지르는 post-only라 거절·재가격된다. 라이브에는 bookTicker가 있는데 쓰지 않는다 | `manage/input.rs:248` · `crypto-campaign/src/manage/matrix.rs:155~170` · `kernel/protection.rs:273~343` | read |
| M-7 | S2 | 라이브 펀딩: 정산 관측이 +30초 폴링에 아직 없으면 +2분 유예 뒤 8h 대체값(0.01% 양쪽 지불)이 먼저 기장되고 늦게 온 관측은 다시 기장하지 않는다. 받아야 할 쪽도 지불로 기록될 수 있다(재생은 레이크 관측값) | `kernel/funding.rs:126~177` · `live/policy.rs:105~109, 258~270` | read(경합 구조) · 발생 빈도 미확인 |
| M-8 | 결정(D-52 충돌) | R8 SCOUT_UNCONFIRMED(카드 TTL 경과 + 미TRIGGERED + 재고 → 종가 EXIT)가 남아 있다. TTL은 카드 생성 시각부터 센다: MAJOR H1·H4 24봉, SHORT·IND M15 12봉(3시간)·H1 12봉, IND H4 12봉. 늦게 체결된 SCOUT는 체결 직후 시간 기준으로 청산될 수 있다. D-52 "청산은 무효화선·손절·목표·구조 사건과 비용 한도로만"과 충돌 | `book/lifecycle.rs:54~84` · `crypto-campaign/src/manage/rows.rs:271~282` | read |
| M-9 | S3 | D-62 ②(추적 단계 E_rt 여유 0.25)는 no-retreat 때문에 전환 직후에는 실현되지 않는다(새 후보가 기존보다 낮으면 E_rt 유지, 오류·래치 없음). TRAIL_STOP 분류는 롱·숏 모두 맞지만, S_close가 평단을 막 넘은 직후 손절은 체결가가 평단 아래여도 TRAIL_STOP이라 D-58 금지 목록을 우회한다 | `crypto-campaign/src/ratchet/mod.rs:191~271` · `kernel/protection.rs:529~545` | read |

**확인했고 문제없음(관리 담당)**: 체결 룩어헤드 없음(증가 주문은 `bar.open_time ≥ created_at`·`resting_since ≤ bar_open`, 청산은 다음 봉 시가, 새 E_rt는 다음 분 경계부터) · SL 후퇴 없음(CAS 이중 검사) · MGMT-02 롱·숏 미러 · 보호 체결 키 (campaign, stop_version) 중복 방지 · 상주가 OI·포지셔닝·펀딩(5분)·aggTrades(10초)·1분 klines(+8초)를 실제로 받아 점수용 tail에 넣음 · 펀딩 간격은 데이터에서 읽음(대체값만 8h 기준).

### 2-3. 지도·보조 구간·추세 (code-reviewer 판독, ★ = lead 원문 재확인)

| ID | 심각도 | 내용 | 위치 | 확인 |
|---|---|---|---|---|
| G-1 | **S1** | **보조 구간(D-70) 카드의 확인 진입이 사라진다.** 지표 선이 움직여 보조 구간 신원이 에피소드 중 바뀌면(선끼리 병합·분리, 구조 뷰와 겹쳐 탈락, 가까운 4개 밖으로 밀림, 00:00 UTC 당일·월요일 주간 VWAP 교체, 앵커드 VWAP 앵커 변경) 트랙이 `pending_expire`가 된다(`lsm/close.rs:72~79`). 보조 트랙은 재연결이 금지라(`continuity.rs:48~52`) 그 뒤 결과 전이가 나오는 마감에 `finish_result`가 곧바로 만료를 기록해(`lsm/work.rs:200~214`) [LEVEL_HELD, LEVEL_EXPIRE]가 함께 나오고, 카드북은 만료를 분기 사건보다 **먼저** 처리해(`book/lifecycle.rs:136~144`) 미체결 ARMED 카드를 EXPIRED로 만든다. HELD는 갈 곳이 없다. IND_PULLBACK이 SECONDARY면 SCOUT가 없어 HELD → CONFIRMATION이 유일한 진입이다 | `crypto-map/src/overlay.rs:182~203, 320~349, 395~402` · `lsm/continuity.rs:48~52` · `crypto-scenario/src/book/lifecycle.rs:136~144` | ★ read(처리 순서·재연결 금지) · 빈도 inferred |
| G-2 | S2 | **D-48 폭 상한이 D-45 스윙 군집을 쪼개 blocking이 사라진다.** 같은 종류 D1 피벗 둘이 한 뷰에 남으려면 간격이 0.5·A_s 이하여야 해서, 15m·1H 레인의 blocking은 사실상 W1 스윙이나 아주 촘촘한 D1 쌍뿐이다. 저항이 지지로 바뀐 극성 전환 구역(HIGH 아래 LOW)은 늘 두 뷰로 갈린다. 정책 주석이 스스로 인정한다("fewer views may block"). T1·T2·room이 더 먼 장애물·BLUE_SKY로 가고, A_s에 따라 1뷰↔2뷰가 깜빡인다 | `crypto-map/src/policy.rs:234~240` · `views.rs:604~638` · `blocking.rs:440~468` | ★ read(주석) · 밀도 영향 미측정 |
| G-3 | S2 | ⚠-9 hazard CONFIRMED 도달 불가(`dump/lsm/lines.rs:421` `opposite_accept: false`)는 v62에도 그대로다. 연결할 사실은 이미 있다(ACCEPT 때 `role_history`에 기록, `lsm/close.rs:210~228`). 고칠 때 rank 비교도 `== High` → `>= High`로 함께 바꿔야 한다(그대로 두면 CONFIRMED가 LOW처럼 취급). 정정: R7(상위 TF 반대 구조)은 hazard가 아니라 상위 TF 구조 뒤집힘(`manage/facts.rs:208~218`)을 읽으므로 ⚠-9에 막히지 않는다(trading_pipeline_v3.md §2-3 D-38 행 수정 필요). 현재는 방어 HL이 BROKEN_PROV인 동안만 HIGH이고 반대 ACCEPT로 확정되면 LOW로 떨어져, 가장 강한 반전 증거에서 경계가 풀린다 | `dump/lsm/lines.rs:414~423` · `crypto-scenario/src/rank.rs:95` | read |
| G-4 | S2 | 가격 안에서 태어난 보조 구간은 접근 없이 다음 1분봉에서 TOUCH가 난다(예: 매일 01:00 UTC 당일 VWAP가 15분봉 4개로 처음 생길 때). 가격이 선으로 돌아온 것이 아니라 선이 가격 위에 생긴 것인데 D-49 장전·SCOUT까지 간다 | `lsm/mod.rs:303~310` · `lsm/intrabar.rs:29~46` · `overlay.rs:75, 206~208` | read · 빈도 inferred |
| G-5 | S2(드묾) | "앵커에 붙은 0.25·A_s 조각 건너뛰기"가 보조 구간 앵커에도 적용돼 간격 0.25·A_s 안의 **실제 다른** D1 blocking 군집을 건너뛴다. T63 "가까운 blocking을 건너뛰지 않는다" 위반 | `crypto-map/src/targets.rs:326~341, 461~495` | read |

**확인했고 문제없음(지도 담당)**: 보조 구간은 blocking·T1·T2·위치·방어·R17·BTC 컨텍스트·강도 특성에서 빠짐 · PIT off-by-one 없음(피벗 available_at = k번째 우측 봉 마감, VWAP·EMA·앵커드 VWAP 모두 마감 봉만) · v60~v62 새 지도 상태가 체크포인트에서 빠진 것 없음 · NEXT_ZONE 롱·숏 방향 맞음 · D-47 기준점 일관.

### 2-4. 점수 층 (quant-reviewer 판독, ★ = lead 원문 재확인)

| ID | 심각도 | 내용 | 위치 | 확인 |
|---|---|---|---|---|
| S-1 | **S1(결정)** | **"모든 특성 중립 = 기대R 0"이 비용 후 음수 카드를 통과시킨다.** 기준확률 p0 = 1/(1+R)의 R이 비용을 뺀 `net_room_r`이다(모듈 문서가 직접 명시, `score.rs:10~12`). 무작위 보행 도달확률은 총 거리비 기준 1/(1+R_gross)이고 R_net < R_gross라, 코드는 모든 카드에 ln(R_gross/R_net)만큼 숨은 가산을 준다. 대수적으로 기대R = R·(e^t − 1)/(R + e^t)라 관문은 R과 무관하게 **가중합 t ≥ 0**과 같다. 무작위 보행 기준 비용 후 기대R은 손절 1%에서 약 −0.07~−0.10R, 0.5%에서 약 −0.12~−0.18R이다. v60 설계 문서 §8은 "중립 = 진입 안 함, 문턱 0.15R"이었다 | `crypto-scenario/src/score.rs:10~12, 90, 714~727` | ★ read · 수치는 에이전트 계산 |
| S-2 | S2 | 점수 거부는 트리거를 소비하지 않는다(`entry/package.rs:356~366` `return Ok(None)`, 소비는 intent 생성 뒤에만). 트리거가 유효한 동안(CONFIRMATION·CONVICTION 1 sTF봉 = 15~240분, 돌파 SCOUT는 TRIGGERED까지) 같은 트리거를 매분 다시 채점해, 그사이 바뀌는 특성(15분마다 qh·cvd·rvol·overextended, 5분마다 oi) 중 하나라도 뒤집히면 통과한다. 다중 시행 편향. 등급은 처음 통과한 분 값 | `entry/package.rs:351~366` · `crypto-scenario/src/intent.rs:195, 229` | ★ read · 크기 inferred |
| S-3 | S2 | 1분봉 하나가 진짜 결손이면 15분 트리거 계열 6일치가 통째로 지워진다(`kernel/feed.rs:47~50, 126`). 점수의 다일 특성이 꺼진다: high_vol·rvol 약 3일, overextended·oi 약 4시간, rs 24시간. 참고: 라이브의 매시 정각 1분봉 지연(§1-6)은 다음 분 단계에서 순서대로 적용돼 이 삭제를 일으키지 않는다(`kernel/symbol.rs:549~551`) | `kernel/feed.rs:47~50, 106~127` | ★ read |
| S-4 | S2(결정) | 국면(D-64)·trend 특성·역추세 분류가 map_bias 출처를 보지 않아, 주봉 폴백 편향을 "일봉 추세"로 쓴다. D1 RANGE·W1 UP·H4 UP 롱 눌림이 코드에서는 Trend 국면(기대R 0.165, 중 등급), D-64 문구대로면 Range(0.055, 하 등급)로 크기가 2배 다르다 | `score/regime.rs:190~195` · `score.rs:742~748` | read |
| S-5 | **S1(결정)** | **v60 손실 집단이 v62에서 더 크게 실릴 수 있다.** D-59 두 번째 조건(카드 = map_bias, H4 반대)의 숏은 국면이 Range로 판정돼 trend +20×0.5 = +0.10, 4시간 상승이 ATR_1H 이상이면 overextended +20×1.5 = +0.30을 받는다. CHoCH·스윕 없이 가중합 +0.10~+0.40으로 HELD 뒤 CONFIRMATION에서 바로 통과한다. 여기에 D-73 이월로 CONFIRMATION 예산이 35% → 75%가 된다. v60에서 NEUTRAL 숏 38건이 −$195였던 바로 그 국면이다 | `score.rs:293~300` · `score/regime.rs:88~95` · `entry/sizing.rs:313~333` | ★ read(가중치·배수·이월) |
| S-6 | S2(결정) | 등급 ×3과 좁은 손절이 만나면 물리 증거금 한도(Σ증거금+수수료 ≤ 자본)가 동시 캠페인을 1개로 줄인다(최상 등급 R0 3%·손절 0.5%면 증거금이 자본의 약 53%). 배분 순서 키에 점수가 없어 같은 step에서 하 등급이 최상 등급보다 먼저 배정될 수 있다 | `entry/sizing.rs:100~106` · `crypto-campaign/src/feasibility/mod.rs:379~400` · `arbitrate.rs:56~78` | inferred(계산) |
| S-7 | S2 | 등급 계산의 R이 카드 기준가(진입 상한) 기준이라, D-57 ② 최우선 호가 진입(흔히 상한보다 불리한 가격)에서 등급이 부풀려진다. D-73 역추세 카드는 첫 단계가 CONFIRMATION이라 이 등급이 캠페인 R0 전체를 정한다 | `entry/package.rs:308` · `intent.rs:209~225` | read |
| S-8 | S2(결정) | 같은 D1·H4 방향 정보가 크기에 4~5번 곱해진다: 정렬 배수, trend 특성, 국면 배수, 플레이북 분류(D-73), 등급. WITH·Trend·최상 R0 3% 대 AGAINST·Trend·하 0.25%로 12배 차이에 room·러너·사다리·SCOUT 허용 차이까지 겹친다. D-69 "같은 정보 두 번 세지 않기"가 지표에만 적용됐다 | `entry/sizing.rs:87` · `cards/policy.rs:204~245` · `score.rs:181, 277` · `score/regime.rs:80~86` | read |
| S-9 | S3 | D-73 SCOUT 몫 이월이 SCOUT 거부 당시가 아니라 CONFIRMATION 시점 플레이북으로 정해진다 · CHoCH 극점 동점 처리가 롱(첫 최소)·숏(마지막 최대) 비대칭 · vwap_side가 당일 VWAP 최소 4봉 미적용 · D-74 기록이 결손 0과 중립 0을 구분 못 함 · CapitalRequest 기록에 등급 배수 누락 · 개장 시간 창 UTC 고정(서머타임 미반영) | `entry/package.rs:376~381` · `score.rs:833~836, 878~882` · `entry/indicators.rs:111~130` · `entry/sizing.rs:128~140` | read |

**확인했고 문제없음(점수 담당)**: 숏 미러 오류 없음(22개 특성 전부) · PIT S0 없음(4H 돈치안은 확정봉 직전 20개, qh 불균형은 마감된 1분, OI·펀딩·포지셔닝·CVD·DVOL 모두 admitted ≤ 결정 시각) · D-63 등급은 캠페인 개시에 한 번만 곱함 · studies.rs 수학(VWAP·σ·돈치안·볼린저 폭 순위·와일더 RSI·슈퍼트렌드·EMA) 표준과 일치 · 고정소수 오버플로·0 나눗셈 가드 있음.

### 2-5. 진입·사이징·예약·금지 규칙 (code-reviewer 판독, ★ = lead 원문 재확인)

| ID | 심각도 | 내용 | 위치 | 확인 |
|---|---|---|---|---|
| E-1 | **S1** | M-1과 같은 결함을 진입 쪽에서 독립 확인. 지지 SB 롱과 저항 RF 숏이 같은 step에 둘 다 승인될 수 있고(규칙 5, D-58 ①은 같은 방향만 막음), 롱 체결 뒤 D-61은 숏 카드의 **새** 단계만 거절한다. 이미 걸린 숏 SCOUT 다리·CONFIRMATION 주문은 살아 있고, D-57 ② 확인 주문은 매분 최우선 호가로 따라붙어 작은 반등에도 체결된다 | `arbitrate.rs:17~18, 168~173` · `effects/orders.rs:718~771` | ★ read |
| E-2 | **S1** | **재접촉(L16)·HELD 뒤 돌파(L15)로 생긴 카드는 진입이 영원히 불가능하다.** 패키지 조건 판정 창의 시작이 카드를 만든 사건 시각이고(`bundle/entry.rs:70~87`), 레시피 셋업이 요구하는 `LEVEL_APPROACH`는 그 시각 이후에 있어야 한다(`bundle/conditions.rs:157~166`). L16은 Touch만, L15는 Touch·CloseBreak만 내므로(`lsm/intrabar.rs:69~86`) 셋업이 절대 충족되지 않는다. 첫 카드가 아직 ARMED로 살아 있으면 재접촉 때 그 카드가 새 TOUCH에 다시 묶여 정상 진행되지만, 첫 카드가 TTL·종료·짝 무효로 이미 사라진 뒤 L16·L15에서 **새로 생긴 카드는 진입이 0**이다. 실전에서 흔한 "두 번째 테스트" 진입이 바로 이 경우다. v60 퍼널 `PACKAGE_ENTRY_UNKNOWN` 6,978회의 일부(비중 미측정). 명세 T60 "만료 뒤에도 새 TOUCH에서 새 카드"·정민님 "닿음 = 장전"과 충돌 | `crypto-scenario/src/bundle/{entry.rs:70~87, conditions.rs:157~166, 233~240}` · 레시피 `MJR_REJECTION`·`B` `strategy.toml:36~38` | ★ read · 비중 inferred |
| E-3 | **S1** | **극성 전환(ROLE_FLIP) 뒤 그 트랙의 거부형 카드가 영구히 생성되지 않는다.** 전환 뒤 첫 카드는 SB-F·RF-F 변형인데(`pairing.rs:81~94`), 활성 번들 5개(MAJOR_REJECTION·MAJOR_ACCEPTANCE·SHORT_REJECTION·SHORT_ACCEPTANCE·IND_PULLBACK) 모두 R·A 변형만 받아 `PackageIneligible`로 거부된다. 거부되면 카드가 들어가지 않아 `last_created`가 갱신되지 않으므로(`create.rs:610~611`) 다음 시도도 다시 "전환 뒤 첫 카드" = F 변형 → 그 트랙이 끝날 때까지 **저항이 지지로 바뀐 자리의 되돌림 롱(그 반대도)이 0**이다. 프로 트레이더의 대표 진입 자리이자 D-58의 근거(Osler 2000)인 구조다 | `crypto-scenario/src/book/create.rs:415~421, 310~311, 610~611` · 번들 `variants` | ★ read |
| E-4 | S2 | D-58 거절(같은 심볼·방향 캠페인, 깨진 레벨)이 트리거 소비·SCOUT 무장 **뒤** 승인 단계에서 일어난다. 거절돼도 그 에피소드의 SCOUT는 `ScoutAlreadyArmed`로 다시 못 걸고, 확인 트리거도 같은 방식으로 소진될 수 있다. 중재(D-61)는 소비 전에 판정하는데 D-58만 순서가 다르다. 또 체결 0인 WORKING 캠페인도 `is_open`이라 같은 방향 다른 패키지의 진입을 막는다(예: IND_PULLBACK 15m SCOUT 대기 중 MAJOR 4H SCOUT 거절) | `crypto-scenario/src/intent.rs:229~238` · `entry/approve.rs:127~131, 215~223` · `kernel/level_ban.rs:228~236` | read |
| E-5 | S2(결정) | **사다리 깊은 다리(2·3)가 다리 1의 시간 상자를 물려받는다**(`intent/ladder.rs:22~23, 85~87`). 거부형 SCOUT 상자는 5m 3봉 = 15분이라 그 안에 구간 깊숙이 되돌리지 않으면 만료되고, D-57 ① 이월은 TRIGGERED로 **취소된** 다리에만 붙으므로 대개 이월도 없다. D-53 본문의 취소 조건(카드 무효·비상선 관통·TRIGGERED·TTL·kill)에는 15분 상자가 없다. 결과: 추세 방향 확인 진입은 35%만 실리고, D-73 역추세 카드는 SCOUT 몫을 시드받아 75%가 실린다(NEUTRAL 0.7 × 0.75 = 0.525·R0 > WITH 0.35·R0). **역추세가 순추세보다 크게 실리는 역전** | `crypto-scenario/src/intent/ladder.rs:22~23, 85~87` · `entry/approve.rs:307~326` | ★ read(상자 공유) · 비율 inferred |
| E-6 | S2 | D-57 ② 확인 주문을 매분 재페그할 때 수량은 줄기만 한다(재인증이 현재 목표 수량 이하만 허용, `limit_policy.rs:414~421`). 게시 직후 가격이 더 오르면 u가 커져 수량이 줄고, 그 뒤 원래 가격으로 되돌려 체결돼도 줄어든 수량 그대로다. p*를 넘는 순간 그 단계는 SKIPPED라 끊김 없는 급등(가장 좋은 런)에서는 적재가 0 | `effects/orders.rs:533~542, 640~648` · `crypto-shadow/src/limit_policy.rs:414~421` | read |
| E-7 | S2 | D-58 ② 깨진 레벨 금지가 **어느 레인**의 LEVEL_EXPIRE로도 풀린다(`level_ban.rs:143` `clear_level(symbol, level_id, None)`). 1H 손실로 금지된 레벨이 4H·15m 레인의 lookback·폭 분할·드리프트로 그 레인 뷰만 사라져도 해제된다 | `kernel/level_ban.rs:143` | read |
| E-8 | S3 | SHORT_*·IND의 TTL 12는 sTF 봉 단위라 M15 3시간·H1 12시간·IND H4 48시간(번들 주석은 "12 1H bars = half a day"만 언급) · 반대편으로 넘어간 접촉 사건 하나가 레인 전체의 분 장전을 마감까지 미룸 · 금지 해제 사건을 책이 step한 분에서만 읽음 · 상자 끝난 주문에도 TOUCH 재인증 집계가 남음 | `book/create.rs:395` · `replay/driver/step.rs:216~233` · `kernel/mod.rs:617~631` | read |

**퍼널 사유 판정(진입 담당)**: `NO_GEOMETRY` 224,709 = TOUCH 전 APPROACHING 카드를 D-49가 매분 평가해 쌓인 정상 대기 · `NO_TRACK`·`NO_TRACK_FACTS` = 만료·드리프트 전이 상태(영구 차단 경로는 미발견) · `PACKAGE_ENTRY_UNKNOWN` 6,978 = E-2가 확정된 차단 경로(나머지 비중 미확인) · `TERMINAL_SOURCE_PENDING` 5,748 = M-1·E-1 정황.

**확인했고 문제없음(진입 담당)**: D-49 같은 카드 이중 생성 없음·늦은 봉 분 장전·진입 0 · D-53 다리 가격(구간 안·I 앞·E 밖)·다리별 의도 해시·예약 · D-57 ② 터치 게시·매분 재게이트·상자 만료 시 예약 해제 · D-58 키·사유·순손익 기준·같은 캠페인 후속 단계 미차단·체크포인트 포함 · D-61 소비 전 판정 · D-73 등급 1회·이월 1회 · D-60 패키지 바닥 적용 · 새 상태(level_bans·pending_carry·ladder·carry_marked) 전부 스냅샷·복원 검사 포함.

---

## §3. 정민님 결정이 필요한 것

### 3-1. 매매 논리 결정 8건

| ID | 문제(사실) | 지금 코드 | 선택지 | 권고 |
|---|---|---|---|---|
| **D-1 추세 편향 폴백** (L-7 · S-4) | 일봉 방향은 EMA 배열·기울기·스윙 구조 세 표로 정한다. 위아래 표가 섞이면 TRANSITION, 일부가 중립이면 RANGE다(`trend/mod.rs:225~247`). 반등 초입(EMA·기울기 상승, 구조는 아직 하락이거나 미확정)은 TRANSITION이나 RANGE가 되고, **둘 다** 주봉 방향으로 폴백한다. 이 편향 하나가 정렬 배수·room·러너·rank(TRANSITION이면 전부 SECONDARY)·점수 trend 특성·국면 배수·플레이북 분류·WITH 전용 패키지에 모두 퍼진다. v60 창: 주봉 하락·일봉/4시간 상승 → 롱 AGAINST(×0.5, 러너 0, 불타기 0), 숏 NEUTRAL·WITH, 종료 66건 중 숏 55 | `alignment.rs:53~73` · `trend/mod.rs:225~247` | ① **폴백 제한**: 일봉 EMA 배열과 기울기 두 표가 모두 주봉과 반대면 주봉으로 폴백하지 않고 편향 NEUTRAL. 진짜 박스(일봉 표가 평평)에서는 지금처럼 주봉 폴백 유지 ② 편향은 두고 출처가 일봉이 아니면 점수 trend·국면·역추세 분류만 중립 ③ 일봉 방향에서 스윙 구조를 거부권이 아니라 rank 신호로만 사용(EMA 배열·기울기가 맞으면 일봉 방향 인정) | **① + 짝 규칙**. 짝 규칙: 편향이 ①로 NEUTRAL이 된 전환 초입에는 D-64 Range 행(추세 ×0.5·과열 ×1.5)을 쓰지 않고 배수 1.0으로 두며, 4시간 흐름에 **반대**인 진입에는 과열(overextended) 가산을 주지 않는다. 이 짝 규칙이 없으면 ①로 숏이 TrendPullback(SCOUT 허용)이 되면서 Range 과열 보너스는 그대로 받아 오히려 더 쉽게 들어간다. ③은 추세 초입을 더 빨리 잡지만 STATE-01 방향 규칙을 바꾸므로 3.1년 재생에서 별도 arm으로 비교한다 |
| **D-2 위험 적재(겹감액)** (L-2 · S-8 · E-5) | 실제 위험 = 명목의 8분의 1(§1-1). SECONDARY는 SCOUT 생략·이월 0·m_rank 0.7, 사다리 깊은 다리는 15분 뒤 만료, 확인 단계 35%, 확신 단계는 드물게 체결. 같은 방향 정보가 크기에 4~5번 곱해진다 | `intent.rs:348` · `entry/sizing.rs:313~333` · `intent/ladder.rs:22~23` | ⓐ SCOUT를 게시하지 않았거나 만료로 끝난 몫도 CONFIRMATION에 1회 이월(D-73 규칙으로 통일, `R_filled ≤ R0_plan` 유지) ⓑ 사다리 깊은 다리 상자를 D-53 본문대로 TRIGGERED·TTL까지 ⓒ m_rank 0.7 폐지(순위는 SCOUT 허용 여부로만 반영) ⓓ 점수가 켜지면 m_align을 1.0으로(정렬은 점수·room으로만) | **ⓐ+ⓑ+ⓒ**. PRINCIPLES §2-1("겹겹 감액 곱수 금지, 감액은 측정 근거가 있을 때만")에 맞춘다. ⓓ는 D-63 등급 검증(§7-1 50건) 뒤로 |
| **D-3 점수 기준확률** (S-1) | 중립 카드(가중합 0)가 비용 후 음수 기대값(−0.07~−0.18R)인데 통과한다. 관문이 사실상 "가중합 ≥ 0" | `score.rs:10~12, 714~727` | ⓐ 기준 odds를 총 거리비로(중립 = 비용만큼 음수 → 거부, v60 설계 §8 원안) ⓑ `min_expected_r`를 0.10~0.15R로 ⓒ 유지 | **ⓐ**. 원 설계 의도와 같다. 진입 수가 줄어드는지는 D-67 감시로 잰다 |
| **D-4 역추세 두 번째 조건** (S-5) | "카드 방향 = 편향, 4시간 반대" 숏은 국면 Range로 판정돼 과열 보너스(×1.5)를 받아 CHoCH 없이 통과하고, D-73 이월로 크기는 35% → 75%. v60 손실 집단이 v62에서 더 크게 실릴 수 있다 | `score.rs:293~300` · `score/regime.rs:88~95` | ⓐ CounterTrend에는 국면 배수 미적용 ⓑ 두 번째 조건의 trend 가중치 0 ⓒ CHoCH를 필수 조건으로(AND 게이트라 원칙과 충돌, 비권고) | **ⓐ+ⓑ**. D-73 이월은 유지하되, 실제 확인 근거(CHoCH·스윕)가 있어야 양수 점수가 나오게 한다. D-1 ①을 채택하면 이 집단은 역추세에서 빠져 TrendPullback이 되므로, 그때는 D-1의 짝 규칙(4시간 반대 진입에 과열 가산 없음)이 같은 역할을 해야 한다 |
| **D-5 BNB** (L-1) | 현재 잠금 아래 2027-03 말까지 지도 없음, 그 뒤 1년 MAJOR 불가 | `resident.toml:44` · `blocking.rs:85~95, 405` | ⓐ 잠금 유지·제외 명시 ⓑ BNB만 최소 이력 완화 ⓒ BNB FINAL 셀 포기(되돌릴 수 없음) | 정민님 판단 사항. ⓒ는 historical FINAL BNB 셀을 영구히 잃는다 |
| **D-6 TTL 시간 청산(R8)** (M-8) | 카드 TTL 경과 + 미확인 + 재고면 종가 청산. TTL은 카드 생성 시각부터라 늦게 체결된 SCOUT는 체결 직후 청산될 수 있다. D-52 "시간 손절 없음"과 충돌 | `book/lifecycle.rs:54~84` · `manage/rows.rs:271~282` | ⓐ 유지 ⓑ TTL을 SCOUT 체결 시각부터 세기 ⓒ 폐지(D-52 문구대로) | **ⓑ**. "확인 없는 보유를 끝없이 들지 않는다"(T59)는 남기고 늦은 체결의 즉시 청산만 없앤다. ⓒ도 가능 |
| **D-7 D-48 폭 상한과 blocking** (G-2) | 폭 상한 분할이 D-45 스윙 군집을 쪼개 15m·1H blocking이 거의 W1 스윙뿐이 된다. 극성 전환 구역은 늘 두 뷰 | `policy.rs:234~240` · `views.rs:604~638` | ⓐ blocking을 분할 전 사슬(또는 첫 층 부모) 단위 스윙 수로 판정해 조각에 상속 ⓑ 유지 | **측정 뒤 결정**. 3.1년 map dump로 v59·v62 기하별 레인당 ±5% blocking 수와 T1 거리 분포를 비교한다 |
| **D-8 증거금 한도·배분 순서** (S-6) | 최상 등급 ×3·좁은 손절이면 한 캠페인이 증거금의 절반을 쓰고, 배분 키에 점수가 없어 하 등급이 먼저 배정될 수 있다 | `arbitrate.rs:56~78` · `feasibility/mod.rs:379~400` | ⓐ 배분 키에 기대R 추가 ⓑ ×2·×3은 증거금 여유 조건부 ⓒ 문서화만 | **ⓐ** |

### 3-2. 섀도우 기동 자체에 대한 결정

- 수정 전 v62는 올리지 않는다(§0). 수정본이 §4 합격 기준을 통과한 뒤 새 genesis·kill-clear·surface 재기동을 승인받는다.
- 그 사이 v59 상주를 다시 켤지는 별도 판단이다. v59는 카드 자체가 거의 안 생기는 버전(D-47 이전, 실가동 26시간 캠페인 0)이라 판정 가치가 낮고, 켜도 수집 외 의미가 없다.

### 3-3. 운영·측정 (섀도우 안정성과 판정 신뢰성)

| ID | 내용 | 근거 | 할 일 |
|---|---|---|---|
| O-1 | 매시 정각 1분봉 약 57초 지연(26시간 중 26시간) | §1-6 | 정각 작업(Tape 봉인·롤업)과 1분봉 폴링의 경합 여부 확인, 수신 경로 분리 |
| O-2 | 원장 1GB 경보, 정책상 "30일 성장 × 365 ≥ 1GB면 월 회전 구현 의무" | `config/v3/storage_policy.toml` 원장 행 · v60 D-55 1차 뒤 약 35MB/일 | D-55 2차 측정 → 월 세그먼트 회전 구현 또는 행 축소 |
| O-3 | 3.1년 재생 미완료(10-13 첫 구간 5회 모두 호스트 메모리 하한으로 중단) | `C:/pt/hier_ab/long3y_driver.log` | stockbot 공동 큐에서 메모리 여유 슬롯 확보 |
| O-4 | `crypto_book_relay.py` 2개 동시 실행·deskfeed `BTC.tmp` PermissionError 반복, surface debug 빌드, Tape 봉인 P0Pressure, 체크포인트 36MB(경보 8MB) | 이전 보고 §8-6 · `logs/` | 섀도우 재기동 전 정리 |
| O-5 | v60~v62 기본값 커널 통합 시험 없음(픽스처 전부 v59 arm) | `tests/kernel_fixture/mod.rs:151` | 이번 S1 결함마다 v62 기본값 커널 시험 1개씩 |

---

## §4. 섀도우 전 합격 기준 — 수정본으로 잴 것

순서: 수정본 release로 **같은 11일 창(2026-08-20~31, BURNED)** 기능 재생 → v60과 항목별 비교 → 통과하면 3.1년 재생으로 부호·자릿수 확인. 11일은 기능 확인이고 성과 판정은 섀도우다(D-42·I-14).

| 항목 | v60 기준선 | 합격 기준 또는 확인 질문 |
|---|---|---|
| 첫 체결 위험 ÷ R0_plan(중앙값) | 0.28 | D-2 반영 시 ≥ 0.6 |
| 체결 기준 실제 위험(자본 대비, 중앙값) | 0.131% | D-2 결정과 맞는지 |
| 단계별 체결률 SCOUT · CONFIRMATION · CONVICTION | 21% · 48% · 33% | 보고(D-57 ② 효과) |
| CONFIRMATION 체결분의 +1R 선도달 비율 | 0.50 | 0.50 이상(역선택 악화 없음) |
| 손실 집단(편향 하락·4시간 상승 숏) 건수·크기·손익 | NEUTRAL 숏 38건 −$195 | 크기가 v60보다 크지 않고 손익 개선 |
| 4시간 흐름 대비 진입 방향 | 숏 55/66(BTC +13% 구간) | 4시간 흐름과 같은 방향이 다수 |
| NEUTRAL 카드의 편향 출처(D1·W1·RANGE·TRANSITION) | 미측정 | 기록 |
| `TERMINAL_SOURCE_PENDING` · `ProtectionNetHeld` | 5,748 · 1 | 0 · 0(M-1) |
| `PACKAGE_ENTRY_UNKNOWN` | 6,978 | 큰 폭 감소(E-2) |
| 전환 리테스트(SB-F·RF-F) 카드·진입 | 구조상 0 | 0 초과(E-3) |
| 보조 구간 같은 마감 HELD+EXPIRE(미체결 ARMED) | 해당 없음 | 0(G-1) |
| 장기 Unknown 캠페인(첫 sTF 마감 뒤에도 Unknown) | 미측정 | 0(M-2) |
| 점수 거부 뒤 같은 트리거 재채점 통과 | 미측정 | 0(S-2) |
| PYRAMID 평가 · 체결 | 6 · 0 | 평가 증가, 체결 발생 시 기록(L-3·L-4) |
| 청산 사유 | EMERGENCY 54/66 | EMERGENCY·TRAIL_STOP 분리 |
| 원장 증가 | 약 35MB/일(D-55 1차) | v62 문서 상한(3배) 이내, 회전 계획 |
| 진입 빈도 | 하루 약 6 | D-67 감시(15~30), 미달 시 단계별 원인 보고 |
| 3.1년 재생 | 미실행 | 플레이북·국면·연도별 비용 후 R 합계와 부호 보고 |

---

## §5. 수정 계획 (정민님 승인 뒤)

| 단계 | 내용 | 담당(메모리 편성 규약) | 산출 |
|---|---|---|---|
| 1 | S1 6건 수정: M-1 반대 대기 주문 취소 + `opposite_holds` 해제 · E-2 재접촉 카드 셋업 근거 · E-3 전환 리테스트(변형 처리 + 번들 범위) · G-1 보조 구간 만료 순서 · L-3 관리 BLUE_SKY · M-2 논지 프레임 비교 통일 | 커널 핵심(M-1·M-2·G-1·L-3) = Codex astra 또는 Opus · E-2·E-3 = Codex sol | 수정마다 v62 기본값 커널 시험 1개(O-5) |
| 2 | S2 15건 수정(정책 변경 없음) | sol · 표기·S3는 Sonnet | 영향 시험만 |
| 3 | §3-1 결정 반영 → STRATEGY D-75 이후 행·본문 개정(정민님 OK 항목만) | lead | 결정 표 |
| 4 | 독립 검수 1회(opencode muse xhigh, 마일스톤) | 외부 | S0~S2만 반영 |
| 5 | release 빌드 → 11일 기능 재생 → §4 대조 → 3.1년 재생 | lead · stockbot 공동 큐 | 세션 결과 문서 |
| 6 | 운영 정리(O-1·O-2·O-4) → 배포 승인 요청(새 genesis·kill-clear·surface·데스크) | lead | 승인 요청 |

같은 크레이트를 여러 구현자가 동시에 고치지 않는다. 빌드는 `CARGO_BUILD_JOBS=2`·순차, 작업자 전용 target을 쓴다(메모리 규약).

---

## §6. 확인 범위와 한계

- 재생 분석은 v60(2026-08-20~31, BURNED 창, CORE5) 1회분이다. 상승 추세 한 국면이라 방향 편향 결론은 국면 의존적일 수 있다.
- 손절 뒤 경로·시장가 가정 분석은 1분봉 고저만 쓴 근사다(같은 분 안의 선후는 모름, 같은 봉 동시 도달 0건). 재생 창의 EMA 국면 판정은 엔진 규칙이 아닌 근사(EMA 순서·기울기만)다.
- 에이전트 4개(quant-reviewer·code-reviewer 2·safety-auditor)가 v59→v62 변경분을 읽기 전용으로 판독했다. lead는 S1 전부와 주요 S2(★ 표시)를 원문으로 재확인했다. ★가 없는 행은 에이전트 판독(read 또는 inferred 표기)이다.
- 열지 않은 파일(에이전트 보고 종합): `crypto-scenario/src/score/{external,strength}.rs` 일부 · `crypto-campaign/src/approval/allocate.rs` · `kernel/ledger.rs` · `strategy_registry/*` · `crypto-shadow/src/protection/lines.rs` · `manage/{checkpoint,package_target}.rs` · `kernel/campaign/entry/{readiness}.rs` · `kernel/commitment.rs` · `crypto-scenario/src/thesis/first_fill.rs` · STRATEGY OBS-05 전이표 본문.
- 실행한 것: Python 읽기 전용 분석(스크래치 디렉터리), v59 원장·readmodel 읽기(RO). cargo·pytest·재생·상주 기동·코드 수정 0. 이 세션이 만든 파일은 이 문서와 앞선 `session_20261014_full_status_review.md` 2개다.
