# session 2026-07-08 — 손익 비대칭 방식 개편 (루프 이어받기용)

> ## ✅✅ B-0 전부 + Slice 2b 완료·라이브 (2026-07-08 세션3 루프)
> **#1 persona 조임금지**(env→고정) · **#2a pre-TP 구조 트레일**(ATR→스윙) · **#3 Kelly scout 제거+SIZE 노브**
> (+2-lens 적발 상쇄버그 수정) · **2b chandelier ER-적응 트레일**(하드코딩 dict→ER, LLM/ratchet 유지, vol 단일축
> 분리). 각 2-lens REFUTE S0=0. **전체 pytest green.** 봇 재기동 완료(PID 42609, paper, 신코드 라이브).
> ⚠️ 재기동 사고: screen quit 비동기 + nohup 선행 → 순간 2인스턴스 → singleton_guard 로 신봇 exit → 재정리 후
> 단일 클린 재기동(교훈: **kill 확인 sleep 후 relaunch**). 설계=`session_20260708_chandelier_dynamic_trail_design.md`.
> **남은 루프: D(불타기)→E(승격).** forward 실측(payoff/WR/MFE/배율) 누적 시작.

> ### 🔁 다음 세션 루프 시작 프롬프트 (그대로 복붙)
> ```
> /loop 손익 비대칭 방식 개편을 진행한다. session_20260708_pnl_asymmetry_slices.md 큐를
> B-0(env 토글/중복함수 → 코드 교체 시정)부터 B→D→E 순차로. 방식 개편은 env 토글 금지·코드
> 교체(구식 삭제+새 방식 확정)·중복 알고리즘 금지. 각 슬라이스 skeleton-first→조사(file:line)
> →코드 교체→2-lens REFUTE(stop_loss/risk/sizing S0 즉시차단)→pytest→봇 재기동→forward 실측.
> ```

