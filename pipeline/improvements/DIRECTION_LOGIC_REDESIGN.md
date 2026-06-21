# 방향 결정 로직 재설계 (SSOT) — 2026-06-15
> 대표님 도리#1: 방향=S/R 주도(지지롱/저항숏), regime hard-veto·hard/soft 플래그 삭제, soft 고정.
> 역할분담 패널 wlyi5zlow. meta-labeling: 방향=setup, regime/MTF/bias=소프트 가중(veto 금지).

## 하드와이어 스펙
방향 결정 = meta-labeling primary 모델(López de Prado 2017): 방향(side)은 오직 setup 층이 정한다. 신호엔진 evaluate()가 내는 side(지지존 터치+orderly 거부캔들→LONG / 저항존 터치+orderly 거부캔들→SHORT)가 방향 SSOT다. 접근성격(approach_character: orderly=hold→방향유지, panic capitulation RSI<30+vol≥2x+급락→falling-knife=zone-hold 미confirm으로 자연 미발화)이 방향을 confirm한다. regime/MTF/market_bias는 secondary 모델 = 방향 가중(soft prior)으로만 작동하며 side를 뒤집거나 발화를 막을 권한이 전혀 없다.

regime을 소프트로 만드는 방식(2채널, 둘 다 in-code 검증된 기존 경로):
(1) score 가중(이미 confluence.py:173-174가 multi_timeframe.weighted_score×12∈[-36,+36]·market_bias.score×0.35∈[-35,+35]로 운영 중인 동일 소프트 채널 = 보존·확장). regime 정렬도(side 대비 bull/bear 부호 정렬, conf high=1.0·medium=0.5 가중)를 같은 규모(±30 내외)로 confluence.score에 *가산*한다. 이 score는 등급(A+/A/B)·우선순위·표시에만 영향, 발화 게이트 아님.
(2) 사이징 할인: size_mult_align = clip(1 + k·a_align, FLOOR, CEIL), a_align∈[-1,+1]은 side 대비 regime/MTF/bias 정렬도 합성(정렬=+1→증액, 역행=-1→축소, 중립=0). counter-regime(역풍) 진입은 a_align<0 → size_mult<1로 축소되되 FLOOR>0(절대 0 금지=발화·진입 보존)이며, 기존 Half-Kelly combined_mult 곱셈체인에 한 인자로 합류한다(CRYPTO_COMBINED_MULT_FLOOR가 하한 보장, in-code 확인).

핵심 불변식: 지지반등 롱은 bear regime에서도, 저항거부 숏은 bull regime에서도 *반드시 발화*하며 regime은 그 발화의 '크기·등급'만 조절한다. block_long/block_short 부울에서 방향성분(regime·MTF·market_bias)을 전부 제거하고 안전성분(volatility/event/stand_down/tier1)만 잔존시켜 block_long/short=안전전용으로 단순화한다. regime_side_gate의 counter→side_permission_blocked(hard) 한 줄을 size discount로 치환(favorability score 변환:129는 이미 방향대칭이라 그대로 활용). thesis_builder D3 3-AND veto는 사이징 페널티로 전환. 안전(kill_switch·mainnet 차단·event halt tier1·stand_down·volatility crisis)만 hard veto로 분리 보존(direction_block.has_safety_block SSOT). 임계는 support_bounce_study/resistance_reject_study 5y 실측치 기반(직관 금지, 0-A).

