# 봇 ON 로드맵 — 이론 완성 시스템 실작동 검증 (2026-06-22)

> 미러 스윕 22/22 완주 후 다음 단계. 7계층 코드 검증 완료 → 실제로 켜서 진입~체결~관리~청산이 도는지 확인.
> 브로커 = **PaperBroker(메인넷-가격, IMP-353)** (`CRYPTO_BROKER=paper` 우선, bot.py:356). 실거래 차단 불변.

## 현황 진단 (2026-06-22, 오늘 13:32 로그 기준)

봇은 **코드적으로 정상 작동**(전 심볼 스캔·신호생성·게이트 평가 OK, 크래시 아님). 그러나:
- `phase_2d_hard_gate` 9,720회 평가 → **진입 0 / PASS 0 / SKIP 3,022**.
- rvol 분포: p50=0.61, p90=1.00, **max=1.19**, ≥1.20x 비율 **0.0%**.
- 마지막 실제 거래 = 어제(06-21) 18:44. 이후 fill 0.
- **병목 = alt_gate rvol 이벤트-모멘텀 게이트**(저변동장 100% 차단). fill-0 근본이 (예전 tp_room에서) rvol 게이트로 이동.

## Phase 0 — 켜기 전 정합 ✅
- 브로커: `CRYPTO_BROKER=paper` → PaperBroker(메인넷-가격). `BOT_MODE=binance_virtual`=settings.mode 컨텍스트(충돌 아님, 의도된 조합).
- 안전: kill_switch 비활성 ✅ · 실거래 차단(paper + mainnet 공개 GET only) ✅.

## Phase 2 — 검증 모드: rvol 게이트 일시 완화 (대표님 승인 B)
**목적**: 진입을 발생시켜 체결~관리~청산 파이프라인을 e2e 검증(paper라 무위험). 캘리브레이션(저변동 차단이 옳은가)은 그 다음.

| 키 | 원래값(복원) | 검증용 |
|---|---|---|
| `CRYPTO_PHASE_2D_MIN_RVOL` (long) | **1.2** | 0.8 |
| `CRYPTO_PHASE_2D_MIN_RVOL_SHORT` | **0.8** | 0.6 |
| `CRYPTO_SMALL_ALT_VOL_MIN_RVOL` | **1.2** | 0.8 |

> ⚠️ **검증용 임시 완화** — e2e 1바퀴 확인 후 위 원래값으로 복원. 방식 개편 아님(파라미터 튜닝).

## Phase 1 — 켜고 진입 발화 관찰
`bash scripts/restart_bot.sh --force` (nohup, 다중 인스턴스 방지) → `tail -f /tmp/cryptobot.log`.

## Phase 3 — 체결~관리~청산 e2e 관찰
진입 1건이라도 나면: 체결가 정확? SL/TP 배치? 포지션관리(트레일/승격)? 청산? trade_log·대시보드(V3 9101) 기록 일치?

## Phase 4 — 데이터 누적 후 학습 활성화
preset_safety 배선 → weapon_weight WFA 게이트(현재 scheduler OFF) → param_optimizer deflated-Sharpe/WFE. 거래 데이터 누적 전제, §6 = Codex sign-off.

## 진행 로그
- 2026-06-22: 로드맵 수립. Phase 0 정합 완료(브로커=paper, BOT_MODE 충돌 아님). 봇 ON(PID 변동).
- 2026-06-22: ⭐**봇 ON 검증 핵심 발견** — rvol 단계 완화(1.2→0.8→0.5→0.3) 전부 진입 0. **진짜 병목 = `orderflow_misaligned`**(신호 방향 ↔ OBI/TFI 역방향, 예 DOGE long ↔ obi −0.208) + spread 초과(FIL 0.124%>0.1%) + micro_gate(major OBI). rvol 아님. → **시스템 정상 작동**: 신호와 주문흐름이 역방향인 현재 장을 정확히 거부(과거 −18.5R 끝물 역행진입 갈아엎은 보호장치 작동). rvol 원복(강제 무의미 입증). **다음 검증 = (즉시) 과거 변동장 리플레이 / (라이브) 봇 켜두고 orderflow 정렬 순간 자연 진입 대기(Monitor 감시 중).**
- 2026-06-22: ⭐**후행 체크(대표님 요청, read-only — 게이트 과한가?)**. `signal_block_funnel`: 1384 사이클 13669 차단, rvol_floor 78%+btc_misalign 15.6%+micro 6%(전부 현재장 부적합). `shadow_trades.jsonl` 285 후행확정 would_pnl 집계 → **전체 후행 평균 −0.002%·승률 47%=본전 = 차단 정당(과하지 않음)**. OBI 역방향 137건=정확히 본전(승률 50%)=orderflow 게이트 정당(역방향 진입=못 먹음). rvol 저변동 차단 −0.3~−1.5%=정당. **유일 미세관찰**: rvol 0.69~0.78x near-miss 소수(n=2~4)가 +0.77~0.98% 양의 후행 → 표본 부족(노이즈), 데이터 누적 시 rvol 임계 미세조정 여지 관찰(enforce는 cohort 후). **결론: 진입 0 = 정상(현재 장 먹을 자리 없음), 시스템 정확히 작동.**
