# 매매 코어 재설계 — TF / Trade-Style / S-R / SL-TP (SSOT)

> 대표님 키스톤 지시(2026-06-14): 매매의 *가장 핵심*. 대시보드는 매매의 거울일 뿐 — 매매 코어를 옳게 만들면 대시보드는 자동 정합.
> 작업방식: 퀀트/경제 박사 서브에이전트 + Codex 토론(9-에이전트 워크플로 + Codex 교차). 권위 = 본 문서. 메모리 [[project_tf_style_sr_redesign]].

## 1. 진단 (실코드 매핑 — 9에이전트 검증)
trade_style 이 **2단 체인 + 엉킴**:
- **소유권 분열:** 신호엔진이 trade_style 발행(대부분 'scalp' 하드코딩; TrendPullback/Breakdown만 4h 기준 swing 동적승격) → executor 가 `grade_resolves_to_style`(grade.py:84-96)로 **재결정**: A+/A→swing, B→scalp, scalp신호=무조건 scalp 유지. ⇒ **B등급 swing-의도가 60분 scalp 로 조용히 강등.**
- **'day' 소실:** 일부 엔진 'day' 발행하나 `TradeStyle` enum={SCALP,SWING}뿐(base.py:36-38) → 'day' 증발(grade가 정규화; per-engine 플래그 OFF면 dormant).
- **타임스톱 4중 중첩:** style get_max_hold(scalp60/swing1440, triple_barrier.py:253) + per-engine 테이블(Scalp1m2/Day15m60, default OFF) + ATS RUNNER 연장 + vol factor + style_manager 승격. **엔진분류 테이블 3벌 따로** 동기화 부담.
- **S/R 완전 TF-blind:** confluence_zone_map 전 TF 병합(15m fib·1h vpvr·1d swing·1w/1mo) + 단일 tol=0.5×ATR(15m) + 순수 price-proximity. "nearest"가 대부분 1d/주월봉. structural_sl=전TF supports 최저 → 먼 HTF blow-out 가능(min-SL 가드만, max 부재).
- **스캘핑 60분 = 정의상 day**(대표님 지적 정확). 5개 'or scalp' fallback(engine_profile:1088·zone_scenario:158·scenario_fire:84·executor:253·paper recovery) = 미설정 시 조용한 scalp 60분컷 상속.

## 2. 대표님 trade-style 재정의 (스펙 — 형식화 대상)
- **스캘핑**: 장중 *갑작스런 신호*에 진짜 짧게(초~분, 작은 타겟) 먹고 즉시 이탈.
- **단타(day)**: 장중 분~시간 보유.
- **스윙(swing)**: 멀티데이 4h/1d 셋업, 일 단위 보유.

## 3. 락된 결정 (대표님 2026-06-14)
1. **스타일 소유권 = 신호엔진**(signal.trade_style = horizon 의도). `grade_resolves_to_style` collapse 폐기.
2. **grade ↔ style 직교** — grade 는 **leverage/risk_pct 만**, style 과 무관. **grade 로 보정**: 스타일=보유시간/SR-TF 결정, B-grade swing 은 swing 관리 + *낮은* leverage/risk.
3. **구현 순서: 스타일 정의/owner 먼저**(P0~P3) → per-TF S/R(P4~).
4. **승격 모델: 단계 scalp→day→swing 지금**. *연속 horizon화*는 **마지막에 별도로 제대로 조사·연구**(미룸).

## 4. 스타일별 파라미터 (값=실측 상수 or 데이터-도출, 직관 금지 0-A)
| 축 | SCALP(초~분) | DAY(분~시간) | SWING(멀티데이) |
|---|---|---|---|
| 트리거 native TF | 1m/3m | 5m/15m | 1h/4h/1d |
| S/R 참조 TF | 1m/5m/15m | 15m/1h(+4h맥락) | 4h/1d/1w |
| max_hold native | 2~10분(Scalp1m2/3m10 실측; 정확값 TBD-data) | 20~240분(Day5m20/15m60 실측; day_min 240) | 1440분 |
| RUNNER 연장 cap | 0 | 240 | 1440 |
| SL basis | tight ATR | ATR/구조 혼합 | 구조 zone(HTF, **max-depth cap**) |
| TP·partial | RR1.5·TP1 50% | RR≈2 | 구조 anchored·TP1 33% |
| leverage·risk | grade가 결정(직교) | grade | grade |