## 삭제(DELETE)
- engine/observe/analysis/confluence.py:96-107 — _regime_direction_soft_enabled() 함수 전체(CRYPTO_REGIME_DIRECTION_SOFT 플래그 리더). soft가 유일 거동이므로 분기 자체 삭제
- engine/observe/analysis/confluence.py:110-124 — apply_regime_direction_policy() 함수 전체(bull→block_short / bear→block_long hard-veto 본체). regime 방향 hard-block 코드근본, 제거
- engine/observe/analysis/confluence.py:364-366 — _regime_soft 읽어 apply_regime_direction_policy 호출하는 적용점 삭제(블록 전체)
- engine/observe/analysis/confluence.py:71-93 — _log_regime_direction_block() observe 로거 + CRYPTO_REGIME_DIRECTION_BLOCK_OBSERVE 플래그(soft/hard mode 인자 dead). hard-veto 삭제 시 함께 정리
- engine/observe/analysis/confluence.py:368-371 — _log_regime_direction_block 호출부(REGIME_BULL/BEAR conf 분기)
- engine/observe/analysis/confluence.py:360-363 — 장세 정책 주석(hard=bull→숏차단/bear→롱차단, soft=enforce 설명) 삭제
- .env:607 — CRYPTO_REGIME_DIRECTION_SOFT=soft 런타임 토글 키 삭제(방식 토글 금지, 도리#6)
- CLAUDE.md:731 — CRYPTO_REGIME_DIRECTION_SOFT 환경변수 문서블록 삭제(hard/soft 토글 설명, 도리#6)
- engine/execute/execution/regime_side_gate.py:45-46 — regime_side_gate_enabled() / CRYPTO_REGIME_SIDE_GATE_ENABLED 플래그 삭제(거동을 soft로 고정하므로 on/off 토글 불요)
- engine/decide/signal/support_dip_long_signal.py:77-88 — _bypass_bear_block() + CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK 플래그 삭제. block_long에서 방향성분 제거되면 bypass 불필요(block_long=안전만 남아 if block_long return None으로 충분)
- engine/decide/signal/support_dip_long_signal.py:133-138 — bypass 분기 단순화(if analysis.block_long: return None — 안전전용)
- engine/learn/review/reversal_bypass_shadow.py:33-34 — reversal_bypass_shadow_enabled() + CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW 플래그 삭제(shadow 우회 자체가 dead — 정상 발화 복원)
- engine/decide/signal/engine_profile.py:954-966 — regime_verdict/regime_label/regime_block_reasons observe 기록 + CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED 플래그(.env:615). 관련: 학습 trail이 방향veto 가정에 묶였으면 정리(소비자 없으면 record 자체 제거)
- tests/test_regime_direction_demote.py — apply_regime_direction_policy/_regime_direction_soft_enabled 핀 테스트 전체 삭제(함수 자체 제거되므로)

## 전환 hard→soft(CONVERT)
- engine/observe/analysis/confluence.py:355 — multi_timeframe.verdict in {BEAR_ALIGNED,DEAD_CAT}→block_long OR항 제거. MTF는 score 가중(:173 weighted_score×12)으로만 영향. block_long에서 MTF 방향성분 삭제
- engine/observe/analysis/confluence.py:354 — market_bias.block_long OR항 제거. macro는 score 가중(:174 market_bias.score×0.35)으로만 영향(stand_down=안전은 hard_block:344에서 별도 유지)
- engine/observe/analysis/confluence.py:358 — market_bias.block_short OR항 제거. 위와 대칭(block_short에서 방향성분 삭제, hard_block 안전성분만 잔존)
- engine/observe/analysis/market_bias/aggregator.py:49-58 — score≥45→block_short / score≤-35→block_long 부울 산출 제거(또는 소비처에서 무시). market_bias.score는 confluence score 가중으로만 흐르게. stand_down(:44-48)은 keep(안전)
- engine/observe/analysis/multi_timeframe.py:149-157 — DEAD_CAT/BEAR_ALIGNED verdict 산출은 유지(정보·weighted_score 가중원)하되, confluence가 이를 block으로 소비하던 경로(:355) 제거로 자동 soft화. recommendation 문구 'block long entries'는 정보표시로 강등
- engine/execute/execution/regime_side_gate.py:114-119 — counter(up_trend+short/down_trend+long)→side_permission_blocked(eligible=False) 제거. counter면 favorability score 할인(역풍 사이징 축소)으로 전환, 발화·진입 보존. RegimeSideResult는 size_mult 산출용으로 재정의
- engine/execute/execution/executor.py:1372-1414 — side_permission_blocked 시 ExecutionReport status=blocked 반환 제거. _rs를 size_mult 페널티로 합류(combined_mult 곱셈체인, FLOOR>0). _gate_score=effective_score 등급 경로는 유지
- engine/decide/signal/thesis_builder.py:219-240 — D3 Worst-Pocket regime_block disq.append 제거. trend_follow∧momentum_block∧thesis_misaligned면 disq(발화차단) 대신 size 페널티/낮은 conviction으로 강등. is_valid 미반영
- engine/decide/signal/thesis_builder.py:158-177 — _thesis_misaligned: D3 veto에서만 쓰이므로 D3 soft화 시 size 페널티 입력으로 재용도(side가 4h추세 반대→역풍 가중)
- engine/observe/regime/regime_classifier.py:118-186 — classify_momentum_verdict: verdict 산출 자체는 유지(계측·사이징 입력), thesis_builder D3가 이를 veto로 소비하던 것을 size 페널티로 전환(소비처:237 변경)
- engine/decide/signal/wyckoff_spring_signal.py:93-102,229-230 — block_long 시 shadow 후 return None(self-block) → 정상 발화로 전환. block_long에서 방향성분 제거되면 if block_long(=안전만) and has_safety_block: return None으로 단순화
- engine/decide/signal/liquidation_recover.py:102-115 — block_long shadow-only(실발화 X) → 정상 발화로 전환. 위와 동형 단순화(안전 하드블록만 self-abort)
- engine/decide/signal/breakdown_signal.py:99 + 36개 엔진 if analysis.block_long/block_short return None — confluence block_long/short에서 방향성분 제거(:354-358/:120-123) 시 자동 해소(엔진코드 무변경, confluence가 SSOT). 단 grep으로 block_*가 안전전용임을 전수 확인 후 의미 재검토

## 유지 안전(KEEP)
- engine/observe/analysis/confluence.py:345-350 — hard_block = volatility.block_entry OR event_risk.block_entry OR stand_down OR tier1_event(비방향 안전). 절대 면제 금지
- engine/observe/analysis/market_bias/aggregator.py:44-48 — stand_down→block_long=block_short=True(이벤트 severity/시스템리스크 전면차단). 안전, 유지
- engine/decide/signal/direction_block.py:20-50 — has_safety_block / is_directional_block_long 안전 vs 방향 판별 SSOT. 재설계 후 block_*=안전전용이 되면 더 단순해지나 SSOT 자체 유지(안전 분리 보장)
- engine/risk/risk/kill_switch.py should_block_entry/exit — 킬스위치 전면 진입차단. 우회불가 최종게이트, 유지
- mainnet 실거래 차단(정책1) — 도리: mainnet 실거래만 차단. 절대 불가침
- engine/execute/execution/reversal_entry_gate.py:65-112 — trend-reversal 충돌 게이트(숏인데 confirmed bullish_flip / 롱인데 confirmed bearish_flip 차단). regime steady-state veto가 아니라 추세전환 인지 기반 — 나쁜 숏/롱 제거. **상시 enforce 유지**(②S0 재설계로 mode 토글 폐기 — 2026-06-22 미러스윕 #11 감사 확인, 구 "soft_weight·현 default observe" 표기 stale 정정). confirmed bearish_flip 의 지지반등롱 차단 우려는 **carve-out(SupportDip/WyckoffSpring/LiquidationRecover 면제, reversal_entry_gate.py:40-50)로 해소됨**
- engine/observe/analysis/confluence.py:173-174 — multi_timeframe.weighted_score×12 + market_bias.score×0.35 score 가중(소프트 prior 경로). 정답 패턴, 유지·확장(regime 정렬항 추가 자리)
- engine/execute/execution/regime_side_gate.py:129-134 — favorability(롱=score/숏=100-score) 품질 score 변환. counter 차단과 별개의 등급 점수, 유지(size_mult 입력으로 재용도)
- engine/execute/execution/executor.py:322-325 + signal/regime_engine_gate.py — ADX×vol_state 엔진-환경 FIT 게이트(trend엔진+range / MR엔진+trend suppress). long/short 방향 veto 아닌 setup 적합성, 유지(soft_weight)
- engine/decide/signal/{trend_pullback,...}.py if analysis.block_long return None — block_*가 안전전용이 되면 self-abort는 안전차단으로 정당. 패턴 유지(confluence SSOT가 방향성분 제거)

## 구현 단계
- 1) confluence.py 방향성분 제거: block_long(:352-357)에서 market_bias.block_long·multi_timeframe.verdict in {BEAR_ALIGNED,DEAD_CAT} OR항 삭제, block_short(:358)에서 market_bias.block_short OR항 삭제 → block_long=hard_block or tier1_block_long / block_short=hard_block or tier1_block_short(안전전용). hard_block(:345-350) 불변.
- 2) apply_regime_direction_policy(:110-124)·_regime_direction_soft_enabled(:96-107)·호출부(:364-366) 완전 삭제. _log_regime_direction_block(:71-93)+호출(:368-371)+주석(:360-363) 삭제.
- 3) regime 정렬도를 score 가중으로 추가: classify_regime(:340) 결과의 bull/bear를 score에 ±(conf high=full·medium=half) 가산(기존 weighted_score×12·market_bias×0.35와 동급 규모 ±30 내외, MAX_*_IMPACT 스타일 클램프). 발화 게이트 아님(등급/순위만).
- 4) regime_side_gate.py: counter→side_permission_blocked(:114-119) 제거, RegimeSideResult를 size_mult 산출(정렬=1.0·counter=FLOOR~0.5·flat=중간)로 재정의. regime_side_gate_enabled 플래그(:45-46) 삭제(거동 고정). favorability(:129) score 변환은 등급 경로로 유지.
- 5) executor.py(:1372-1414): blocked 반환 제거, _rs.size_mult를 combined_mult 곱셈체인에 한 인자로 합류(CRYPTO_COMBINED_MULT_FLOOR가 하한 보장). _gate_score=effective_score 등급 경로 유지. journal 이벤트는 size_penalty로 라벨 변경.
- 6) thesis_builder.py D3(:219-240): disq.append('regime_block') 제거. 3-AND 성립 시 Thesis에 size_penalty/낮은 conviction 부여(is_valid 미반영). _thesis_misaligned·classify_momentum_verdict는 페널티 입력으로 재배선.
- 7) 지지반등 롱 엔진 bypass 제거: support_dip(_bypass_bear_block:77-88,133-138)·wyckoff_spring(:93-102)·liquidation_recover(:102-115)에서 shadow/bypass 분기 삭제 → if analysis.block_long and has_safety_block(analysis): return None(안전전용 self-abort)으로 단순화. reversal_bypass_shadow.py 플래그(:33-34) 삭제.
- 8) 플래그/주석 청소: .env(CRYPTO_REGIME_DIRECTION_SOFT:607, CRYPTO_REGIME_SIDE_GATE_ENABLED, CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK, CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW, CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED 관련), CLAUDE.md:731 블록 삭제. 구식 코드 외부백업(도리#6).
- 9) 테스트: test_regime_direction_demote.py 삭제, regime 정렬→size_mult 부호 4분면(bull×long=+증액/bull×short=-축소/bear×long=-축소/bear×short=+증액) 단위테스트 신규, FLOOR>0 발화보존 테스트, block_*=안전전용 회귀 테스트 추가. python3 -m pytest tests/ -q 전체 PASS.
- 10) Codex /codex-safety + /codex-quant(둘 다): block_* 안전성분 누락 0·size_mult 부호·FLOOR clip·hard-veto 잔존 0·안전차단 우회 0 교차검증. S0/S1 잔존 시 완료 금지.

