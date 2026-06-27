# ⑤-S5 — 구조 SL enforce 설계 스펙 (대표님 GPT 검수용, 2026-06-23)

> 투트랙(대표님 지시): **이 문서 = Claude 웹/GitHub 자료조사 + 설계** → **대표님 ChatGPT 웹 독립검수** →
> sign-off 후 Claude 구현. S5 는 설계 SSOT(POSITION_MANAGE_REDESIGN.md:69,77)가 "최고위험 단일파일 →
> GPT-web 수동검수 권장"으로 못박은 유일 항목. 모델-독립 검증이 핵심(서브에이전트=맥락독립이지 모델독립 아님).

---

## 0. 목적 / 한 줄
시나리오 **구조 무효화선(structural_invalidation = ZoneScenario.structural_sl, 진입 시 carry)**을 *하드 SL*로
실집행하되, **no-retreat lock(tighten-only) 경유만 — ratcheted SL 을 절대 안 넓힘**. 빠른/갭 무브가 15m 종가
*전에* 구조선을 관통하는 파국을 막는 backstop.

## 1. ⚠️ 핵심 설계 질문 (GPT 검수 1순위) — S4 와 중복인가, 보완인가?
방금 구현된 **S4(thesis 무효화 실청산, `3ccafc1`)**: 종가확인(closed_close=15m 마감) 으로 structural_invalidation
*이탈 확정* 시 reduce_only 전량청산. **wick 단발 청산 차단(조기컷 방지)** 이 핵심.

→ 그럼 S5(구조 SL)는 왜? **자료조사 결론(아래 §5): 보완 — 역할이 다르다.**
| | S4 (구현됨) | S5 (본 스펙) |
|---|---|---|
| 트리거 | 15m **종가** 가 구조선 이탈 | **intrabar** 가격이 SL 터치 |
| 강점 | wick 과발화 차단(stop-hunt 면역) | 종가 *전* 파국(갭/캐스케이드) 즉시 차단 |
| 약점 | 종가까지 대기 = 빠른 무브 노출 | intrabar = wick-hunt 위험 |
| 위치 | 구조선 *바로* (정밀) | 구조선 **+ 버퍼 너머**(wick-hunt 회피) |
**제안 결론**: S4=1차 thesis exit(종가확인), S5=구조선+버퍼 너머 **재난 backstop**(종가 전 큰 손실 cap). 같은
구조선의 *두 겹*(종가 정밀 + intrabar 버퍼). **GPT 검수 질문: 이 2겹이 타당한가, 아니면 S5 가 S4 와 충돌(이중청산)/
조기컷 재유입인가? S5 버퍼를 얼마나 넓혀야 S4 와 역할분리가 깨끗한가?**

## 2. 자료조사 (웹/GitHub, 2026-06-23)
- **구조 무효화 stop = setup 논리 깨지는 곳**(BreakingAlpha, ITI): 임의 숫자 아닌 구조선. → structural_invalidation 정당.
- **wick stop-hunt**(ITI, CryptoCred): 가격이 명백 레벨 *살짝 넘겨 stops 쓸고* 종가 복귀 → **버퍼(ATR) 필수**,
  "obvious S/R 너머 buffer zone". → S5 SL 은 구조선 *바로*가 아니라 **+ATR 버퍼 너머**.
- **MSS 후 = 새 internal liquidity 뒤에 stop**(ITI): swept wick 뒤 아님. → S4(종가확인)가 thesis-death 담당,
  S5 는 그 *너머* 재난선.
- **trailing/no-retreat = 보호방향만 이동**(passivbot, conor19w Binance-Futures-Bot, giansalex): 업계 표준 =
  우리 `set_stop_loss` SSOT(LONG 상향만/SHORT 하향만). S5 도 이 경유 → ratcheted SL 안 넓힘 보장.
- 출처: breakingalpha.io/insights/stop-loss-mechanisms · internationaltradinginstitute.com(liquidity sweeps &
  invalidation) · medium @cryptocreddy 5-stop-loss-mistakes · github passivbot/conor19w/giansalex.

## 3. 기전 (구현 설계 — sign-off 후)
- **앵커**: `structural_invalidation` (carry). long: `sl_target = structural_invalidation − buffer`(아래로),
  short: `+ buffer`(위로). buffer = `_S5_BUFFER_ATR × wilder_atr(15m,14)` (0-A, §4).
- **적용**: `position.set_stop_loss(sl_target)` — **no-retreat SSOT 경유**. tighten 이면 수락, 넓히면 거부(자동).
  → "ratcheted SL 절대 안 넓힘" 구조적 보장(별도 가드 불요, base.py:273 위임).
- **mode 토글**: `CRYPTO_STRUCTURAL_SL_MODE` (default `observe`=현행 byte-identical / `enforce`=set_stop_loss).
  observe 면 would-set 만 journal(S4 패턴 동형).
- **위치**: position_monitor `check_and_act`, **S4 enforce 직후·기존 SL hit 판정 前**(S4 가 종가 thesis-death 우선,
  S5 는 그 다음 intrabar 재난선). S4 가 close(continue) 하면 S5 도달 안 함(정합).
