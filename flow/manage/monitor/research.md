# manage/monitor — 자료조사 · 아이디어 · 감사 (날짜 누적)

> 미러 스윕 #13 leaf. engine 미러 = `engine/manage/monitor/` (preset_safety.py 198 LOC).
> ⚠️ **이 파일은 flat `flow/manage/monitor.md` 를 폴더형으로 이전(2026-06-22 미러스윕 #13)** — ⑤ 포지션관리 running log 누적처.
> ⑤ 설계 SSOT = `flow/manage/manage/POSITION_MANAGE_REDESIGN.md`. 완료보고서 = [plan.md](plan.md).

---

## 2026-06-22 — #13 preset_safety 감사·보완 (자급 read + Codex MCP)

### ① 자료조사 (전략-건강 모니터 SOTA, exa equity-curve trading [#12 누적])
- **equity curve trading**(strategy-health monitor): 전략 자체 성과곡선에 필터 — peak 대비 max-DD 임계 초과 또는 MA 하회 시 *pause/size 축소*, 회복 시 재개. Level1 reduce(50%)·Level2 pause. Monte Carlo 로 임계 보정. → preset_safety 의 "30일 Sharpe<1.0 / 7일 손실<-3% → STOP 권고" 가 이 SOTA 패턴의 *실현*(개념 valid, 단 단일심볼 레거시·구현 broken).

### ② 구조 (engine/manage/monitor/)
- `preset_safety.py`(198) — IMP-034 SOL_CROWN 안전장치2. `evaluate_preset_safety(symbol)` → SafetyVerdict(OK/WARN/STOP/INSUFFICIENT). **권고전용**(자동 .env 변경·주문·SL·kill 0, 로그+텔레그램만). 봇 loop **미배선**(docstring "후속 IMP", CLI `scripts/check_preset_safety.py` 만).

### ③④ 감사 — ⭐**Codex MCP(thread 019eec3a)가 dormant 함수의 실작동 불능 적발**
- **S0/S1 = 0** (dormant·권고전용 — 매칭/주문/SL/kill 영향 0, Codex 확인).
- ⭐⭐**핵심 — pair-matching 실데이터서 완전 broken**: `_get_closed_pairs` 가 **같은 pair_id 그룹핑**(2건 기대)했으나, 실 trade_logger 규약은 **opener.pair_id=closer.id·closer.pair_id=opener.id**(상호 cross-ref, *다른* 값, trade_logger.py:163-164). → 실데이터서 `len==2` 그룹 0건 = **항상 INSUFFICIENT_DATA = silent no-op 안전장치**. 테스트 fixture 가 같은 pair_id 를 양쪽에 박아 은폐. **Codex 실증: data/trade_log.json 647건 → 구 방식 matched 0 vs id-map 313, 수정 후 BTC/ETH/SOL/XRP/BNB STOP 판정 도달**(= 안전장치가 비로소 작동).
- **Sharpe 단위 불일치**: per-TRADE pnl 을 `sqrt(252)` daily annualizer 로 — docstring "일별 P&L 가정" 과 코드 모순.
- **lookahead 미가드**: `close_dt <= now` 상한 부재(미래 ts 포함 가능).

### ⑤⑥ 보완 (적용 — Codex 권고 full fix, dormant=행동안전)
1. **pair-matching id-map 정정**: opener→closer=id_map[opener.pair_id] 역참조 + 상호검증 + **mode 동일성 하드닝**(Codex 권고, IMP-354 cross-venue 정합).
2. **lookahead now-bound**: `close_dt > now` 제외.
3. **daily-agg Sharpe**: 거래별→달력일 집계 후 Sharpe(sqrt(252) 단위 정합), `SAFETY_MIN_DAYS_FOR_SHARPE=5`.
4. **None-format 크래시 방어**(잠재버그 — 새 테스트가 surface): OK reason 이 sharpe None 일 때 "N/A".
- **Codex 재검수(019eec44) ①PARTIAL(mode 하드닝 추가로 해소)·②③④⑤⑥ PASS, 실데이터 작동 실증**. pytest 10 PASS(회귀 3: same-pair_id 미매칭·미래 close 제외·daily 집계).
- ⭐**독립성 실증(또)**: dormant 함수라 자급 감사가 "낮은우선 패스" 할 뻔했으나 Codex 가 *실작동 불능*(0 매칭)을 실증 → 보이지 않던 broken 안전장치 복구.

### 아이디어 / 백로그
- **preset_safety 배선·일반화**(chip 후보): 현재 CLI 전용·SOL_CROWN 단일심볼. equity-curve SOTA 처럼 multi-symbol strategy-health monitor 로 일반화 + 봇 monitor_loop 배선(권고→텔레그램). 임계(Sharpe 1.0·-3%·min-days)는 봇ON 데이터로 보정(design-first-data-last). 단 live_drawdown_monitor·daily-loss 와 중복범위 정리 선행.

---

## (이전) ⑤ 포지션관리 running log — flat monitor.md 에서 이전

### 2026-06-20 (⑤ 착수 — 설계 SSOT POSITION_MANAGE_REDESIGN)
- ⑤ 출구 머신 ~85-90% 빌드(SL/TP/트레일/타임스톱/BE/chandelier/triple-barrier/MFE/불타기 전부 live). "무엇 청산은 완성, 어떻게 결합/라우팅하나가 갭".
- **대표님 비전 갭(grep)**: ZoneScenario 진입 시 populate·persist되나 engine/manage서 structural_*/scenario_type 소비 0 = 시나리오가 Position에 도착해 죽음.
- A' = 소비/라우팅 층(④ thesis_type 평행): 출구 target/SL/무효화/타임스톱을 scenario_type·structural_*로 라우팅.

### 2026-06-20 (⑤ 외부 자료조사 — Exa 6 + GitHub, 시나리오별 출구 라우팅)
1. **stop-edge 비대칭**: MR/fade=타이트 stop이 edge 파괴→넓은 구조SL+time-stop / trend·breakout=2-3ATR·트레일. breakout-as-fade는 MR처럼.
2. **setup별 stop**: 압축돌파=레인지저점 / reclaim=라벨 너머 / post-parabolic fade=거부wick+2R cap.
3. **무효화=setup별 구조 boundary**: 지지종가이탈/레인지복귀/추세선이탈. **무효화↔청산 시차가 EV 30-50% 잠식**. stop 멀리 이동 금지(no-retreat).
4. **sweep-reclaim 출구**: stop=sweep wick 너머, TP1=레인지 반대끝(2-3R), 무효화=sweep zone 재진입.
5. **freqtrade enter_tag→custom_exit/custom_stoploss**: 진입태그 carry→관리 분기 = ⑤-S0a carry→S1/S3/S5 레퍼런스.
6. **time-stop=thesis-confirmation deadline**: 추세형 느슨·fade/MR 빠른 데드라인.
7. **최적정지 이론**(Ekström/MDPI): 최적 출구=entry thesis+경로 의존 → myopic 단일규칙 차선 = 시나리오 분기 원리적 정당화(GBM 가정 prior).
- ⚠️채택주의: RR 수치 전부 문헌 prior(BTC/ETH perp·fee 재캘리), GitHub=아키텍처 패턴만, 학술=원리적 정당화. 출구 primitive 이미 빌드=라우팅 층(신규 출구수학 아님).

### 2026-06-20~21 (⑤-S0a~S3 + P1 구현 — 전부 Codex xhigh S0/S1=0)
- **⑤-S0a**(scenario_type carry, observe-safe 12사이트) `f5cc16d` · **⑤-S1**(scenario_type별 무효화 predicate `invalidated_by_scenario`, 첫 소비자, observe-journal) `87bcd60` · **⑤-S2**(LLM PositionSnapshot 시나리오 주입) `06d5323` · **⑤-S3**(TP enforce, structural_exit_target 을 TP2 reanchor 통합, ratchet-only·SL 무관, default ON).
- **⑤-P1**: invalidated_by_scenario 무효화 reason archetype별 세분(retest_failed/reclaim_failed/band 상실), predicate 동일=발화율 byte-identical, journal label만.
- **다음 carry 슬라이스(observe)**: P2 종가 사이드카(intrabar wick 제거, S4 선결) → P3 CVD manage-time 배선 → P4 retest/sweep 좌표 분리 carry.
- **enforce 게이트(Stage 2·대표님+Codex)**: S4 무효화청산(P2 선결)·S5 구조SL(structural_invalidation>ratcheted SL→set_stop_loss+no-retreat 클램프, MAX_LOSS_R 위, MR=타이트금지). 임계=봇ON cohort 재캘리.

### scenario_type 라우팅 매트릭스 (A′ 본체 — 신규 출구수학 0)
| scenario_type | 무효화(A′) | 출구target | 타임스톱 | 트레일 |
|---|---|---|---|---|
| `""` MR-bounce | band 상실 | 가까운 반대 zone 2-3R | 빠른 deadline | 타이트 |
| breakout_retest/breakdown | retest_failed | structural_exit_target(S3✅) | 느슨 | 느슨 2-3ATR |
| sweep_reclaim | reclaim_failed | structural_exit_target | 빠른(3봉) | 타이트 |
| (공통) 4H MSS flip | 4h_mss_flip(SSOT) | — | — | — |

### 2026-06-22 (Stage1 R6 — W5 monitor 네이밍 정리)
- 조사 결론: `manage/monitor`(preset_safety.py = 전략-건강 STOP 권고모니터)는 **유령 아님** — 테스트 10
  PASS·flow 문서화된 정당한 별개 관심사(전략건강 STOP ≠ manage/manage 포지션 생애주기). 혼동원=네이밍
  유사(monitor↔manage)뿐. `engine/manage/monitor/__init__.py` docstring 에 경계 명시로 W5 해소(로직 변경 0).
- 통합 후보(보류): 봇 monitor_loop 일일 1회 호출(should_run_daily 패턴=data_rollup_loop 동형, 로그+텔레그램
  권고전용=관측-안전). 봇 OFF=즉시가치 0 + live-loop 배선=봇 컨텍스트서 진행 권장 → 후속.

### 2026-06-23 (GATED — ⑤-S4 thesis 무효화 실청산 enforce + W3 RETIRE)
- **W3**: entry_params LLM override = RETIRE(zone-scenario 좌표=entry SSOT). B5 FOMO-치료 재유입·fire-coord
  S0·오귀속 회피. LLM=진입후 관리 전담. bot_app/scan.py:1338 명문화. (ae31741)
- **⑤-S4** (3ccafc1): would_thesis_exit observe→reduce_only 전량청산 enforce. mode 토글
  (CRYPTO_THESIS_EXIT_MODE default observe=byte-identical/enforce, 대표님 활성). Codex /codex-safety xhigh
  S0=0. S1수정: enforce 종가확인(closed_close) 필수→wick 단발 청산 차단(조기컷 방지). _close_full=reduce_only
  +risk gate+kill_switch 경유. S2: THESIS_INVALIDATED taxonomy 추가. S3(구조 TP target)=기존 live(dynamic_tp_reanchor).
- **⑤-S5**(구조 SL enforce)=대표님 GPT-web 수동검수 게이트(최고위험 단일파일)→자율 구현 보류.

### 2026-06-23 (⑤-S5 구조 SL backstop enforce — GPT+Codex 교차검수 완료)
- 5985036: structural_invalidation ∓ buffer×ATR → set_stop_loss(no-retreat) 경유. S4 직후·SL-hit 前.
  catastrophe backstop(buffer 너머=wick-hunt 면역, 자료조사 §2). mode 토글 CRYPTO_STRUCTURAL_SL_MODE
  default observe(byte-identical)/enforce(대표님). buffer 0.5×ATR(env, Stage2 cohort 0.5/0.75/1.0).
- 투트랙 검수: 대표님 GPT 독립검수=조건부승인(S4 보완 catastrophe·buffer 너머·no-retreat 경유·observe 기본·
  cohort buffer 비교). Codex /codex-safety xhigh=S0=0(mainnet/kill/SL loosening/lookahead 0), S2 2건 수정
  (_ssl_would↔set_stop_loss 비정상 cur 계약일치·buffer>0 강제). GPT 지정 6 테스트(LONG/SHORT tighten+reject·
  observe 무변경·S4/S5 경합). 설계 SSOT=S5_STRUCTURAL_SL_ENFORCE_SPEC.md.
- **⑤ 포지션관리 enforce 전부 완료**(S3 TP·S4 thesis·S5 SL). 활성=대표님 mode 플래그. 수치=Stage2 cohort.
