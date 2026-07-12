---
type: research
status: in-progress
updated: 2026-07-12
campaign: trade-rebuild Wave 4
component: learn
basis: [whitepaper/07_learn.md, flow_V2/README.md, .claude/rules/review_stack.md §5]
---

# Wave 4 — 07_learn 조사 (이중트랙) — 최중검수 규율(lookahead=S0)

> 상태: 외부 트리아지 ✅ · 외부 웹(정제 질문 3건) 🟠 · 내부 전수 지도 🟠.

## §A. 외부 트리아지 (2026-07-12 — 백서 §2-2 기조사 확정 + 갭 판정)

- **기조사 확정(재조사 금지)**: 3대 백테 거짓·purged WFA·텍스트 lookahead·PPO alpha weighting·bandit(Thompson/LinUCB/EXP3, Huo&Fu)·**DSR·PBO/CSCV**(Bailey&LdP)·**CPCV·purge·embargo**(LdP Ch.7/12, embargo≈0.01T)·**Bühlmann k=EPV/VHM·Beta-Binomial·Stein**. 내부 실측 확정분: conviction AUC 0.49·calibrate 기각·k̂ 미식별·un-gate 유지·attribution 2-pass(EXACT+FUZZY) 견고.
- **진짜 갭 3건(웹 조사 진행)**: ①hierarchical 다수준 pooling(엔진⊂전략⊂regime — by_strategy 축 data_rollup.py:295-309 토대 실존) + EB 초모수 추정 ②온라인 감쇠(half-life/forgetting — learn층 조사 0건 실측, R3 γ=0.99/일은 백서 자인 "보수적 이식·문헌 정박 없음") ③**SPA/White RC·FDR(BH)·Harvey-Liu haircut = 전 코드·문서 미조사 확정**(유일 등장 = LLM 프롬프트 1줄, Bonferroni는 CI폭 전용 — suppression 임계 미적용).
- **경로 드리프트 실측**: 백서 §1.4.2 win_prior 참조 = 구경로(부재) → trade/entry/win_prior.py 정정 대상(정오표). learn층 참조는 유효.
- **미배선 실측**: estimate_shrink_k_epv_vhm 프로덕션 호출 0(백서 R1/M2 통일 대상) · shadow would_pnl 학습 입력 0(백서 D2 일치).
- 갭 ④CPCV·⑤lookahead = 이론 covered — Wave 4 **구현 슬라이스**(M4·§1.5 강화)로만 남음.

## §B. 내부 코드 지형 전수 조사 (opus researcher, 2026-07-12 — 전 file:line 실코드 검증)

### B-1. 인벤토리(요지)
- **net-R core**: position_reconstructor(894 — reconstruct:340·build_learning_positions:759·fill_artifact_guard:691) · trade_logger(1553 — 모듈 log_trade:94/인스턴스:930·r_history:706/1529) · ledger_venue(:85 venue boundary) · engine_health(:49→win_prior:190 라이브 소비) · data_rollup(:236, by_strategy 축 소비자 부재) · attribution(:131 2-pass 인과창) · mistake_ledger(record-only advisory) · shadow_runner(학습 미입력) · codec(:116/:133).
- **feedback**: self_evolution(938 — WFA 게이트:605) + scheduler·weapon_weights_store(scan.py:763 소비)·threshold_advisor/auto_apply(후자 dead).
- **learn→entry seam**: trade/entry/{win_prior,kelly_sizing}가 engine_health·ledger_venue 상향 import(이주 금지 — 소비자).
- **hand-join 우회 없음**(전부 reconstructor 경유). 함정 2: get_stats_by_engine=gross 반환(주석 lock만)·_compute_pnl_pct=row-level 수동.

### B-2. 결함 6종 위치 확정
| # | 결함 | file:line | 판정 |
|---|---|---|---|
| ① | engine_health keying 붕괴 | engine_health.py:81(signal만) vs data_rollup.py:308(source_engine 복원) — win_prior:204 원엔진 조회와 불일치 → 시나리오 발화 실측 영구 미반영 | accepted(거동변경 슬라이스) |
| ② | dual-lock trade_log RMW | 모듈 _LOG_LOCK:50(exit_accounting:67·scan_helpers:81 사용) vs 인스턴스 _lock:843(bot 싱글톤) — 동일 파일 상호배제 없음 = lost write 가능 | accepted(**이주 전 선봉합**) |
| ③ | R-4 codec 3-in-1 | (a)미등록 ≤2자 키 충돌 오복원 codec:123-128 (b)iter 크래시=현행 미발견(재검) (c)'floor' 이중 스탬퍼 basis.py:15-17(entry_distance_floor vs stops.py:195) | accepted(스키마 — 이주 동반) |
| ④ | entry_trade_style/entry_score 소비 부재 | 생산만(trade_logger:222/:1077) — reconstructor carry 없음(:580 trade_style만) | accepted(소비 배선 슬라이스) |
| ⑤ | r_history 스택 orphan | trade_logger:706/:1529/:615/:578-703 전부 소비 0(E6 kelly 삭제 여파) + **백서 §1.4.3 stale** | accepted(via-negativa) |
| ⑥ | partial pnl full-qty 라벨 | trade_logger:404-418 — row 라벨만 과대, 학습 net-R은 reconstructor cq 기반 = 무오염 | accepted(S3 표시 정합) |