## 5. 구조 변경
- `TradeStyle` 3-tier(DAY 1급화). 전 소비자(broker str→enum base.py:247·leverage·partial·promotion·persona) DAY 반영.
- **단일 `resolve_trade_style(signal,snapshot,grade)->StyleSpec`** — style 결정 1곳. TrendPullback/Breakdown 동적승격 보존(4h EMA20>50 ∧ verdict ∧ score≥60). grade collapse 제거.
- **5개 'or scalp' fallback 제거** → 미설정 시 ValueError(조용한 60분컷 차단). ⚠️ live=fail-closed(진입만 막힘) 보장.
- **per-TF S/R**: confluence_zone_map `(price,family,tf)` re-thread + TF별 tol(0.5×ATR_TF) + 스타일 참조TF 필터 + structural_sl max-depth cap.
- **타임스톱 단일 `resolve_effective_max_hold()`**: native→RUNNER cap→vol downside-only→final=min(cap,vol_adj). 3벌 테이블→1 StyleSpec registry.
- 임계(max_hold 정확값·DAY leverage·SL/TP DAY cell·TF-tol·risk_pct)=reconstructor net-R + MFE-path cohort(n≥30 forward/OOS) 도출.

## 6. 구현 단계 (락된 순서 — 스타일 먼저)

> ⚠️ **작업순서 재확정(대표님 2026-06-14):** **진입 시스템 완성·확인이 먼저**, 포지션 관리(타임스톱/
> 트레일/partial/SL 관리) 검수·정교화는 그 **후**. P3a(DAY 240)·hardwire 의 DAY 관리(swing 트레일·
> partial)는 **미검증 잠정 + 관리 동결** — 봇은 진입 완성 후 재시작 → 그때까지 라이브 미발효(구코드 가동).
> DAY 관리 정교화·검수 = 진입 완성 후 별도(아래 P5/관리검수 백로그). 지금은 진입에만 집중.
- **P0** ✅(2026-06-14) 순수 StyleSpec + resolve_trade_style() 신설(NEW 로직, **unwired=byte-identical**). 테스트 8. 회귀 5044.
- **P1** ✅(2026-06-14) TradeStyle.DAY enum 1급화 + leverage ("day",grade) 보간행(A+8/A6/B4, TBD-data P5) + 전 분기 DAY graceful(scalp 보수 분기). **byte-identical**: grade_resolves_to_style 가 scalp/swing 으로만 collapse → 'day' live 미유입; resolve_leverage 는 entry-only(recovery 재호출 X) → 보간행 dormant; 유일 도달=disk-recovery crash→graceful 정규화(strictly safer). 테스트 10(day_enum 6 + leverage_day 4). 회귀 5054. **Codex high S0=0/S1=0**(2 S1 diff-only-visibility 아티팩트 = 실코드 grep 으로 refute).
- **P2** ✅(2026-06-14) STYLE OWNER 전환 → **HARDWIRE 고정**(대표님 재지시: 매매방식 env 토글 금지). 처음엔 CRYPTO_STYLE_SSOT_ENABLED default-OFF 로 랜딩했으나 대표님이 "방식 토글 금지·구식 삭제·신규 고정" 재지시 → **토글 폐기 + grade collapse 삭제(외부백업) + resolve_trade_style(신호-owns) 고정**.
  - 삭제(외부백업 `/Users/ljm/CRYPTO_PROJECT_legacy_backup/2026-06-14_style_owner_hardwire/`): `grade_resolves_to_style`(grade.py), `style_ssot_enabled`(trade_style_policy), `position_style_from_signal_enabled`(base.py) + 양 broker 의 SCALP-하드코딩 OFF 분기. .env 토글 키 제거.
  - executor: style = resolve_trade_style(signal) 유일경로. 미선언/invalid → **fail-closed 차단**(loud, 조용한 scalp 상속 없음). broker passthrough = 항상 resolved style.
  - simulator(§6 parity): 동일 resolve_trade_style + ValueError→continue(live 와 동일 fail-closed). 백테↔라이브 일치.
  - broker 경계방어: coerce_to_valid_style(invalid→scalp+WARN, normalize_style enum-safe).
  - **검증**: B-swing→SWING/3x(강등 폐기)·A+scalp→SCALP·day→DAY/8x·garbage→차단·생략→scalp. 회귀 5069. **Codex xhigh S0=0/S1=0**(3 S1[parity·broker boundary ×2] 수정 + S2[enum-safe normalize] 수정 + S3[tp_policy] 기각=sole caller string). 9 prod 파일.
  - ⚠️ **수용한 trade-off(워크플로 econ S1)**: 60분 scalp 타임스톱이 B-swing 의 우발적 '품질 circuit-breaker' 였음 — 제거로 틀린 B-swing thesis 가 더 길게 보유 가능. 단 per-trade 리스크는 *감소*(5x→3x·125%→75% notional), 청산은 arbitrary-clock→structure/SL/thesis 로 전환(재설계 목적). 완성 mitigation=thesis-invalidation enforce(현 observe). forward cohort 로 B-swing net-R 확인 권장.
