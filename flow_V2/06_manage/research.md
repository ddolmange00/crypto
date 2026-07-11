---
type: research
status: in-progress
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: manage
basis: [whitepaper/06_manage.md, flow_V2/README.md]
---

# Wave 3 — 06_manage 조사 (이중트랙)

> 상태: 외부 트랙 ✅ 완료(2026-07-12) · 내부 트랙 🟠 진행 중(완료 시 §B 병합).

## §A. 외부 이론·문헌 갭 조사 (opus researcher, 2026-07-12)

### A-0. 백서 06 기조사분 (재조사 안 함)

R-multiple scale-out·최적정지(Ekström/MDPI)·불타기 테이퍼 / MAE·MFE 계보(Sweeney→Van Tharp, exit efficiency 65~80%=well-optimized, 표본 30~40건·영구변경 80~100건) / 부분익절 vs 러너(75% fraction) / Chandelier(BTC 일봉 22,3.0 PF1.61, ATR 배수 stopout −34%) / LLM-in-loop 가드 / disposition effect(내부 실측이 기각) / Triple Barrier(타임스톱 SSOT). 내부 실측(payoff 0.76·HARD_SL −97.9R·capture 50%·W1~W3/L1 수술) = 재조사 불필요.

### A-1. 갭 A — BE 이동 타이밍(0.8R vs 1R)

- 관행 표준 = **1R에서 BE**(4출처 합의, 전부 실무 블로그). 저TF/scalp는 BE를 **늦춰라**(정상 눌림 stop-out) — W3(0.4→0.8R) 방향 지지. BE는 expectancy를 비용으로 지불(승률↑·EV↓).
- **정밀 임계(0.8 vs 1.0R)는 문헌 부재 → 백서 내부 실측(되눌림 승자:패자 3.5:1)이 정당한 SSOT. 문헌으로 덮어쓰기 금지.**

### A-2. 갭 B — pre-TP 구조 트레일 vs ATR vs PSAR (백서 "실험적" 지점)

- 다출처 합의: ATR 트레일이 구조 트레일보다 MFE 더 포착(구조=랠리 초입 조기 flip 위험, 단 thesis 연동 장점). **권장 = 하이브리드: 구조 레벨과 ATR 레벨 중 wider-of-two** + "1R BE → 구조 트레일 → 구조 불명확 시 ATR 백업".
- **PSAR = 단독 채택 근거 없음(기각)** — 표준 세팅 다자산 백테 비수익, 강추세만 작동.
- 대규모 주식 백테(11,000종목)에서 Chandelier 실망 사례 존재하나 주식·장기·TP1 무관 세팅이라 우리 crypto TP1-후 맥락과 직접 비교 불가(이견 기록).
- 개선 후보: pre-TP 구조 트레일에 **ATR-wider 백업 하한**을 얹어 조기 flip 완화(문헌 권고, 오프라인 검증 대상).

### A-3. ⭐갭 C — MAE 기반 스톱 배치 통계 방법 (유일한 이식 가능 방법론)

- Sweeney(Campaign Trading, 1996): **과거 승자들의 MAE 분포 80th percentile 너머에 스톱 배치**(승자 80% 생존). 진단: 승자 MAE/스톱거리 <50%=스톱 과다, **>85%=과소타이트+stop-out 후 원방향 반전 빈발**. 표본 = setup당 최소 50건(초기)·100건+(신뢰). 4출처 합의.
- **직결:** 우리 실측(중앙 스톱거리 0.70%·실현 −1.12R=fee 증폭) = ">85% 과소타이트" 시그니처와 동일. 백서 §2-3 "min_sl_pct 상향" 레버의 배치 규칙 = **직관이 아니라 승자 MAE 80th percentile**(0-A 준수).

### A-4. 갭 D — time-stop: 캔들수 vs 변동성 기반

- "저변동=긴 streak(평균 2~3캔들)·고변동=잦은 반전" 다출처 정합 → **vol_state 적응 max_hold(panic 단축·calm 연장) 문헌 지지 확보**. 하이브리드(주 룰 OR 최대시간)=drawdown↓ 근거 → Triple Barrier 구조 정당화.
- crypto 정밀 max_hold(scalp 60/day 240/swing 1440min)는 **문헌 부재 → 내부 실측 유지**.

