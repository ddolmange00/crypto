# flow/decide/grade — 자료조사·아이디어 (research)

> 코드 = `engine/decide/grade/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).
> ⚠️ order-path+risk(등급→레버리지/사이징/SL·TP). gate_policy review_priority.

---

## 2026-06-22 — 미러 스윕 #8 감사 (5파일 등급→레버리지/사이징)

### 감사 findings (researcher, **S0/S1 = 0 — 전부 clean**)
threshold_resolver.py(20KB)·engine_params_store.py(5.5KB)·grade.py(3KB)·seq_thresholds·__init__ + 소비자(leverage_policy·risk_engine·executor·tp_policy·grade_sizing) 전수.

**⭐종합 판정 (전부 정상):**
- **등급↔레버리지 단조성** ✅: score 임계 `A+80>A70>B60`(grade.py:25-27), 분기순서 정확(역전 없음). leverage_policy 전 style 단조(scalp 10/7/5·day 8/6/4·swing 5/4/3, leverage_policy.py:33-43). 사이징 `A+1.20>A1.00>B0.75>C0.0`(grade_sizing.py:32-34). TP 정책도 등급↑→추세추격 강화, Donchian trail ratchet 부호 정상(tp_policy.py).
- **사이징 부호** ✅: grade_factor 곱사슬 양의 단조(executor.py:1951), 음수입력→default, soft cap 2.0, clamp env-gated default OFF.
- **lookahead** ✅ 없음: engine_params writer=오프라인 walk-forward holdout backtest 전용(`run_param_optimizer --persist`, floor pf≥1.2/n≥50), 봇 런타임=read-only 소비+**default OFF**. threshold_resolver=호출자 regime만 사용(자체 미래조회 0), classify_grade=확정 gate_score만.
- **kill_switch 우회** ✅ 불가: grade C-block은 `evaluate_order`(kill 체크 내장, risk_engine.py:214-228) **상류** tightening. grade-pass도 kill 게이트 독립 통과 필수(executor.py:949).
- **engine_params_store = learning_loop 인접**(codex_delegation §6): R10-4 자가발전 폐회로 일부(param_optimizer holdout accept→engine_params.json 영속→threshold_resolver 런타임 소비, env>학습>YAML>baseline). **단 default OFF + 파일부재 no-op → silent 오염 격리됨.** 활성화 시 §6 /codex-review+/codex-quant 무겁게 필요.
- 중복관계: `decide/signal/{grade,threshold_resolver,engine_params_store}`=순수 re-export shim(identity, test 핀). 중복엔진 아님.

### findings (전부 backlog — observe-safe 즉시후보 없음)
5파일 전부 order-path/risk enforce 영역이라 observe-safe 변경 대상 없음(에이전트 확인). 코드 결함 0.
- **[S2 uncertain]** `_VOL_STATE_FACTORS`(threshold_resolver.py:73-79)·`funding_extreme_dynamic`(171) placeholder 수치, **default ON**이라 live grade_min/ATR/funding 임계 영향. 안전방향(고변동→등급 엄격화·SL 넓힘)이나 cohort 미보정 → backlog. 코드 정합성 자체 정상(clamp 80-85 폭주차단).
- **[S3 accepted]** `signal.*` ↔ `grade.*` import 이원화(소비자 혼재, shim identity로 동작 동일). 정리=risk 모듈 touch → backlog(Codex).
- **[S3]** day-row 레버리지(leverage_policy.py:37-39) TBD-data 보간값, day style dormant(live 미유입).

### SOTA (중복 회피)
grade→레버리지/사이징 SOTA = Kelly·vol-targeting·conviction-scaled sizing = **risk/risk 루프(다음)서 다룸** + Kelly 이미 시스템 보유. 여기 중복 검색=낭비(codex_delegation §2.2) → 재실행 안 함. 등급-조건부 사이징 정교화는 risk/risk research 와 공유.

### 검증 (자급 — Codex 다운)
코드 변경 0(결함 없음 + order-path/risk = Codex 게이트). 자가검증=단조성·부호·lookahead·kill우회 전수 확인. ⚠️모델-독립 아님 — engine_params(learning_loop)·vol_state default-ON placeholder는 Codex 복구 시 /codex-safety+/codex-quant 교차 권장(현재 코드 결함 0).

### backlog (대표님+Codex 게이트)
- BL-1 `_VOL_STATE_FACTORS`/`funding_extreme` placeholder cohort 보정(default ON, /codex-quant).
- BL-2 signal.*↔grade.* import 정규화(risk touch, /codex-review).
- BL-3 day-row 레버리지 TBD-data(P2 owner 전환 전 dormant).
- engine_params learning_loop 활성화 시 §6 무거운 검수(현 default OFF).