## Codex 안전 검증 포인트
- block_long/block_short에서 방향성분(regime/MTF/market_bias) 제거 후에도 안전성분(volatility.block_entry·event_risk.block_entry·stand_down·tier1_event)이 100% 그대로 OR로 남아있는가 — 안전차단 누락 0 확인(confluence.py:345-358)
- has_safety_block SSOT(direction_block.py:20-42)가 여전히 volatility/event/stand_down/tier1을 전부 잡는가 — 방향veto 제거가 안전판정을 약화시키지 않는가
- stand_down(market_bias.posture=='stand_down', aggregator.py:44-48 + confluence:344)이 양방향 hard_block으로 살아있는가 — 시스템리스크/이벤트 severity 전면차단 보존
- regime size_mult의 FLOOR가 엄격히 >0인가 — soft가 size=0으로 사실상 hard-veto가 되는 우회(soft의 hard화) 차단. CRYPTO_COMBINED_MULT_FLOOR 곱셈체인 하한 동작 확인
- regime_side_gate counter→size discount 전환이 fail-CLOSED를 fail-OPEN으로 약화시켰는데, executor.py:1415 코드버그 re-raise(fail-CLOSED) 보존되어 import 드리프트 시 진입이 abort되는가 — 안전 폴백 유지
- kill_switch should_block_entry가 thesis/regime 변경과 무관하게 최종 우회불가 게이트로 남아있는가(bot.py _fire_fn 흐름·risk_engine 최종게이트)
- mainnet 실거래 차단 경로가 어떤 방향로직 변경에도 닿지 않는가 — 공개 GET 마켓데이터만 사용, /order·/account·HMAC 경로 무변경
- thesis_builder D3 soft화가 lookahead/stale carry를 도입하지 않는가 — fire-시점 fresh-recompute(G3) 유지, size_penalty도 fresh 입력 기반
- 36개 엔진 self-block(analysis.block_long/short)이 이제 안전전용 차단만 소비함을 grep 전수로 재확인 — 방향성분이 어떤 엔진에도 잔존 0
- 지지반등 롱 bypass 제거 후 capitulation 가드(support_dip _capitulation_guard:91-93, RSI<30+vol2x+급락)가 falling-knife 방어로 유지되는가 — 방향veto 제거가 패닉진입 방어를 같이 제거하지 않는가