> **다음 세션 루프 진입점.** 대표님 지시: 세션 마무리 + 다음 세션 루프 세팅.
> ⚠️ **핵심 도리(대표님 2026-07-08 재확인):** **방식 개편 = 코드 교체(구식 삭제+새 방식 확정). env 토글로 하지 마라.** env 에는 **개별 무기(엔진)·전략 on/off·전략 파라미터만.** **비슷 기능 알고리즘 중복 생성 금지 — 기존 코드 수정/교체.** ([[feedback_no_env_toggle_for_system_redesign]] [[feedback_redesign_doctrine]] 핵심5 #3)
> 원 진단 = `session_20260707_pnl_asymmetry_diagnosis.md`. 메모리 = `project_pnl_asymmetry_surgery.md`.

## ⚠️ B-0 (최우선 시정) — 내가 env 토글/중복 함수로 잘못한 것을 방식 교체로 전환

이번 세션에서 **도리 위반**한 3건을 코드 교체로 바로잡는다. (봇은 현재 이 잘못된 env 상태로 라이브 중 — 시정 후 재기동.)

1. **persona SL 조임 방식 교체** [현: `CRYPTO_PERSONA_SL_WIDEN_ONLY` env 토글 = 위반]
   - 시정: env 토글 **제거**. `persona_classifier.py:apply_persona_to_signal`의 SL 재산출 방식 자체를 교체 — persona 는 SL 을 **좁히지 않는다**(구조 스톱 존중)를 코드로 확정. widen-only skip 분기를 토글 없는 고정 거동으로. 관련 테스트도 env 전제 제거.
   - `.env`의 `CRYPTO_PERSONA_SL_WIDEN_ONLY` 줄 삭제.

2. **트레일 방식 교체(중복 함수 제거)** [현: `compute_structural_trail_candidate` 새 함수 = 중복]
   - 시정: 새 함수 방식(fallback 병존) **폐기**. 기존 `pre_tp_profit_trail.py`의 ATR mark-추종 계산(`mark∓ATR×mult`)을 **구조(스윙로우) 방식으로 교체** — ATR 방식 삭제. `chandelier`(TP1후)도 동일 교체(ATR recent_high−ATR 방식 삭제 → 구조). `_swing_extreme`(공용 스윙 SSOT 추출)은 유지 가능(중복 아닌 SSOT). `compute_structural_trail_candidate`는 pre_tp/chandelier에 직접 녹여 없앨지 판단.

3. **배율(Kelly scout 나선) 방식 교체** [현: `CRYPTO_COMBINED_MULT_FLOOR`/`MAX_RISK_PER_TRADE_PCT` env = 위반]
   - 시정: env 밴드 **제거**. 배율이 죽는 근본 = `kelly_sizing.py` scout floor 0.125 soft 나선(음수 edge→1/8 고정). 이 **사이징 방식 자체를 코드로 교체**(나선 제거/재설계). env FLOOR 우회 아님.
   - `.env`의 `CRYPTO_COMBINED_MULT_FLOOR`·`MAX_RISK_PER_TRADE_PCT` 줄 삭제.

> **판정 필요(다음 세션 착수 시):** 위 3건은 스톱·트레일·사이징의 **방식 개편**이다. 착수 전 "구식 방식 백업+삭제 → 새 방식 확정" 원칙으로, 기존 primitive 재사용 vs 교체를 file:line 근거로 먼저 판정(중복 재생성 금지).

## 이번 세션 완료 중 유효한 것 (방식 교체와 무관하게 남길 것)

| 항목 | 상태 |
|---|---|
| **[A] risk_submit 과차단 버그 근본해결** | ✅ 유효 — `build_risk_context`가 전 포지션 mark 공급(코드 수정, env 아님). safety S0=0. IMP-364 불변. **이건 env 토글 아님 = 정당.** |
| 진단 데이터 | payoff 0.68·EV −0.245R, 스톱거리 코호트, 배율 combined_mult 0.068 붕괴(Kelly scout 0.125), leg2 체결0 — 전부 실측 확정 |
| `_swing_extreme` 스윙 SSOT 추출 | 구조 방식 교체의 공용 도구로 재사용(중복 아님) |

## 남은 방식 개편 큐 (B-0 시정 후)

각: skeleton-first → 조사(file:line, 기존 방식 백업+삭제 판정) → **코드 교체(env 토글 금지·중복 금지)** → 2-lens REFUTE(stop_loss/risk/sizing) → pytest → 재기동 → forward.

- **B (구조 기반 트레일 방식)**: B-0 #2 로 pre_tp/chandelier ATR 방식 → 구조 방식 교체. 대표님 처방="초기 크게→밑에서 새 지지선(5m/15m 스윙로우·거래량·이평) 형성 확인되면 그 위 적당 버퍼로 끌어올림, 팍 쪼임 금지". position_monitor 에 candles 배선 필요.
- **D (불타기/pyramiding)**: 별개 기능. 대표님 정의=모든 포지션 수익중+추세건강+뉴스우호+**살짝 꺾였다 반등확인**→추가. dormant `pyramiding_engine`/`evaluate_addon` 교체·활성(중복 재구현 금지). 2차진입(평단 아래 스케일인)과 별개.
- **E (단타→스윙 승격)**: 타점·추세·수익 좋으면 스윙 전환+동일 관리. `promote_to_swing` 기존 코드 확장.

## 실측 대기
봇 forward → payoff/WR/스톱거리/leg2 fill. **단 B-0 시정(env→코드 교체) 후 재기동해야 정합** — 현 env 토글 상태 측정은 과도기.

## 루프 실행 가이드 (다음 세션)
1. 이 파일 + `project_pnl_asymmetry_surgery.md` 읽기.
2. **B-0 시정 먼저**(env 토글/중복 함수 → 코드 교체) → 재기동.
3. B → D → E 순차, 각 방식 교체(env 금지·중복 금지) + 2-lens + pytest.
4. 재기동(nohup): `kill <PID>; CRYPTO_LOG_FILE=/tmp/cryptobot.log nohup python3 -u bot.py > /tmp/cryptobot.out 2>&1 &`

---

## 🔁 루프 진행 로그 (2026-07-08 세션3)

### ✅ B-0 #1 — persona SL 조임금지 (env 토글 → 고정 거동) — 완료
- `persona_classifier.py`: `CRYPTO_PERSONA_SL_WIDEN_ONLY` 토글 **제거**, 조임거부를 무조건 고정 거동으로.
  `CRYPTO_PERSONA_MAX_SL_PCT`(sane 바운드 5%)는 *파라미터*라 존치(방식 아님).
- 테스트 6건 교정(test_imp087_persona_router.py): 구 `=0` narrowing 검증 3건 → 자살스톱으로 persona 통과 격리,
  `=1` 3건 → 무조건 거동. **.env 라인 없음**(코드 default 였음).
- 2-lens REFUTE: S0/S1=0. 부호(long/short narrower)·degenerate 입력 전부 교정방향 확인(rejected).

### ✅ B-0 #2(=B) pre-TP 트레일 — ATR mark-추종 → 구조 스윙로우 교체 — 완료
- `pre_tp_profit_trail.py`: 구 `mark ∓ ATR×mult` **삭제**(`_atr_mult` 함수 제거) →
  `structural_stop.compute_structural_trail_candidate`(스윙극값 ∓ ATR버퍼, _swing_extreme SSOT 재사용).
  `candles` 인자 추가. 캔들 부족/None → no-op(ATR fallback 없음 = 방식 교체).
- 배선: `position_monitor.check_and_act(candles_by_symbol=...)` 추가 → `bot_app/loops.py` 가
  `_monitor_snaps` candles_15m 공급(추가 fetch 0).
- 테스트 전면 재작성(test_pre_tp_profit_trail.py 12건) + hybrid freeze 테스트 candles 실공급(false-comfort 제거).
- 2-lens REFUTE: S0/S1=0, lookahead 없음. 부호·buffer 방향·favorable_r gate·ratchet no-retreat 전부 PASS.
  S3 fold 완료: position_monitor 주석 갱신 + candidate<mark 단정 테스트 추가.
- **전체 pytest 그린(exit 0).**

### ⚠️ B-0 #2b·#3 — 대표님 2026-07-08 답변으로 **범위 재정의**(단순 시정 아님 = A→A' 재설계)

**Q1 chandelier(=2b) 답변:** 기존 폐기 아님 — 괜찮은 아이디어는 쓰되 **A→A'로 갈아엎기**.
"LLM 동적 실시간 관리는 좋다(유지). 지금이 하드코딩식이고 수익 안 나면, **진짜 동적으로 시장파악·
심볼 정보데이터 파악으로 작동하는 구조**로 바꾸되 **LLM 이 판단에 참여하는 방식은 유지**."
→ chandelier ATR-mult 하드코딩 heuristic 을 **데이터/시장 기반 동적 trail(LLM 참여)** 로 A' 재설계.
peak-anchor·ratchet·vol_state·exit_profile 의 좋은 뼈대는 유지, 하드코딩 mult 산정을 동적화.
= 별도 설계 슬라이스(skeleton-first→투자조사→설계문서→구현→2-lens). pre-TP 는 이미 구조 교체 완료.

**Q2 Kelly(=3) 답변:** env `SIZE` 변수(1~100 스케일, **현재 구조=10**) 신설 →
스케일업 가능(대략 20배까지 OK). **핵심 통찰: 시드 비율이 병목이 아니다** —
"계속 마이너스면 안전비율이어도 마이너스, 정확한 진입·정확한 포지션관리면 크게 넣어도 더 번다."
→ (a) 0.125 scout 나선 붕괴 **제거**(combined_mult 원천 붕괴 차단), (b) .env `CRYPTO_COMBINED_MULT_FLOOR`·
`MAX_RISK_PER_TRADE_PCT` 밴드 **삭제**, (c) env `SIZE` 파라미터 노브 신설(1~100, default 10, 선형 스케일).
⚠️ 하드 안전캡(kelly_max_pct·notional·leverage·심볼제한)은 불변 유지 — SIZE 노브가 이를 못 뚫게 가드.
= 다음 슬라이스(S0-인접 사이징 = skeleton-first + 2-lens 필수).

### ✅ B-0 #3 Kelly — scout 나선 삭제 + SIZE 노브 — 구현 완료(2-lens 대기)
- `kelly_sizing.py`: eighth-Kelly scout(base×0.125 나선) **삭제** → 음수/zero-win/sub-fb edge = **중립 base**
  (`neutral=min(fb,cap)`). `kelly_scout_fraction()`·`CRYPTO_KELLY_SCOUT_FRACTION` 제거. 死의나선(0-fill)은 fb>0 로 방지.
- `config/settings.py`: env `CRYPTO_SIZE_SCALE`(1~100, default 10) → `size_scale=clamp/10`[0.1,10], default 1.0.
  property `effective_max_risk_per_trade_pct = base × size_scale`. validate: base≤5% 불변 + size_scale∈(0,10].
- **SSOT 일관**: executor 4곳(754/892/2146/2358) + risk_engine 2곳(637/725) `base→effective` 교체
  → SIZE 가 사이징·검증 cap 양쪽 일관 반영(이원화 방지, risk_engine 과차단 없음).
- `.env`: `COMBINED_MULT_FLOOR`·`MAX_RISK_PER_TRADE_PCT` band-aid 삭제(base→settings default 0.015).
- 테스트: kelly scout 5건(test_kelly_sizing 3 + test_safety_invariants_property 2) → neutral base(0.02) 갱신.
  sizing 스위트 그린. default SIZE=10=1.0× → effective=base(byte-identical 배선).
- ⚠️ **효과**: scout 제거만으로 combined_mult 붕괴(0.068) 해소 → "$5 P&L" 근본 해결. SIZE=10 이 baseline,
  대표님이 CRYPTO_SIZE_SCALE 로 스케일업(최대 100=10×). base 0.015 는 settings default(0.025 band-aid 제거).
  하드 레일(notional·청산버퍼·leverage·kill)은 effective 하류 별도 enforce — SIZE 로 못 뚫음.

### ✅ Kelly 슬라이스 2-lens REFUTE + 버그 수정 (2026-07-08)
- **safety+quant 둘 다 동일 S2 적발(수렴)**: SIZE 노브가 **kelly-ON(기본)에서 자기상쇄** → 무효.
  근본 = kelly base(executor 2146)를 effective 로 뒀는데 `kelly_factor=risk_pct/base` 이고 risk_budget
  (2358)이 effective 를 곱함 → size_scale 분모·분자 **상쇄** → risk_budget=equity×risk_pct×rest(≤5% 고정).
- **✅ 수정**: executor 2146 kelly base 를 **unscaled** `max_risk_per_trade_pct` 로 되돌림(effective 아님).
  → combined_mult(kelly_factor)이 size_scale 불변 → risk_budget 이 effective(2358)로 **실제 선형 스케일업**.
  risk_engine cap(637/725)도 effective 라 대칭(SIZE 로 qty·cap 동반 스케일, notional/청산이 실현 상한).
  2146 에 재-introduction 방지 주석 lock(§3-J).
- **✅ 회귀 테스트 추가**(reviewers 필수 지적): `test_size_scale_scales_budget_and_combined_mult_invariant`
  — (1) combined_mult size_scale 불변 (2) _position_size 3× 스케일. 구 버그면 cm3=cm1/3 로 실패 = 진짜 가드.
- S0/S1=0, lookahead 없음. **미해소(forward-watch)**: scout 삭제로 음수-edge 사이징 8×(0.1875%→1.5%) —
  daily3%/consec3/kill 로 bound 확인, 단 -EV 게이트(RR<1/coord/min_sl) 실효를 forward 로 확정 필요(§3-J).

### 🔭 Slice 2b (chandelier A' 동적) — 지형 매핑 완료(researcher), 설계 대기
현행 mult 4단 체인(전부 하드코딩 heuristic): ①env base 3.0(get_atr_mult) ②engine/style dict
(exit_profile.py:30-64, 주석이 "직관" 자인) ③D6 vol factor(chandelier_vol_factor) ④LLM override
(resolve_position_mult, IMP-121 trail_atr_mult). **LLM 참여 배선 이미 존재**(action_executor.py:561 setattr
→ chandelier_stop.py:92 consume). **핵심 지형 3**: (1)비대칭 봉합=pre-TP1 은 structural 전환됨, post-TP1
chandelier 는 peak-anchor+하드코딩 mult 로 남음 (2)배선 gap=candles/trend 사이드카가 틱 내 가용하나
chandelier 호출(position_monitor.py:1489)엔 미전달 (3)재사용 우선=vol/style/structural/LLM 4축 primitive
전부 존재→신설 없이 확장. **불가침 뼈대**: update_position_sl_ratchet no-retreat(chandelier_stop.py:174-209).
⚠️ lookahead 주의: 동적화가 forming 15m 봉 스윙 쓰면 S0 — 마감봉 확정 필요.

### 남은 것
1. **Slice 2b (chandelier A' 동적)** — 위 지형 기반 설계문서 → 구현(candles/regime 배선 + 하드코딩 dict →
   데이터 유도 + LLM 참여 강화) → 2-lens. exit_profile 하드코딩 배수 치환이 핵심.
2. B-0 전부(#1·#2·#3·2b) 완료 후 → **봇 재기동** → forward 실측(payoff/WR/leg2/배율).
   재기동: `kill <PID>; CRYPTO_LOG_FILE=/tmp/cryptobot.log nohup python3 -u bot.py > /tmp/cryptobot.out 2>&1 &`
