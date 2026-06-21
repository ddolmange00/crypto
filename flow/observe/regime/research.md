# flow/observe/regime — 자료조사·아이디어 (research)

> 코드 = `engine/observe/regime/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).

---

## 2026-06-22 — 미러 스윕 #4 감사(코드 researcher) + SOTA(general-purpose, CLI gh+jina)

### 감사 findings (5파일, S0/S1=0)
- ⭐**regime = 소프트 prior 도리 준수 확인**(최우선축): 5소비처 전부 방향 hard-veto 없음 — `regime_side_gate`=favorability 품질점수(방향대칭, counter-trend veto 폐기), `confluence.block_long/short`=hard_block(volatility/event/stand_down/tier1=비방향 안전전용), `thesis_builder` D3 veto 폐기(verdict=journal만), `regime_policy`→tier=grade 임계만(방향무관), `regime_engine_gate`=ADX×vol 엔진-class 적합성(default observe). 잔존 방향영향=confluence.score 소프트 가중뿐.
- **lookahead 없음**: forming-drop 기본 ON → 모든 regime 입력 closed-only. ADX/Hurst div0·NaN 가드 완비.
- **[S3→수정] dead 방향-veto 프로퍼티**: `regime.py:57-73 allow_long/allow_short/short_tp_mode` = prod 소비자 0(test만), docstring "bull 숏차단/bear 롱차단"=폐기된 도리#1 의도 잔존 → **미래 재도입 함정**. **F-clean 제거**.
- **[S3] `_BLOCK_REGIME_LABELS=("up_chop",)`**: down_chop/flat_chop 미포함(의도적 OQ, §Part2 미측정). observe-only → cohort 후 판정.
- **[S3] docstring 경로 오타**: regime_classifier.py:1 `engine/observe/analysis/` → 실제 `engine/observe/regime/`.
- **역할/중복 판정**: 4모듈 역할 분리 명확, 중복 없음(regime.py bull/range/bear · regime_cell up_chop 라벨 · regime_classifier momentum verdict · regime_policy on/neutral/off — 각 docstring 교차참조로 어휘 구분).

### SOTA (CLI gh+jina 심층 — ⚠️exa 이 서브 컨텍스트선 mcporter 미등록, gh+jina 사용)
**TOP**:
- ⭐**T1 Variance Ratio(Lo-MacKinlay) + Efficiency Ratio(Kaufman)** — ADX-Hurst 2축을 4축 투표로 보강. 폐형식·~40LOC·무의존·lookahead 구조적 불가. **Hurst 단기윈도우 불안정(코드가 max_lag=min(50,n//2)로 우회)을 직접 보완.** backlog 미등재=순수 additive. → **M-1 구현**.
- T2 MSM(Markov-Switching Multifractal) — vol *forecast*(vol_state는 현재값 ATR-percentile뿐). GARCH/FIGARCH 능가·fat-tail 적합·5파라미터. backlog HAR-RV와 같은 슬롯 경쟁.
- T3 Regime Transition Matrix — backlog MI-002, RegimeStateStore에 로깅은 있고 matrix consumer 부재. P̂[i→j] 빈도추정+confidence floor.
**TIER2**: BOCD(Adams-MacKay, ruptures 2043★, hazard 튜닝 민감)·HMM/HSMM 4-state(**filtered/forward-only 강제 — smoothed/Viterbi=S0 lookahead**)·Wasserstein/Signature MMD 클러스터(Horvath-Issa, jump-diffusion 99% vs moment 75%, 계산 무거움 R4+).
**기각**: HMM→LSTM end-to-end(블랙박스·과적합)·TDA persistent homology(학술 hype·소표본 불안정)·GARCH 단독(MSM 대비 열위)·Hyperliquid funding-HMM repo(0★ skeleton 검증불가).
출처: Lo-MacKinlay VR · Kaufman ER · Calvet-Fisher MSM · Adams-MacKay BOCD · Horvath-Issa arXiv:2110.11848 (전부 gh/jina/wiki CLI로 읽음).

### F-clean / M-1 검증 (자급 — Codex 다운)
⚠️ Codex 프로세스 사망 지속(일몰~6/23 인증드롭) → 자급검증(모델-독립 아님):
- **F-clean observe-safe**: 제거 프로퍼티 prod 소비 0(grep 확정, test만) → 행동 무변경. 도리#1 보호(방향-veto 재도입 함정 제거).
- **M-1 observe-safe**: VR/ER = record-only 신규 dict 키, **2축 `trend_range` byte-identical 유지**(기존 소비자 무영향). classify_trend_range 자체가 observe(verdict/사이징 무관, docstring 명시). lookahead 구조적 불가(과거봉 폐형식). div0/var1=0/비양수가격/non-finite → None.
- **회귀 5597 PASS**(+9 VR/ER 단위: ER monotonic=1·zigzag<0.2·flat=None, VR 교번<0.8·degenerate=None, classify 키확장). 모델-독립 교차 없음(S2/S3 observe라 S0위험 0 → 진행).
