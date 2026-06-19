# 세션 결과 — 2026-06-05 (세션 i: IMP-359 Pre-TP MFE Giveback Capture observe)

> 봇: paper 가동(PID 22183). 실거래 차단 불가침. 회귀 0.
> 영역: stop_loss_logic / exit (codex_required). 익절/큰손절 개편(IMP-356-360) 잔여.
> 트리거: 주인님 "IMP-358/359 observe 진행" → 359 선택(분석 파이프라인 giveback 데이터 정합 + 익절 직결).

## 1. 목적

TP1 도달 *전* 이라도 MFE(최대 우호 R) peak 도달 후 **되돌림(giveback)** 시 SL 을 fee-aware
locked-profit 위치로 ratchet → "이미 난 이익을 확실히 챙김". 기존 `pre_tp_profit_trail`(ATR
거리 추종)이 저변동/range 에서 ATR 거리가 넓어 중간이익을 못 챙기는 갭 보완(peak 대비 *되돌린
비율* 기준이라 저변동에서도 빠른 익절 확보). 주인님 익절 관심(IMP-366 승격 익절보존)의 연장.

## 2. 구현 (observe-first, 단일 플래그)

| 파일 | 변경 |
|---|---|
| **신규** `engine/execute/execution/pre_tp_giveback.py` | `evaluate_giveback(position, mark, peak_r, fav_r) -> GivebackDecision`(NONE/RATCHET). peak≥trigger_R + giveback(peak−fav) 절대R/fraction 초과 → would_sl = entry ± (peak×keep)×initial_risk. no-retreat + fee-aware(min_net_profit_r) + crossed-stop 가드. `is_enabled`/`mode`(off/observe/enforce, **default observe**). |
| `base.py` | Position `max_favorable_r` 필드(peak 추적·재시작 보존) |
| `position_monitor.py` | ①`_fav_r` 직후 peak 갱신(finite·오염정화) ②pre_tp_profit_trail 후·SL 체크 前 giveback 배선: observe=`_record_response(PRE_TP_GIVEBACK_OBSERVE, executed=False)`(행동 무변경), enforce=`update_position_sl_ratchet`(no-retreat) |
| paper/binance_virtual | `max_favorable_r` 영속(4지점) |

**임계 전부 placeholder**(trigger_R 0.5/giveback_R 0.3/frac 0.5/keep 0.5/min_net 0.1) — enforce 전
`scripts/analyze_mfe_path.py` giveback_r 분포(engine×regime cell, per-engine n≥30)로 보정.

## 3. Codex safety+quant 검증 (xhigh, thread 019e97c2) — S0/S1=0 gate CLOSED

| Finding | 판정 | 수정 |
|---|---|---|
| **S1 #4 crossed-stop** (would_sl≥mark 롱 → SL 현재가 추월, stale `_sl_hit_now` 로 즉시청산도 안 됨 → 다음 틱까지 crossed) | accepted | would_sl 이 mark 보호방향 안쪽(롱<mark/숏>mark)일 때만 RATCHET, 아니면 NONE(locked_r≥fav_r 깊은 되돌림은 보수 skip) |
| **S2 #5 finite guard** (mark=nan 이 mark≤0 필터 통과 → would_sl=nan 로그/ratchet) | accepted | `math.isfinite` peak/fav/mark/would_sl + peak update `_fav_r` finite + 오염 prev 정화 |
| #1 no-retreat sign / #2 observe no-op / #3 R-basis / #6 mainnet leak·kill | **rejected** | 코드상 정상(observe=executed=False only, R basis 동일 entry+initial_sl, 새 주문경로 0) |

**Codex 재검증(thread 이어서): "잔존 S0/S1 없음"** — crossed-stop 경계(==) 포함·ratchet 후 SL-hit 충돌 없음·finite 전경로 확인.

## 4. 검증
- 신규 `tests/test_imp359_pre_tp_giveback.py` 16건(롱/숏 정상 ratchet·crossed-stop 양측·nonfinite·no-retreat·fee-aware·TP1 no-op·off·영속 round-trip) + 전체 **3606 passed/0 fail**.

## 5. 상태 / 다음
- **observe 완료** = 행동 무변경 관측(would-ratchet `_record_response executed=False` 기록만). 봇 재시작 시 발현.
- **enforce 선결**: mfe_path giveback 분포(`analyze_mfe_path.py` giveback_r_p50/p75)로 임계(trigger/giveback/keep/min_net) 보정 — per-engine n≥30 표본 게이트.
- ⚠️ **봇 재시작 필요**(position_monitor/base 변경, default observe 라 무해).
- 롤백: `CRYPTO_PRE_TP_MFE_GIVEBACK_MODE=off`.
- 다음 잔여: **IMP-358**(Swing Proof-Before-Risk) observe / IMP-360(Time-Decay Cut, 최후).
- Source 메모리: [[feedback_promote_preserve_scalp_profit]].