## 대표님 확인
- reversal_entry_gate.py(:65-112)는 keep 판정(추세전환 충돌 기반, regime steady-state 아님). **상시 enforce 이며**(2026-06-22 미러스윕 #11 감사: mode 토글 폐기 확인), confirmed bearish_flip 상황의 지지반등 롱(SupportDip/Wyckoff Spring/LiquidationRecover) 차단 우려는 **carve-out 면제(reversal_entry_gate.py:40-50)로 이미 해소됨** → 도리#1(지지반등 롱 보존) 충돌 없음(구 "현 default observe·enforce 전환 시 검토" 표기 stale 정정)
- engine_profile.py:954-966 regime_verdict observe 기록(CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED)을 완전 삭제할지, 사이징 페널티 입력(secondary 모델 feature)으로 재용도할지 — 학습 trail 가치 vs 도리#6 플래그제거. delete로 잡았으나 사이징 입력으로 살릴 여지 있음
- regime 정렬 score 가중치(α_reg)와 size_mult k·FLOOR·CEIL 구체값 — 도리#2(데이터게이팅 금지)에 따라 cohort/AUC로 튜닝 금지. 기존 in-code 규모(MTF×12, bias×0.35)에 논리적으로 정렬해 고정할 예정이나 정확한 수치는 코드 수정 단계에서 경제박사/퀀트 확정 필요

## 전수 매핑(방향-차단 지점)
- engine/observe/analysis/confluence.py:120-123 | REGIME_BULL(conf high/medium)→block_short=True / REGIME_BEAR→block_long=True (apply_regime_direction_policy 본체) | hard_veto/regime | 판정=delete_hardveto
- engine/observe/analysis/confluence.py:110-124 | apply_regime_direction_policy 함수 전체 — soft 인자로 hard/soft 분기하는 방향 정책 순수함수 | hard_veto/regime | 판정=delete_hardveto
- engine/observe/analysis/confluence.py:96-107 | _regime_direction_soft_enabled() — CRYPTO_REGIME_DIRECTION_SOFT 플래그 리더(hard default, soft/1/true=enforce) | flag/flag | 판정=delete_flag
- engine/observe/analysis/confluence.py:364-366 | _regime_soft 읽어 apply_regime_direction_policy 호출(방향 정책 적용점) | hard_veto/regime | 판정=delete_hardveto
- engine/observe/analysis/confluence.py:360-363 | 장세 정책 주석(hard=bull→숏차단/bear→롱차단, soft=enforce 설명) | comment/regime | 판정=fix_comment
- .env:607 | CRYPTO_REGIME_DIRECTION_SOFT=soft (라이브 런타임 토글 값) | flag/flag | 판정=delete_flag
- CLAUDE.md:731 | CRYPTO_REGIME_DIRECTION_SOFT=hard 환경변수 문서/주석(키스톤 설명 블록) | comment/flag | 판정=fix_comment
- engine/observe/regime/regime.py:14-18 | 봇 정책 주석: bull→숏차단 / bear→롱차단 (모듈 docstring) | comment/regime | 판정=fix_comment
- engine/observe/regime/regime.py:57-65 | RegimeReport.allow_long/allow_short property(bull/range→롱, bear/range→숏) — 방향 허가 표면 | soft_weight/regime | 판정=keep
- engine/execute/execution/regime_side_gate.py:114-119 | counter-trend(up_trend+short / down_trend+long) → side_permission_blocked (RegimeSideResult eligible=False) | hard_veto/engine_side | 판정=convert_soft
- engine/execute/execution/regime_side_gate.py:45-46 | regime_side_gate_enabled() — CRYPTO_REGIME_SIDE_GATE_ENABLED 플래그(default ON) | flag/flag | 판정=delete_flag
- engine/execute/execution/executor.py:1372-1414 | side_permission_blocked 시 ExecutionReport blocked 반환(방향 hard veto enforce 지점) | hard_veto/engine_side | 판정=convert_soft
- engine/execute/execution/regime_side_gate.py:129-134 | 정렬 시 favorability(롱=score, 숏=100−score) 품질 — counter 차단과 별개의 score 변환(가중) | soft_weight/engine_side | 판정=keep
- engine/decide/signal/thesis_builder.py:219-240 | D3 Worst-Pocket: trend_follow ∧ momentum_verdict==block ∧ thesis_misaligned → disq 'regime_block' (fire-시점 veto) | hard_veto/regime | 판정=convert_soft
- engine/decide/signal/thesis_builder.py:158-177 | _thesis_misaligned: 진입 side 가 4h 전체추세 반대(D3 ③ 조건) | hard_veto/regime | 판정=convert_soft
- engine/observe/regime/regime_classifier.py:118-186 | classify_momentum_verdict: up_chop/mid_rvol/tf_mixed/funding_neg → momentum_verdict='block' | hard_veto/regime | 판정=convert_soft
- engine/observe/analysis/multi_timeframe.py:149-157 | DEAD_CAT(short_trend bull+long bear) / BEAR_ALIGNED → confluence block_long(:355) | hard_veto/mtf | 판정=convert_soft
- engine/observe/analysis/confluence.py:355 | multi_timeframe.verdict in {BEAR_ALIGNED, DEAD_CAT} → block_long 합류 | hard_veto/mtf | 판정=convert_soft
- engine/observe/analysis/market_bias/aggregator.py:47-58 | stand_down→양방향차단 / score≥45→block_short / score≤-35→block_long (stand_down=안전, ±score=방향) | hard_veto/market_bias | 판정=convert_soft
- engine/observe/analysis/confluence.py:354,358 | market_bias.block_long / market_bias.block_short 를 confluence block_*에 OR 합류 | hard_veto/market_bias | 판정=convert_soft
- engine/observe/analysis/confluence.py:173-174 | 차단 아님 — multi_timeframe.weighted_score·market_bias.score 를 confluence score 에 가중 합산(소프트 prior 경로) | soft_weight/market_bias | 판정=keep
- engine/observe/analysis/confluence.py:345-350 | hard_block = volatility.block_entry OR event_risk.block_entry OR stand_down OR tier1_event (비방향 안전) | safety/safety | 판정=keep_safety
- engine/decide/signal/direction_block.py:20-50 | has_safety_block / is_directional_block_long — 방향성 vs 안전 판별 SSOT(차단 자체 X, 분류기) | safety/safety | 판정=keep_safety
- engine/decide/signal/support_dip_long_signal.py:77-88,133-136 | block_long(방향성 bear)만 bypass — CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK 토글(default ON) | flag/flag | 판정=delete_flag
- engine/learn/review/reversal_bypass_shadow.py:33-34 | reversal_bypass_shadow_enabled() — CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW 토글(default ON, shadow 기록) | flag/flag | 판정=delete_flag
- engine/decide/signal/wyckoff_spring_signal.py:93-102,229-230 | if analysis.block_long → 방향성이면 shadow 기록 후 return None(self-block, 실발화 0) | hard_veto/engine_side | 판정=convert_soft
- engine/decide/signal/liquidation_recover.py:102-115 | if analysis.block_long → 방향성이면 shadow only(실발화 X) | hard_veto/engine_side | 판정=convert_soft
- engine/decide/signal/breakdown_signal.py:99 | if analysis.block_short: return None (숏 엔진 self-block 대표 사례 — 36개 중) | hard_veto/engine_side | 판정=convert_soft
- engine/decide/signal/{max_pain_pin,funding_flow,session_range_breakout,funding_contrarian,cvd_divergence,momentum_burst,keltner_rsi,vwap_reclaim,donchian_volume_breakout,spot_perp_cvd,wyckoff_utad,basis_extreme_fade,long_short_ratio,crowded_squeeze,fear_greed,...}_signal.py | if analysis.block_long/block_short → return None (총 36개 엔진 self-block — 방향 veto 소비처) | hard_veto/engine_side | 판정=convert_soft
- engine/observe/analysis/confluence.py:71-91,367-371 | _log_regime_direction_block observe 로깅(차단 아님, 계측). CRYPTO_REGIME_DIRECTION_BLOCK_OBSERVE 플래그 | flag/flag | 판정=delete_flag
- engine/decide/signal/engine_profile.py:954-966 | 차단 아님 — regime_verdict/regime_label/regime_block_reasons 진입 ctx 기록(observe, record-only) | flag/regime | 판정=delete_flag
- engine/observe/analysis/confluence.py:96-124 | regime hard-veto: 1d/현추세 BULL(conf high/med)→block_short, BEAR→block_long. _regime_direction_soft_enabled()+apply_regime_direction_policy(). 100%숏 코드근본(B1 라이브 롱차단 7149/숏0). soft 면 면제하지만 default=hard. | hard_veto/regime | 판정=delete_hardveto
- engine/observe/analysis/confluence.py:106 / .env / CLAUDE.md(CRYPTO_REGIME_DIRECTION_SOFT) | hard/soft 토글 플래그(default 'hard'). 대표님 6대도리 #6 '토글 존재 자체 금지' 직접위반. soft 가 옳은거동인데 디폴트 off. | flag/flag | 판정=delete_flag
- engine/observe/analysis/confluence.py:71-93 (_log_regime_direction_block) + CRYPTO_REGIME_DIRECTION_BLOCK_OBSERVE | regime 방향차단 observe 로거(행동 무영향, 계측만). 차단 자체는 안 함. soft/hard mode 필드 기록. hard-veto 삭제 시 함께 정리(soft 분기·mode 인자 dead). | comment/regime | 판정=fix_comment
- engine/observe/analysis/confluence.py:352-357 (block_long = ... multi_timeframe.verdict in {BEAR_ALIGNED, DEAD_CAT}) | MTF 1h/4h/1d 정렬 BEAR_ALIGNED 또는 DEAD_CAT(15m bull·1h bear) 면 block_long. 하락장 지지반등 롱(SupportDip/Wyckoff Spring/LiqRecover)을 죽임 = 도리#1 위반. | hard_veto/mtf | 판정=convert_soft
- engine/observe/analysis/multi_timeframe.py:149-157 (verdict DEAD_CAT/BEAR_ALIGNED 산출) | MTF verdict 산출원(short_trend/long_trend bear → BEAR_ALIGNED/DEAD_CAT). recommendation='block long entries'. confluence 가 이걸 hard-veto 로 소비. verdict 자체는 정보, veto 는 confluence:355. | soft_weight/mtf | 판정=keep
- engine/observe/analysis/confluence.py:358 + market_bias/aggregator.py:49-58 (score≥45→block_short / score≤-35→block_long) | market_bias(us_indices/macro risk-on/off 점수 -100..100)가 score≤-35→block_long, score≥45→block_short. risk-off 매크로가 지지반등 롱을, risk-on 이 저항거부 숏을 죽임 = 도리#1 위반(매크로는 소프트 컨텍스트여야). | hard_veto/market_bias | 판정=convert_soft
- engine/observe/analysis/market_bias/aggregator.py:44-48 (stand_down→block_long=block_short=True) | stand_down posture → 양방향 전면차단. macro_bias.py:107(이벤트 severity)·social_bias.py:36 에서 set. 시스템리스크/이벤트 전면차단 = 비방향 안전블록. | safety/safety | 판정=keep_safety
- engine/observe/analysis/confluence.py:345-350 (hard_block: volatility/event_risk/stand_down/tier1_event) | 비방향 안전 하드블록 — volatility.block_entry·event_risk.block_entry(depeg/halt/systemic/hack)·stand_down·tier1 event. 방향무관 전면차단. 절대 면제금지(도리: mainnet 실거래만 차단이나 이건 시스템리스크 안전). | safety/safety | 판정=keep_safety
- engine/decide/signal/direction_block.py:20-50 (has_safety_block / is_directional_block_long) | 방향성차단 vs 비방향안전차단 판정 SSOT. has_safety_block=②안전만(유지). 재설계 후 ①방향성 성분(regime/MTF/market_bias)이 block_*에서 사라지면 이 분리 자체가 단순화됨(block_*=안전만 남음). | safety/safety | 판정=keep_safety
- engine/execute/execution/regime_side_gate.py:86-134 (evaluate_regime_side → side_permission_blocked) | 추세추종엔진+레짐정렬 시 counter(up_trend+short / down_trend+long)→side_permission_blocked(executor fail-CLOSED 차단). down_trend 에서 trend-follow 롱을 죽임. 단 _TREND_FOLLOWING 만(reversal/support/contrarian 은 legacy=면제). 지지반등롱 엔진은 면제되나 trend-follow 롱은 하락장 차단. | hard_veto/engine_side | 판정=convert_soft
- engine/execute/execution/regime_side_gate.py:46 (CRYPTO_REGIME_SIDE_GATE_ENABLED default ON) | regime_side_gate on/off 플래그(default ON). 방식토글이 아니라 게이트 on/off 라 도리#6 '엔진·게이트 토글 허용' 경계선이나, 방향차단을 끄고켜는 토글이라 재설계 시 거동 고정 필요(soft 로 거동 바꾸면 플래그 정리). | flag/flag | 판정=delete_flag
- engine/decide/signal/thesis_builder.py:219-240 (D3 Worst-Pocket: trend_follow ∧ regime_verdict=block ∧ thesis_misaligned → disq 'regime_block') | fire-시점 키스톤 hard veto. 3-AND(①trend-follow ②momentum_verdict=block ③4h추세 반대)일 때만 REJECT. reversal/support 면제(G2)·정렬진입 보존. = regime 방향성을 '최악포켓'만 제거하는 절제된 형태. 도리#1 '소프트화' 의도와 가장 근접하나 여전히 hard veto. | hard_veto/regime | 판정=convert_soft
- engine/decide/signal/thesis_builder.py:125-155 (_recompute_momentum_verdict) + regime/regime_classifier.py:118-180 (classify_momentum_verdict block 우선) | momentum verdict 산출원(bleed bucket up_chop/funding_neg/mid_rvol/tf_mixed → block). D3 가 소비. verdict 자체는 계측, veto 는 thesis_builder:237. block 우선 precedence. | soft_weight/regime | 판정=keep
- engine/execute/execution/reversal_entry_gate.py:65-112 (side가 confirmed trend-reversal 반대면 block) | 숏인데 confirmed bullish_flip / 롱인데 confirmed bearish_flip → block(enforce). 추세전환 인지 게이트 — 숏의 bullish전환 차단은 도리에 부합(나쁜 숏 제거). 단 confirmed bearish_flip 에선 지지반등롱도 차단가능. trend-reversal 충돌 기반(regime steady-state veto 아님). default observe. | soft_weight/engine_side | 판정=keep
- engine/execute/execution/executor.py:322-325 + signal/regime_engine_gate.py (evaluate_regime_fit suppress) | ADX×vol_state local regime 부적합 엔진 억제(trend엔진+range / MR엔진+trend). 엔진-환경 FIT 게이트지 long/short 방향 veto 아님 — 지지롱/저항숏을 '방향'으로 죽이지 않음. setup 적합성. | soft_weight/other | 판정=keep
- engine/decide/signal/trend_pullback.py:97-98 (if analysis.block_long: return None) | trend-follow 롱 엔진이 block_long 시 self-abort. block_long 의 regime/MTF/market_bias 방향성분이 제거되면 자동으로 하락장 차단이 풀림(엔진코드 무변경, confluence 가 SSOT). 안전성분만 남으면 유지가 정답. | hard_veto/engine_side | 판정=keep
- engine/decide/signal/support_dip_long_signal.py:136-138 + :77-88 (CRYPTO_SUPPORT_DIP_BYPASS_BEAR_BLOCK) | 지지반등 롱 엔진이 block_long 시 bypass(방향성 bear 만 면제, 안전유지). 재설계로 block_long 에서 방향성분 제거되면 이 bypass·플래그 자체가 불필요(block_long=안전만 남아 그냥 if block_long return None 으로 충분). 도리#6 토글 제거대상. | flag/flag | 판정=delete_flag
- engine/decide/signal/{wyckoff_spring,liquidation_recover}.py + review/reversal_bypass_shadow.py + CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW | Wyckoff Spring/LiqRecover 지지반등롱이 block_long 으로 self-block → shadow 기록 후 return None(실발화 X). 방향성분 제거 시 정상 발화하므로 shadow 우회·플래그 전부 dead. 도리#1·#6 대상. | flag/flag | 판정=delete_flag
- engine/risk/risk/kill_switch.py (should_block_entry/exit) + mainnet 차단 + event halt tier1 | 킬스위치 전면 진입차단 + 실거래 차단 + tier1 이벤트 halt. 방향무관 시스템안전. thesis_builder veto 후에도 최종게이트(우회불가, G5). 도리: mainnet 실거래만 차단 + 안전 유지. | safety/safety | 판정=keep_safety