- **P3a** ✅(2026-06-14) **DAY 타임스톱 정합** — get_max_hold_minutes 가 SWING/scalp 만 매핑하고 DAY 를 scalp-60 으로 흘리던 dead-code 갭(get_max_hold_day_minutes 정의됐으나 미호출) 배선. DAY→240(CRYPTO_MAX_HOLD_DAY_MIN). **DAY 완결**(P2 hardwire 로 Day5m/Day15m='day' 가 실유입): day-leverage(8/6/4)·타임스톱(240)·**swing-측 트레일**(tp_policy/pre_tp_profit_trail day→넓은 trail=조기절단 방지)·scalp-측 partial(0.50 lock-half). Codex high S0=0/S1=0(scalp/swing 불변·DAY 60→240 lengthen·SL inversion 없음).
- **P3b**(deferred, optional hygiene) 타임스톱 precedence 추출 `resolve_effective_max_hold`. 현 4-layer 합성은 이미 **한 블록(position_monitor:467-518)** 에 centralized + coherent(base→ATS연장→vol단축→due) — 추출은 live exit logic 리스크 대비 testability 한계이득. 우선순위 낮음(자해방지는 P3a 가 충족). 착수 시 byte-identical 회귀 + observability(_ats_native/_ats_runner) 보존 필수.
- **P3.5** ✅(2026-06-14) **ThesisType owner 분리 (3축 직교)** — engine/decide/signal/thesis_type.py(NEW, unwired=byte-identical). ①side ②style(SCALP/DAY/SWING) ③**thesis_type**(BREAKOUT/SUPPORT_BOUNCE/LIQUIDITY_SWEEP/TREND_PULLBACK/RANGE_REVERSAL+UNKNOWN). ENGINE_THESIS=53 엔진 매핑(**4 병렬 Explore 감사, 각 evaluate() file:line 근거** — 0-A 추측 금지; 미등록→UNKNOWN). THESIS_DEFAULT_STYLE=thesis별 prior(신호 declared style 우선, TBD-data). ⚠️ CVDDivergence/Day5m/MaxPainPin med(주석, P5 재확인). ⚠️ LONG=side(style 아님). S_TIER Projection/Scenario/Thesis-Invalidation 연결축. 테스트 21(coverage 53 lock). 회귀 5083. **Codex high S0=0/S1=0**(구조: dup-key 0·import side-effect 0·None-safe; 분류 정확도는 Explore 감사 책임). 배선(learning/attribution) 시 §6 codex+quant 게이트 발동.
- **P4** ✅(2026-06-14) **per-TF S/R observe** — engine_profile._build_decision_context 가 진입 ctx 에 TF-aware per-TF 스윙 S/R(_nearest_sr → sr_15m/1h/4h_sup/res) + TF-blind merged zone 절대가(zone_support/resist_price, zone_major_support/resistance) 동시 기록 → cohort 가 "TF-blind nearest(대부분 1d/htf) vs TF-aware" 좌표 괴리 계측 가능(대표님 "지지구간 잘못본다" 정량화). **record-only(소비자 0=진입결정 무관, byte-identical)**. crypto_dashboard_state 가 동일 키를 panel 에 노출(대시보드=매매 거울). 분석기 scripts/analyze_tf_sr_divergence.py(read-only, 테스트 4). 테스트 observe_panel 13. **Codex high S0=0/S1=0**(lookahead-safe find_swing right=2·fail-soft·consumer 0·S3 inf 이론치 defer).
  - **측정결과(라이브 1,141행, 2026-06-14):** merged S/R 이 **1h 를 보편 추종**(스타일 무관) — scalp ⚠️(적정 15m, merged=1h, 15m 레벨 0.32% 거리)·swing ⚠️(적정 4h, merged=1h, **4h 레벨 1.21% 거리** = swing SL/TP 가 ~1.2% 과도하게 타이트)·day 만 정합. ⇒ 단일 ~1h merged S/R 을 전 스타일에 blind 적용 = 재설계 전제 라이브 입증. (봇이 이미 신규 키 기록 중 — 누적 활성.)