### A-5. 갭 E — partial "50% at 1R" 관행의 EV 근거

- 관행 표준 = 1R서 50% + 잔량 BE→트레일(합의). scalp 0.50 정합·swing 0.33은 관행보다 보수적.
- 결정 프레임(합의): 승률형 edge→full exit · **러너형(payoff 비대칭)→trailing 비중↑·partial↓** · bimodal→scale-out. 백서 자기비판("payoff 0.76 러너형인데 partial이 러너를 죽임") 문헌 재확인. "50% partial이 총이익 절반 증발" 백테 사례 존재하나 전략 의존 — **per-strategy 오프라인 cohort로만 확정(단일 수치 이식 금지)**. 백서 param cell "75% fraction 재검"도 동일.

### A-6. 적용 권고 요약

| 갭 | 권고 | 상태 |
|---|---|---|
| A BE 타이밍 | W3 0.8R 유지(내부 실측 SSOT), 문헌은 방향 보조 근거만 | 정밀치 문헌 부재 |
| B 트레일 | pre-TP 구조 트레일 + ATR-wider 백업 하한 검토(오프라인 검증 대상) · PSAR 기각 | 합의(맥락 주의) |
| C MAE 스톱 | min_sl_pct = 승자 MAE 80th percentile 배치(표본 50/100건 하한) | ⭐이식 가능·합의 |
| D time-stop | vol_state 적응 지지 확보 · 정밀 max_hold 내부 실측 유지 | 부분 합의 |
| E partial | per-strategy payoff cohort 오프라인 검증으로만 fraction 조정 | 합의(이식 금지) |

- 정직성: 출처 대부분 실무 블로그·백테 요약(peer-reviewed는 arXiv 2512.02029 정도). 정밀 임계를 주는 문헌 갭 = 0 — 백서 §2-4 "문헌 prior+과거 체결 오프라인 검증" 경로 정당.
- 백서 위치 참조: 기조사 §2-2(293-314행)·파라미터 근거표(333-344행)·이행 §2-4(411-422행).

## §B. 내부 코드 지형 전수 조사 (opus researcher, 2026-07-12 — 전 file:line 실코드 재검증)

> 백서 06 Part 1 라인 참조는 실코드와 거의 정확(check_and_act 265·_close_full 1594·BE-R 857·승격 1379·불타기 1428·Chandelier 1516 전부 일치) — 백서 = 신뢰 가능 SSOT.

### B-1. 인벤토리

- **engine/manage/ = 20모듈 5,962 LOC.** 코어 = `position_monitor.py` 2,100 LOC — **check_and_act(:265~1541) 단일 메서드 1,276줄** 모놀리스. 유일 소비자 = bot_app/loops.py:1272/:1342(5초 루프).
- 위성 18모듈(지연 import 소비): triple_barrier(:277 평가·:166 max_hold) · adaptive_time_stop(:108) · breakeven_r(:281 적용·**:227 compute_r_multiple=R 좌표 SSOT**) · chandelier_stop(:249·**:174 update_position_sl_ratchet=모든 SL write 단일 경로**) · style_manager(:112 승격) · pyramiding_engine(:119) · early_loss_cut(:50) · tp_downward(:53) · pre_tp_profit_trail(:59) · pre_tp_giveback(:93) · pre_tp_trail_defer(:67) · dynamic_tp_reanchor(:89) · partial_exit(:75 vol_state 비율만 실사용) · stop_tighten_guard(:67) · persona_classifier(:146) · exit_route_prior(:56 기록만) · reverse_exit(진입측 소비) · position_adopter(부팅측).
- manage가 소비하나 타 계층 거주(잔류): btc_fast_sl·risk_submit(:78 유일 청산 발주 경로)·base.py(:293 set_stop_loss no-retreat SSOT)·external_close_accounting(execute) · kill_switch should_block_exit·carve-out·leg2 re-arm(risk) · ainc LLM·trade_logger(learn).

