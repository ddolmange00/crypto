# learn/review — 학습·귀속·코호트 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #14 leaf 완료(2026-06-22). engine 미러 = `engine/learn/review/` (~10,000 LOC, 25+ 파일).
> 자료조사·감사 = [research.md](research.md). ★★learning_loop — §6: lookahead=S0, 무조건 Codex+Quant.
> **상태: ✅ 감사완료 — S0(lookahead)=0·S1(survivorship/net-R)=0. 보완 3건(learning-loop 하드닝).**

---

## 1. 목적

**매매 결과를 충실히 수집·귀속·집계해 학습으로 정교화하는 층**(observe/측정/제안 — 자동 파라미터 변경은 ai_native 코어). 핵심 = ①cohort net-R SSOT(reconstruct_positions) ②엔진별 귀속(attribution) ③shadow 가상신호 추적 ④confidence calibration ⑤data 라이프사이클(rollup) ⑥위생 ledger(mistake_ledger) ⑦자가리뷰(daily/weekly).

**불변(§6)**: **lookahead 절대금지**(학습이 결정시점 이후 데이터 소비 = 전엔진 오염 S0). survivorship 방지(fill-artifact/entry-stale/external-close 격리). net-R SSOT(gross 누수 금지).

---

## 2. 구조도 (25+ 파일 — 기능군)

```
engine/learn/review/
├── [cohort net-R SSOT]
│   ├── position_reconstructor.py (750)  ★ reconstruct_positions(net-R)·build_learning_positions(fill-guard)·survivorship 격리 3축
│   ├── trade_logger.py (1435)           BUY-SELL pair/pnl SSOT(opener.pair_id=closer.id 규약)
│   └── epoch_metrics.py (232)           build_id epoch 귀속(시간순)
├── [귀속·캘리브레이션]
│   ├── attribution.py (287)             엔진별 성과 귀속(EXACT decision_id + 인과창 fuzzy)
│   └── confidence_calibration.py (461)  conviction 예측↔outcome 캘리브레이션(인과창 2s grace)
├── [shadow 가상추적]
│   ├── shadow_runner.py (498)·shadow_preset_runtime.py (255)·maker_shadow.py (371)  가상신호 MFE/MAE(ledger-only)
│   └── mfe_path_observer.py (195)        MFE 경로 observe(fail-soft 데몬)
├── [데이터 라이프사이클]
│   └── data_rollup.py (406)             일일 rollup 집계(archival, live consumer 0)
├── [위생·리뷰·제안]
│   ├── mistake_ledger.py (343)          실수 ledger(fill-artifact 위생 = reconstructor 가드 재사용)
│   ├── improvement_proposer.py (420)·small_alt_promotion.py (329)  제안/승격(observe-only, auto-apply 0)
│   ├── daily_self_review.py (641)·weekly_review.py (232)  자가리뷰(read-only/문서)
│   └── response_log.py (187)            LLM 응답 로그(executed=False 제외)
└── [운영]
    ├── self_evolution_scheduler.py      auto-apply 경계(weapon_weights write, default OFF → ai_native 코어)
    ├── critical_data_backup·boot_audit_hook·orphan_closer·llm_trade_reviewer·a5_positioning_observe ...
```

---

## 3. 핵심 알고리즘

### 3.1 cohort net-R SSOT (position_reconstructor.py)
`reconstruct_positions(trades, venue)` → CleanPosition 리스트. **closed 만**(opener.pair_id None→open_partials 제외, P&L 미확정). `r_multiple_net` = (net pnl)/(initial_risk), **진입시점 initial_entry/initial_sl 기준**(진입후 SL 이동 미오염). `build_learning_positions(apply_fill_guard=True)` = 학습 cohort SSOT(전 소비처 경유).

