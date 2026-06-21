# flow/decide/signal — 자료조사·아이디어 (research)

> 코드 = `engine/decide/signal/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).

---

## 2026-06-22 — 미러 스윕 #5 감사 (~86파일, 4그룹 코드감사 + 웹 SOTA)

### 감사 findings (researcher ×4, **전체 S0/S1 = 0** — 성숙·안전)
**A 결합·결정 코어**(engine_profile 96KB·signal_quality·multi_tf_confluence·engine_consensus·entry_evidence·scenario_classifier·registry/roster/lifecycle/base/setup_primitives): S0=0(lookahead clean, forming-drop ON). ⭐**S1 docstring 드리프트**: C-slice 모듈들이 "observe-only/byte-identical/안 읽음"이라 주장하나 ④-D′(커밋 8c648be)가 `apply_evidence_tilt`를 build_entry_decision에 배선 → sq_score/scn_pa/of_state/zstr/conviction 을 favorability 로 읽어 **analysis_score ±5 → fire-grade(차단/사이징) 변경**. 거짓 라벨=감사 오판 위험(Codex 다운 시 자가검수 오도) → **3 docstring 정정**(아래). S2 uncertain: multi_tf count-ladder +30 이중보상(C-1 교체 backlog)·_score_context regime prior(IC 미측정). S3: EngineRegistry 클래스 dead(무해).
**B 게이트**(alt_gate 26KB order-path·sl_basis·seq_quality·regime_preset·tier): **alt_gate 차단로직 부호·SL basis·lookahead 전부 clean**(rvol<min·spread>max·orderflow 대칭·청산 캐스케이드 방향 정확, SL basis=라벨전용). S3 cosmetic: alt_gate `Any` 미import(future-annotations라 무해)·dead TIER_* import. S2: hard-gate default-ON 단위테스트 공백·small-alt 결측=차단 누적(Stage2).
**C 엔진 배치1**(trend_pullback·breakdown·breakout×2·volcon·keltner·support_dip·squeeze·crowd_fade + chart_patterns×7): **SL/TP/entry 부호·lookahead 전 엔진 clean**(이중방어=forming-drop 전TF + 엔진별/중앙 부호가드). 5m forming·chart-pattern lookahead 의심 전부 실코드 기각. S2: session/donchian SL clamp R:R(Stage2)·S3 breakdown funding doctrine-mode(문서화 기보류).
**D 엔진 배치2**(tier1_liq·liq_recover·wyckoff·htf_swing·basis·max_pain·al_brooks·fvg·spot_perp_cvd·funding_flow + multi_tf×8 + alt_specific×5): **부호·lookahead·mainnet경계 전부 clean**(self-fetch=무인증 공개GET only=누수 아님, fade 방향바인딩 데이터원과 교차확인). S2: liq_recover long/short 비대칭(상호배타라 무해, parity note)·S3 FundingFlow 토글 부재(runtime 엔진=의도)·AlBrooks O(N) 재평가(perf).

### docstring 드리프트 정정 (✅ 적용 2026-06-22, observe-safe)
- `signal_quality.py:34`·`scenario_classifier.py:25`·`order_flow_state.py:25` — "observe-only/byte-identical/안 읽음" → "④-D′ tilt 가 favorability 로 읽어 analysis_score ±5 → fire-grade 간접 영향(kill=CRYPTO_ENTRY_EVIDENCE_TILT=0), 라우팅/상태머신/SSOT action 경로 자체는 불변" 으로 정정. **코드 무변경(doc only), 감사 정확성 보호.**
- ⚠️0-A 검증: `entry_evidence.py`(line 1·8-9에 tilt 명시)와 `test_entry_evidence.py`(compute/carry=record-only 기술)는 **이미 정확** → 그룹 A 과지적, 정정 안 함(실코드 대조로 오탐 기각).

### SOTA (CLI exa+jina 심층 — ②의 *남은* 빈 곳, 과적합 회의)
**TOP**:
- **online engine eligibility(regret-balancing/EWMA)** — `engine_eligibility.py`가 현재 batch 정적 맵(eligibility_map.json 고정임계)뿐 → 셀별 net-R 시퀀셜 갱신으로 레짐 적응. Dann AISTATS 2024(realized regret). learning_loop=codex_required. backlog 직교 novelty.
- **consensus 페어상관 *실측*** — `cross_engine_confluence`가 ρ_cross=0.1 하드코딩 prior → `build_engine_corr_map` side_corr 실측을 √N_eff 에 주입(진짜 직교성). **단 결합가중은 Equal/shrunk 유지**(FactSet: Max-IR 최적화결합=OOS 추정오차 증폭=과적합).
- **shapelet 차트패턴**(SIMPC+JISC-Net, arxiv 2509.15040, scale/time 불변) — 룰템플릿 너머. 무거움(ML 파이프라인) → observe feature 라벨만 먼저.
**TIER2**: AlphaForge 동적가중(생성마이닝은 기각)·DoubleEnsemble 샘플가중·PIP+DTW/SAX·matrix profile·RSHR rolling 평가(backtest 단일기간 과적합 회피).
**⚠️핵심 회의(Mt.Gox 실증 link.springer 2025)**: 차트패턴 edge는 2011-14 비효율 초기시장 한정, 저자 명시 "주식/FX TA 가 크립토로 일반화 안 됨" → **오늘날 BTC/ETH 선물에 차트패턴 edge 가정 금지, 방향 setup 으로만 + edge는 cohort 실측**(현 도리와 완전 정합).
**기각**: TA-Meets-ML LSTM "65% 단일기간"(과적합)·generative factor mining(factor zoo)·Pure Max-IR 결합.
출처: Dann AISTATS 2024 · arxiv 2509.15040(shapelet) · springer Mt.Gox 2025 · FactSet signal weighting · mdpi RSHR 2025 (전부 exa/jina CLI).

### 검증 (자급 — Codex 다운)
docstring 정정=doc only(코드 무변경) + 회귀 5597 PASS. 코드감사 4그룹 S0/S1=0(forming-drop 이중방어·부호 전엔진 가드·공개GET 경계). ⚠️모델-독립 아님 — order-path 인접이라 Codex 복구 시 build_entry_decision tilt 경로 교차 권장(현재 observe-safe doc 정정뿐이라 S0위험 0).