### B-2. 봉합 자국 14종 (유실 = 실사고 재발)

| # | 가드 | file:line | 뿌리 |
|---|---|---|---|
| M1 | SL no-retreat ratchet(RLock·allow_retreat=True 부여자 0) | base.py:293 · chandelier_stop.py:174 | 락 없는 RMW 경합 |
| M2 | ALL_BLOCK protective SL carve-out | position_monitor:386~409 | kill이 파산선 청산까지 차단 |
| M3 | MAX_LOSS_R 백스톱이 should_block_exit **위**(2.5R) | :366~383 | kill 중 무한 손실 노출(Codex S1) |
| M4 | GHOST_DROP 회계+외부청산 알림(userTrades SSOT) | :321~350·:1659·:1725 | native STOP 침묵 갭·reduce-only 무한루프 |
| M5 | external close 추정가 학습 격리 | external_close_accounting:180 | net-R 오염(survivorship) |
| M6 | 승격 이익 보존(IMP-359/366/374: risk basis·secure floor·TP1 보존) | style_manager:165~ | 승격이 보호 공백 유발 |
| M7 | 조기청산 수술군: W1 러너연장·W2 TIME_STOP 부분화(:1154, F1 1회·F2 하한)·W3 BE 0.8R·L1 조기손실컷(:809)·R9 trail defer(:957) | 각 위성 | payoff 0.76 수술(2026-07-08) |
| M8 | IMP-367 SL→BE 원자 영속 | _close_partial:1882·base.py:126 | crash 후 old-SL 유실 |
| M9 | per-position try/except 격리 | :1542 | 한 포지션 결함이 전 포지션 SL 차단 |
| M10 | divergent tick freeze(H2, 6개 지점) | :862/:905/:985/:1381/:1439/:1520 | 튐 가격 SL ratchet |
| M11 | leg2 eager-cancel(마틴게일 차단) | loops.py:1281/:1322 | 고아 fill |
| M12 | 불타기 SL-raise 재영속(Grok S1) | :1472~1480 | 재시작 undercount |
| M13 | structural SL buffer 0 금지(0.5 ATR) | :66 | wick-hunt |
| M14 | LLM 액션 결정론 가드(kill 체크 :282~308, entry-like fail-CLOSED/exit-like fail-OPEN·staleness 15s·drift 0.5%) | action_executor.py | LLM 집행 독점 금지 |

### B-3. 이주 경계

- **manage 소유(이주):** position_monitor + 위성 18모듈(순수 출구 수학).
- **execute 잔류:** risk_submit·set_stop_loss·btc_fast_sl·external_close_accounting·**boot protective re-arm(binance_virtual:2504 — 06으로 끌어오면 재시작 직후 native STOP 공백, 백서 §1-0 명시)**.
- **risk 잔류:** should_block_exit·carve-out·leg2 re-arm revalidation(liquidation_gate:147).
- **learn 잔류(Wave 4):** trade_logger·ainc LLM·mistake ledger hygiene·mfe_path_observer.
- 절단선: ①결정론 상태기계(:265~1541 — 백서 4상태 교체 목표) ②주문 seam 래퍼(_close_full/_close_partial/_pyramid_add :1594~2075, 전부 risk_submit 위임) ③reconcile 회계(:1659~1881) ④관측/로그(:1561/:1938).

### B-4. 관리 액션 → 주문 경로 (I3)

3 seam 전부 `submit_order_with_risk_gate` 경유(직접 broker 호출 0): _close_full(reduce_only·protective_sl만 F3 면제) · _close_partial(reduce_only·be_stop_loss 원자) · _pyramid_add(reduce_only=False → 리스크 재통과 I6). SL 이동은 주문 아님(set_stop_loss 좌표만). 멱등 = be_moved_by_r·tp1_hit·time_stop_partial_done·pyramid_legs 재영속.

### B-5. 테스트 커버

관리 핀 ≈ **30 파일**(모듈 1:1 조밀). ⚠️ 다수 테스트가 legacy shim 경로(engine.execute.execution.{persona_classifier,stop_tighten_guard,position_adopter})로 import — 이주 시 경로 통일 필요.