- **P5** cohort 채점→enforce(max_hold/DAY leverage/SL-TP cell/TF-tol/risk_pct).
- **P6** per-TF SL enforce(scenario_fire 라이브 좌표 TF-aware, min/max cap, 2경로 일관).
- **[S/R 레벨-품질 축]** P4 가 *TF-선택* 결함을 측정했다면, **레벨-품질** 결함(fractal ±2 = micro-pivot;
  라이브 검증 2026-06-14: 저TF S/R 밴드 0.1% 노이즈 — DOGE 15m 0.11%·BTC 15m 0.17%)의 교정 설계 =
  **`superseded/SR_QUALITY_ENGINE_DESIGN.md`** (TF-aware strength-graded S/R 엔진 `engine/observe/analysis/sr_levels.py`;
  prominence·touch·volume·density raw emit → observe[Stage A] → cohort[P5] → enforce[P6, zone_scenario]).
- 전 단계 codex_required 게이트(S0/S1=0). 봇 LIVE → 플래그·롤백·회귀.

## 7. 미룸/후속 (대표님)
- **연속 horizon화**(고정 tier 없이 입증 점진 연장) = 단계승격 안정화 후 **별도 연구**.
- enforce 데이터 정책(저빈도 cohort n≥30 대기 vs 기간후 backtest) = P5 착수 시 확정.

## 8. 리스크 (Codex/전문가)
- style 결정권 이동이 B-swing의 보유/청산 분포 즉시 변동 → 플래그 롤백 필수, byte-identical 불가.
- DAY enum 이 broker str→enum(실거래누수 1순위) 등 다수 동시 영향 → P1 격리·회귀.
- 직관 임계 재발(0-A 위반·학습오염) → 값은 데이터-도출, docstring 추정치 금지.
- per-TF SL 라이브 변경(즉시손절/blow-out) → observe-first + min/max cap.
- 타임스톱 단일화 precedence 역전 → winner 조기절단/overstay 회귀 → byte-identical 회귀테스트.
- btc_multitf_state 하드 방향게이트 오용 → 100%숏 FOMO 재발 → 소프트 가중만.