- **intrabar wick 완화**: S5 SL 이 구조선+버퍼 *너머*라 일반 wick-hunt 면역(§2). 그래도 buffer 안 wick 은
  SL hit → 이건 의도(재난 cap). **GPT 검수: buffer 크기가 wick-hunt 면역 vs 재난 cap 균형 적정한가?**

## 4. 수치 (0-A — 직관 박기 금지, 문헌/기존 prior)
- `_S5_BUFFER_ATR` = **0.5**(env override). 근거: structural_stop._atr_buffer default 0.25(진입 SL 버퍼)의 2배 —
  S5 는 *재난 backstop* 이라 더 넓게(wick-hunt 면역 우선). ATR 버퍼는 §2 자료조사 표준. **GPT 검수: 0.25~1.0 중
  적정? cohort 데이터(봇 ON) 전 0-A 값 타당성.**
- 정확값 = Stage 2 cohort(봇 ON net-R: S5 backstop 이 net 보호인지 조기컷인지) 사후 튜닝. 설계는 0-A 로 확정.

## 5. 안전 불변 / S0 검토 (Codex /codex-safety + GPT 동시)
- **S0 no-retreat**: set_stop_loss 경유 = SL 넓힘 구조적 불가. allow_retreat 미부여. ✅
- **S0 주문경로**: S5 는 SL *좌표 이동*만(주문 발주 아님). 실청산은 기존 SL-hit 경로(reduce_only+risk gate). 단일경로 불변.
- **S0 kill_switch/mainnet**: SL 좌표 이동은 broker 미접촉. SL hit 시 기존 should_block_exit 경유.
- **S1 조기컷**: buffer 너머 SL = wick-hunt 면역(§2). S4(종가확인)가 1차 → S5 는 backstop. 단 **buffer 부족 시
  조기컷 재유입** = GPT 검수 핵심 리스크.
- **S1 부호**: long SL<entry / short SL>entry. buffer 방향(long −/short +) 부호 검증 필수.
- **lookahead**: structural_invalidation=진입 carry(미래 무관). atr=마감봉. ✅

## 6. 미해결 (GPT 검수 답 후 확정)
1. S4/S5 2겹이 타당 vs S5 가 redundant/충돌? (§1)
2. buffer 0.5×ATR 적정? wick-hunt 면역 vs 재난 cap 균형. (§3/§4)
3. S5 위치(S4 후·SL-hit 전)가 ordering 안전한가? S4 close 와 S5 set 동시 tick 경합?
4. observe→enforce default 정책(현 default observe = S4 와 동일; 대표님 enforce 플래그 활성).

## 7. ✅ 대표님 GPT 독립검수 결과 (2026-06-23) — **조건부 승인**
> "S5는 S4와 중복 아닌 보완. S4=15m 종가 thesis invalidation, S5=intrabar catastrophe backstop 역할 분리.
> 단 structural line 바로 적용 아닌 **ATR buffer 너머**에만 배치, 반드시 **set_stop_loss no-retreat SSOT 경유**.
> 초기값 0.5 ATR=observe 0-A 값 승인, enforce 전 cohort 0.5/0.75/1.0 비교 필요. ordering=S4 직후·SL-hit 전 타당.
> 기본 observe, enforce 는 대표 승인 플래그로만. **판정: 조건부 승인.**"

**검수 반영(설계 확정):**
- §1 2겹 = **타당 확정**(S4 thesis / S5 catastrophe, 목적 분리). buffer 너머라 충돌 없음.
- §4 buffer = **0.5 ATR observe 초기값 확정** + Stage 2 cohort **0.5/0.75/1.0 비교**(코인 wick 깊어 0.75 강후보).
  env `CRYPTO_STRUCTURAL_SL_BUFFER_ATR`(default 0.5)로 조정.
- §3 ordering = **S4 enforce 직후·SL-hit 판정 前 확정**. S4 close tick 엔 S5 미실행(continue), S4 미발생 tick 만 S5.
- no-retreat = ratcheted SL 보다 느슨하면 **거부=의도된 no-op**(이미 trailing 조인 포지션). S5 가치=초기 구조 SL 보강.
- mode = **default observe**(byte-identical), enforce=대표님 플래그(CRYPTO_STRUCTURAL_SL_MODE).
- **GPT 지정 필수 테스트**: LONG(inval100/atr4/buf0.5→target98; SL95→98 허용, SL99→98 거부)·SHORT(target102;
  SL105→102 허용, SL101→102 거부)·S4/S5 경합(S4 close tick→S5 set 금지, S4 미발생 tick만 S5).

## 8. 진행 로그
- 2026-06-23: 자료조사(웹/GitHub) + 스펙 → 대표님 GPT 독립검수 **조건부 승인** → Claude 구현(set_stop_loss 경유·
  mode 토글 default observe·buffer 0.5 ATR·GPT 지정 테스트·Codex /codex-safety 교차검수). 커밋 = (구현 후).