### B-6. 개선 후보 관찰

1. legacy shim — §B 조사는 4종으로 기재했으나 **M-A 실측 정정(2026-07-12): 16종**(engine/execute/execution/의 위성 18모듈 전부에 대한 11줄 순수 wrapper, position_monitor shim만 M-B 잔류). M-A에서 16종 전량 삭제+테스트 경로 통일 완료.
2. partial_exit.apply_partial_tp1 = hot-path dead(monitor는 vol_state 비율만 사용, double-scale 방지 주석 :1286).
3. style_manager.check_pyramid DEPRECATED + 죽은 config swing_pyramid_pullback_pct(소비 0) — 백서 §2-4-3 "되돌림 트리거 완결" 지정.
4. **RUNNER/EXHAUSTION 판정 5곳 중복**(adaptive_time_stop·tp_downward·pre_tp_trail_defer·pre_tp_giveback·classify_runner_state 각자 proof_r/giveback env 재계산 → same-tick 모순 가능) — 백서 classify_state 단일 SSOT 교체의 골자.
5. record-only 잔존물(would_thesis_exit·would_manage_route·IMP-366 observe 기본) — 배선 or 삭제 판정 필요(D10).
6. **승격 진입태그 오귀속(S2 latent·§3-J·미봉합)**: promote_to_swing이 trade_style을 in-place 덮어씀 → 진입 태그 소실 → 성적표 오귀속. 백서 §2-4-4 "진입 태그 보존 필드" 지정.
7. peak-feed 커플링(§3-J): early_loss_cut/giveback/W2가 triple_barrier.is_enabled() 블록 안 peak에 의존 — OFF면 손실측 관리 전부 무력(:111 주석).
8. 하드코딩 clamp 다수 = 안전 하한(정당) — via-negativa 제외.

**S0/S1 = 0**(전부 이주 이전부터의 latent S2/S3). 안전코어 clean.

## §D. M-B 선행 — check_and_act 골든마스터 하니스 (2026-07-12 구축 완료)

- **위치:** scratchpad/mb_golden/{harness.py, parity_check.py, fixtures_v1.jsonl}. 재실행 = `python3 harness.py --out fixtures_v2.jsonl`(기본 --n 260 --seed 20260712) → `python3 parity_check.py fixtures_v1.jsonl fixtures_v2.jsonl`.
- **커버리지:** 260 합성 생애주기(19 아키타입 × side × style × 4심볼), 관리 게이트 라이브 기본값 ON 고정. 트리거 분포 = BE_R 136·BTC_FAST_SL 97·TP1 92·승격 51·Chandelier 51·SL 33·GIVEBACK 21·조기손실컷 18·TIME_STOP 15·부분화 14·THESIS 14·ALL_BLOCK 보호SL 9·PYRAMID 7·TP2 재앵커 5·TP2 3. 결정론 = 2회 독립 실행 md5 동일·self-parity 260/260 PASS(라이브 봇 동시 가동 중에도 데이터 격리 확인).
- **패리티 기준(M-B 완료 게이트):** MUST = ①broker submit 시퀀스(side·qty·reduce_only·protective_sl_exit·partial_tp1·be_stop_loss·leverage·filled) ②틱말 포지션 스냅샷(SL/TP/플래그 15필드, round8) ③actions_norm 순서. ALLOWED = 로그 문자열·observe 저널·float 포맷. 발산 = plan.md 일시정지 조건.
- **한계:** LLM exit-sanity·ainc·reconcile 경로 제외(범위 밖 명시) · 구조 pre-TP 트레일/SL backstop은 exercised-but-no-op(M-B가 이 분기를 바꾸면 캔들 윈도 보강 필요) · 다단 pyramiding thin(M-D 몫) · 캔들=시드 재생성(harness.py RNG 소비 순서 = load-bearing, 수정 금지).

## §C. M-C 선행 실측 — 승자 MAE 분포 (opus 분석, 2026-07-12, paper venue·reconstructor SSOT)