### B-3. lookahead 표면 전수(신규 표면 미발견 — 방어 6지점)
attribution 인과창(−2.0s~900s, :107-111·상수 :128 = calibration :155 공유) · WFA purge/embargo(self_evolution:639-663, oos=cut+24h) · shadow MFE/MAE(running mark만) · p_win TTL 300s(과거 실현 기반 — 최대 300s stale) · rollup final-close KST 배정 · reconstructor init_entry/init_sl 불변 기준.

### B-4. 이주 경계·순서 제안
- learn 소유 = 상기 전부. infra 잔류 = trade_journal/trade_log_reader(순수 I/O — replay·dashboard 공유). manage 생산 잔류 = response_log append·스탬프 생산자.
- **슬라이스 순서(researcher 제안·lead 채택 예정)**: ②dual-lock 선봉합 → net-R core byte-identical 이주 → ⑤via-negativa+④소비 배선 판정 → ①keying(거동변경 — 오프라인 검증) → ③codec/floor(스키마 동반).
- 미확인: weekly_review 경유·codec iter 실경로 — 슬라이스에서 재검.

### B-5. 테스트 커버(27파일) 갭
dual-lock concurrent 회귀 0 · codec 충돌 negative 0 · ④ 소비 테스트 부재(소비자 부재라 당연) · test_kelly_feedback가 orphan 경로를 붙잡고 있을 가능성(제거 시 동반 정리).

## §C. 외부 웹 조사 — 정제 질문 3건 (2026-07-12, 다출처+1차 PDF 원문 교차)

### C-1. Q1 계층 pooling (합의)
- 다수준 partial pooling = 소표본 총 MSE 최적(Efron-Morris·rstanarm·CAS hierarchical credibility). positive-part 클립 필수. **최상위 그룹 소수(3~5)면 분산성분 붕괴 주의** → 우리 구조(regime 3~4)는 full 계층 MLE보다 **문헌 prior 고정 + credibility 하이브리드**(현 SHRINK_K 틀 확장)가 안전. 수치 k = 문헌 부재(실측 캘리브레이션).

### C-2. Q2 온라인 감쇠 (⭐γ=0.99 반증)
- **γ는 상수가 아니라 변화율 함수**: 할인 TS 최적 γ = 1−√(B_T/T)(Qi&Wang 2023 arXiv:2305.10718 Cor.1 원문 확인) · 할인창 ∝ √(정상구간 길이)(Garivier&Moulines 2011). **백서 R3의 γ=0.99/일 = 문헌 정박 없음 + 유효창 100(half-life 69기간) = 정상구간 ~4,800기간 가정과 등가 = 과도히 긴 기억 개연성.** 단위(일/거래) 명시 필수. 권고: 정상구간 L 실측 → γ ≈ 1−1/√L(L=100거래 → γ≈0.90). 승률 전용 half-life 문헌 = 부재.

### C-3. Q3 다중검정 (합의)
- 역할 분담: SPA/RC=FWER(챔피언 1개)·FDR(BH/BHY)=검정력↑ 다양화·DSR/PBO=시도수 흡수 연속 감액 — **상보(대체 아님)**. 다수 엔진 동시 운용 = DSR/PBO 1차 게이트 + FDR 2차 렌즈.
- **N 집계 규율(load-bearing)**: 명시+암묵 시도 전부·연구자는 N 과소평가 경향(HLZ 원문)·상관 엔진군 = 유효 N 감소(**우리 ρ̂ 상관맵 재사용 가능**). 승격 허들 t≥3.0(HLZ RFS 2016)·haircut 비선형(50%=근사). 소표본(n 30~300) 최적 방법 실증 = 부재 — DSR 해석적 근사(√(2lnN))가 부트스트랩형보다 견고, 임계는 margin 넉넉히.
- 원문 추출 보존: tool-results/{ds_ts,harvey_liu}.txt.
