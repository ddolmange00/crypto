# IMP-376 — 동적 파라미터 통합 맵 (구현 준비)

> 작성: 2026-06-06. 주인님 2차 /goal("시장에 따라 그때그때 동적으로 수치 바꿔가며" + 진입 엣지/승률).
> 목적: 전문 엣지 연구(pro-edge-research 워크플로) 결과를 **이 코드베이스에 자연스럽게 녹일** 통합 surface 사전 매핑.
> 연구는 "어떤 엣지"를 찾고, 본 문서는 "어디에 어떻게 동적으로 붙일지"를 확정한다.

## 0. 동적화 인프라 (직독 검증 2026-06-06)

| 레이어 | 파일 | 역할 | 동적화 상태 |
|---|---|---|---|
| **threshold_resolver** ⭐ | `engine/decide/signal/threshold_resolver.py` + `config/profiles/tier_thresholds.yaml` | `resolve(symbol, style, regime)→profile`(vol_mult/atr_sl_mult/rsi_long/grade_min 등). YAML SSOT. `CRYPTO_TH__<KEY>` env override | ✅ 가동 — 단 **regime 3셀(on/neutral/off)**만 |
| macro_regime_provider | `engine/macro_regime_provider.py` | regime SSOT, `MacroRegimeSnapshot`(7-state: risk_on/off/range/trend_up/down/high_vol/low_vol) | ✅ 7-state 산출 |
| snapshot.regime 주입 | `engine/observe/scanner/market_data.py:376` `_resolve_market_regime()`, `bot.py:527` | 엔진이 받는 regime cell | **7-state→3셀 축약**(granularity 손실) |
| 엔진 소비 | breakdown/cvd/vwap/momentum/elliott/wyckoff 등 `_resolve_th(symbol, style, getattr(snapshot,'regime','neutral'))` | 동적 임계 적용 | ✅ 다수 엔진 사용 |
| scenario LLM | `engine/learn/ai_native/scenario_analyzer.py` | regime별 weapon_weights/trigger_weights/tier_multipliers | ✅ LLM 동적 |
| 적응형 청산 | IMP-356~360: pre_tp_giveback/tp_downward/adaptive_time_stop/chandelier/dynamic_tp_reanchor | 보유 중 동적 SL/TP | ✅ (일부 observe) |
| regime preset 전환 | `engine/decide/signal/regime_preset_selector.py` (IMP-021/099) | regime별 엔진 프리셋 스위칭 | ✅ |

> ⚠️ 정확성 보정(직독): 시스템은 **이미 상당히 동적** — `threshold_regime`(macro_regime_provider 가 7-state→3셀 축약 노출) × **12 파라미터**(rsi_long/short·ema_pullback·vol_mult·atr_sl/tp1/tp2·grade_min·adx_min·adx_block·confirm_candle·max_open·corr_rho) × 3tier × 2style = **216 동적값**(`tier_thresholds.yaml`). 따라서 갭은 "정적→동적"이 아니라 **추가 동적축·신규 엣지·승률게이트**(아래).

## 1. 동적화 핵심 갭 (주인님 테마 정조준)

1. **regime granularity 3→N**: 가장 큰 갭. threshold_resolver YAML 이 on/neutral/off 3셀 → macro 7-state 의 정보가 진입임계 동적화에 안 쓰임. high_vol vs low_vol, trend vs range 가 같은 셀로 뭉개짐. → **YAML 셀 확장 + 7-state 직매핑**(또는 vol/funding/session 축 추가).
2. **정적 상수 잔존 엔진**: 일부 엔진은 SL/TP geometry·RVOL·age 임계를 하드코딩(resolve 미사용). → resolve 로 이관(동적화). (연구 synthesis 가 구체 target 지목)
3. **동적 축 부족**: 현재 동적축 ≈ regime(추세성) 중심. **변동성(ATR percentile)·유동성(스프레드/OBI)·funding 극단·세션(시간대 RVOL)** 축이 임계에 덜 반영. → 다축 동적화.
4. **진입 컨플루언스(승률)**: "100/100 손절" 방지 = 진입 품질 게이트. regime 부적합 진입 차단 + 다중엣지 컨플루언스 점수. (연구 confluence_winrate)

## 2. 통합 전략(자연스럽게 녹이기)

- **신규 엣지 = 기존 패턴**: `evaluate(snapshot)→TradeSignal` 엔진 + `_resolve_th` 동적임계 + default OFF → paper 관측(SupportDipLong 선례).
- **동적 파라미터 = threshold_resolver 확장**: 하드코딩 대신 YAML 셀 + `resolve()`. 새 동적축은 resolve 인자/키 확장 or 별도 modifier.
- **regime 다양화 = macro_regime_provider 소비 강화**: 7-state(+vol/funding/session)를 cell 키로.
- **승률 = confluence + regime-fit 게이트**: 진입 전 다엣지 정합 점수, regime 부적합 페널티.
- **검증**: 회귀 0, Codex(signal/risk/learning), 백테=고TF only, 분/스캘프=testnet 관측, 과적합 경계. observe→enforce.

## 3. 구현 우선순위 (연구 synthesis 로 확정 예정)
연구 워크플로 `pro-edge-research` 의 `top_implementations` + `dynamic_param_upgrades` 가 본 맵의 §1 갭과 결합되어 우선순위 확정. 예상 1순위 = regime granularity 확장(가장 광범위 동적화 효과) + 다축(vol/funding/session) 동적임계.
</content>