- **데이터:** `mae_pct`/`mfe_pct` = trade_log close-레그 stamped(trade_logger.py:1342-1352, paper 269건 중 268 존재). 성과 = reconstruct_positions(net-R). 현행 floor = entry_distance_floor.py:75/:83 `max(0.20%, 2×roundtrip_cost)` ≈ **0.20%**. 스톱거리 실측 중앙 **0.71%**(n=427) — 백서 전제 일치.
- **분포(승자 n=96):** MAE p50 0.156% / **p80 0.454%** / p85 0.529% / p90 0.644% (p80≈0.448R). style별 n = scalp 42·swing 46·day 8 — **전부 <50 = style 차등 floor 미검증, pooled 단일 floor만 근거 충분**.
- **⚠️진단 반전:** 승자 MAE/스톱 비율 중앙 **0.195**, >0.85 비중 **2.1%** — Sweeney 기준 "과소타이트(>85%)" 시그니처 **불성립**. 즉 현행 스톱이 승자를 죽인다는 증거 약함. 백서 −1.12R 병리는 승자 절단이 아니라 **fee 증폭**(스톱거리 분모) 축이 맞음을 재확인.
- **생존편향 보정:** 승자 MAE는 자기 스톱에 절단 → wide-stop(≥0.70%) uncensored 층 p80 = **0.546%**(p85 0.641%). **제안 min_sl_pct floor = 0.50~0.55%**(현행 0.20% 대비 상향, pooled n=96 = 영구변경 기준 borderline → provisional).
- **미해결(교체 전 필수):** ①"타이트 스톱이 죽인 예비 승자"는 **패자 코호트 MAE**(스톱 후 회복 여부)로만 확정 — 본 분석 범위 밖 ②floor 상향의 EV 이득 = 별도 오프라인 백테 필요 ③paper mae_pct = 5초 REST 스냅이라 wick 과소기록 가능(제안치 = 하한 성격).
- 재실행 스크립트: scratchpad/wave3_mc_mae_analysis.py.

### §C-2. 2부 — 패자 회복 + floor 반사실 EV 백테 (2026-07-12) → **⭐floor 상향 기각**

- **방법:** paper 251 CLOSED 포지션(reconstructor SSOT) × Binance 공개 1m klines **251/251 전량**(판정불가 0) × static-stop 단일배리어 재판정(max_hold=triple_barrier SSOT, 동일캔들 stop-first 보수). 모델 충실도 = 승패부호 일치 81.7%·총량 오차 2%.
- **격자(ΔEV band = [관리보수 하한, naive-hold 상한]):** 0.35% = **no-op**(paper 최소 스톱 0.360%, 영향 0건) · 0.50% = [−2.9, +1.9]R(영향 61건) · 0.55% = [−4.5, +1.3]R · 0.70% = [−9.4, +13.0]R(+13은 stop→tp1 아웃라이어 7건 의존, per-affected 중앙 +0.028 무의미). **전 후보 band 0 관통.**
- **패자 회복(HARD_SL n=67):** 스톱 완전 제거해도 window 내 원 TP1 도달 = **23/67(34%)** — 패자 2/3는 방향 오류(stop-hunt 아님). floor 0.70%로도 실회복 4/35(11%).
- **fee_R:** floor 상향이 fee 꼬리를 실제 압축(p90 21.3%→11.4%, +1.74R 확정)하나 승자 R 축소(−9.70R 확정)가 상회 — **fee 문제를 floor(전 승자 과세)로 푸는 것은 순손실**.
- **판정: M-C floor 상향(0.50/0.55/0.70) 기각.** 1부와 정합(승자는 이미 ~0.55% 공간 확보 — floor는 승자 도움 없이 qty만 축소). 회복측에 유리한 편향 3종(관리 미포함·관대 max_hold·표본 251)을 깔아줘도 robust +EV 부재 → 기각 신뢰도 강화. **정합 레버 = 진입 selectivity(04 E3 cost_R·fee_edge 통합) + maker 라우팅(보완축, 별도 판정).** 백서 06 §2-3/§2-4-2 정오표 대상.
- 스크립트: scratchpad/wave3_mc_floor_ev.py · wave3_mc_floor_robust.py · klines_cache/.