### 3.2 survivorship 격리 3축 (apply_fill_artifact_guard)
①`entry_stale_fake_win`(가짜 0분 TP1)=occurrence 전량제외 ②`external_close_estimate`(추정 외부청산)=occurrence 보존·net_r 제외 ③`is_fill_artifact`(|worst_fill_vs_trigger_bps|>임계)=제외. → 승자만 카운트하는 survivorship 편향 방지([[feedback_learning_panel_hygiene]]).

### 3.3 인과창 lookahead 가드 (attribution·calibration)
decision↔outcome join: `signed = open_ts − decision_ts`, **`−_TS_FUTURE_GRACE_SEC(2.0) ≤ signed ≤ ts_lookback`** — 체결後 로깅된 decision 을 미래 매칭(측정 lookahead)하는 것 차단. outcome(net_r)은 매칭 *후* 만 읽음. (구 120s=2분後 매칭 누설 audit S1 수정됨.)

### 3.4 shadow forward sampling (shadow_runner.py)
가상신호 MFE/MAE = 매 refresh **현재 mark** running max/min(forming-bar/미래 candle 아님). horizon close=경과시간(age≥horizon_min). would_pnl_pct(gross)·**would_net_pnl_pct**(−roundtrip cost) 둘 다 기록. ledger-only(submit=0).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa 학습루프/lookahead SOTA(3대 백테거짓·purged WFA·PBO/DSR·as-of timestamp) → research.md.
- [x] ② 구조매핑 — 25+ 파일 기능군(본 §2).
- [x] ③ 정밀감사 — 자급 3렌즈(attribution+cohort / shadow+calibration+rollup / hygiene+proposer+review) + 리드 직접 read(reconstructor·data_rollup·design doc).
- [x] ④ 검수 — **Codex MCP /codex-quant(§6 강제, thread 019eec66)**: lookahead S0 HOLDS 4축·survivorship/net-R HOLDS + S2 3건 권고.
- [x] ⑤ 보완 — future_grace 단일상수·data_rollup win=net·engine_health 주석. pytest 244 PASS.
- [x] ⑥ 재검수 — Codex 가 3 보완 명시 권고(검수3). grace 양 모듈 2.0 동기.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #14.

---

## 5. 감사보고서 (S0~S3 · 3렌즈 + Codex /codex-quant)

**결론: S0(lookahead) = 0 · S1(survivorship/net-R) = 0** (자급 2렌즈 + Codex 독립확인). review/ 25파일 전부 observe/ledger/proposal(auto-apply 0). 유일 auto-apply=self_evolution(ai_native #15, default OFF).

### ⭐ 보완 3건 (learning-loop 하드닝 — 전부 observe-safe)
1. ⭐**future_grace 단일 상수화**: 구 120s 측정-lookahead 가 2사이트 중 한쪽 미래편집으로 재발할 drift 차단(`_TS_FUTURE_GRACE_SEC=2.0`). anti-lookahead 하드닝.
2. **data_rollup win=net**: gross small-win(비용 후 음수)을 win 으로 세던 낙관오염 → net 기준. archival=행동안전.
3. **engine_health 주석 정정**: get_stats_by_engine 메커니즘 stale(reconstructor 경유), "net-R 와 다름(gross avg_r)" 경고는 유효.

### Codex /codex-quant 독립검수 (thread 019eec66, §6 강제)
검수1 lookahead S0 = **HOLDS**(reconstructor·인과창·shadow·rollup 4축). 검수2 survivorship/net-R SSOT = **HOLDS**. 검수3 = S2 3건 보완 권고(전부 적용). **S0 residual: no, 코어 코드변경(S0/S1): no.** 독립 2차모델이 학습루프(최고위험 §6)를 lookahead-clean 확인 — front-load 가치.

### 백로그
- exit-fill artifact 위생 확장(mistake_ledger) · as-of watermark(purged WFA) · survivorship 노출도 메트릭 · net-R 부트스트랩 CI (전부 observe-safe, 봇ON 후). **#15 ai_native = self_evolution weapon_weights auto-apply 코어 → lookahead 별도 §6 최중량 감사.**
