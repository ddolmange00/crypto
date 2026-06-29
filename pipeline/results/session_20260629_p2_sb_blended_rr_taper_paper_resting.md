# Session 2026-06-29 — P2 §b 전체(S1~S4): 평단 RR 게이트 + decreasing 테이퍼 + 섀도우 paper resting ladder

브랜치: feat/entry-gate-score-ensemble. 봇: paper(메인넷-가격 섀도우). 실거래 차단 불변.
설계 SSOT: flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §b + flow/execute/execution/PAPER_RESTING_LIMIT_DESIGN.md.

## 목표
graded-entry §b(Scale-in 레벨 수학 + Blended-Avg RR 게이트) 구현 = P2. 대표님 핵심 우려("추가했다
바로 손절나면 안 타느니만 못함")의 수학적 차단점.

## 슬라이스 결과

**S1 — blended_avg_rr_gate.py 순수 helper (커밋 38e9c2c)**
- `blended_avg_entry`(Σqty·price/Σqty)·`blended_rr`(compute_rr SSOT 재사용)·`passes_blended_rr_gate`.
- 라이브 확인: 깊은 leg2 추가(RR개선 2.0→2.57) 통과 / 얕은 추가(RR악화 0.778) 차단. 테스트 23.

**S2 — B3 평단 RR + B4 noise 게이트 배선 (커밋 38e9c2c)**
- `build_ladder_plan`: leg2 추가 후 평단 RR<1(B3) 또는 평단이 SL 노이즈권(B4) → `_no`(단일진입 fallback).
- F3 원자성: 실발주 경로 `len(legs)==2` 가드로 single-leg → `_position_size` full-budget(leg1 2배위험 불가).
- ⭐ 핵심: 평단이 SL에 붙으면 RR=(TP-avg)/(avg-SL) 분모↓로 *커져* B3 통과 → B4 거리가드 별도 필수(설계 정확).
- 2-lens REFUTE(safety+quant) S0/S1=0. 보완 3건(B4를 _tp 밖 분리·rr_min sanitize·B4 음성테스트).

**S3 — B2 decreasing 테이퍼 + 증가형 차단 (커밋 a42d945)**
- `ladder_weights.py`: 구 cap=0.70 직접clamp(증가형 leg2>leg1 허용) → raw 를 [floor, cap] 선형 재매핑.
  cap 하드 0.50(leg2_w≤0.50≤leg1_w 불변식, env 상한). `_leg_weights` default 0.5,0.5→0.6,0.4 + swap.
- Σrisk=budget 불변. quant-lens REFUTE S0/S1/S2=0(반례 전부 코드가드 차단).
- S3 defer→Stage-2: normalization 도달범위 재캘리브(동적폭 [~0.32,~0.49] 수축, 안전무해).

**S4 — paper resting LIMIT 시뮬: 섀도우 ladder leg2 (커밋 7d27c9b S4a + 5847f52 S4b~e)**
- 대표님 방향([[feedback_shadow_mode_mainnet_orderbook_not_testnet]]): testnet 호가창 얇아 안 씀, paper
  (메인넷 REST 가격)=섀도우. resting order는 binance_virtual 전환이 아니라 paper 시뮬로 검증.
- 갭: paper LIMIT=IOC(resting 미지원), `pending_maker_submit:112`가 OrderStatus.NEW만 resting WORKING 전이.
- S4a: PaperBroker `_resting_orders`/`_filled_resting` + post_only no-cross→NEW + `simulate_resting_fills`
  (현재 tick mark cross→체결+평단병합)·cancel·`query_resting_order`(Binance dict).
- S4b: monitor loop cross-check(check_and_act *이후*=SL 우선). S4c: lifecycle paper 어댑터(query/cancel
  콜러블로 fill/cancel pass 무수정 재사용). S4d: leg2 gate venue=binance_virtual or (paper and resting_sim).
  S4e: SL-hit `cancel_symbol_resting`(고아 차단).
- ⭐ 2-lens REFUTE가 제 설계결함 4종 적출 → 전부 보완:
  - ③ leg2 항상 REJECTED(기능무력화): submit market_price=leg2.entry_price 동치로 cross 오판 →
    **무조건 resting**(submit cross 판정 제거, 실 cross 는 monitor tick 현재 mark).
  - ② 비-SL 청산 후 고아: simulate에 parent 존재+동일방향 검사(없으면 거부+취소).
  - ⑦ kill-at-fill: simulate 시작 전 should_block_entry() 게이트.
  - #4 simulate-before-SL: simulate를 check_and_act 이후로.
- 재검수 S0/S1=0, apply now. S2 defer→Stage-2(GTX-reject 미모델 fill-rate 편향·TP1/TTL 창·intent-gate 트랩 명문화).

## 검증
- **pytest 5738 passed**(P2 §b 신규 누적 ~63: S1 23 + S2/ladder + S3 + S4 13).
- 전 order-path 슬라이스 2-lens REFUTE S0/S1=0.

## 섀도우 활성 + 라이브 검증
- .env에 활성 4플래그 추가(CRYPTO_PAPER_RESTING_SIM_ENABLED/LIMIT_ORDER_ENABLED/LADDER_EXECUTE_ENABLED/
  PENDING_MAKER_LIFECYCLE_ENABLED=1; bot.py load_dotenv override=True 라 .env 우선). 봇 재기동 PID 28014.
- ✅ 활성 확인: 플래그 5종 ON, lifecycle 데몬 기동(paper no-op→활성), 적격엔진 MTFConfluenceSwing 매칭, S4 코드 에러 0.
- ⏳ end-to-end leg2 fill 미관측: ①네트워크 불안정(대표님 노트북 이동 — taker_flow mainnet klines fetch
  실패 다수, telegram reset → fire 저조) ②적격엔진 sparse(MTFConfluenceSwing=활성 프리셋 유일 ladder 적격,
  4H+1H 스윙 정렬 한정). P1 scout(일반 fire)와 근본적으로 다른 sparse.
- **검증 판단:** 구조(단위테스트+재검수) + 활성 배선 확인 = S4 핵심 충족. end-to-end leg2 fill 은 백그라운드
  모니터(s4_verify.log) 지속 → 네트워크 안정+적격엔진 fire 시 자동 포착(Stage-2 장기 관측).

## 잔여 / 다음
- **Stage-2**: S3 normalization 재캘리브 · S4 GTX-reject 모델·TP1/TTL 창·intent-gate(maker_entry 배선 시)·
  blended RR_min/테이퍼/k 실데이터 cohort 정합 · leg2 fill 라이브 관측.
- **P3**(graded §b 다음): 손실측 scale-in 물타기 일반화(테제생존) + §6.5 결정트리. order-path 최고위험.
- 봇 가동 중(PID 28014, 섀도우 활성). 네트워크 안정 시 funnel 정상화.
