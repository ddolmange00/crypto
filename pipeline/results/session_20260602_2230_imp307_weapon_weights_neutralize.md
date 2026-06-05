# IMP-307 Unfreeze Step 2 — stale weapon_weights.json 중립화

## Scope

신세션 부트스트랩 — 인계 노트 3개 항목(P4 구조 스윕 / maker shadow Slice4 GO-NOGO / IMP-307 unfreeze) 검증 후,
유일하게 actionable + 안전 + 인계 계획에 명시된 IMP-307 unfreeze **Step 2(stale weapon_weights.json 중립화)** 실행.
코드 변경 0건 — 학습 상태 파일 1회성 위생 작업.

## Verified Facts (실행 근거, 추측 아님)

- **Freeze 실제 적용 확인 (가동 봇 PID 75148, 22:15:51 재시작):**
  `/tmp/cryptobot.log:42032` → `[self_evo_scheduler] disabled (CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED=0)`.
  타임라인: 16:50 freeze 적용 → 19:00 → 22:15 모두 scheduler disabled. `.env` 375/377 = `SELF_EVOLUTION_SCHEDULER_ENABLED=0` + `WEAPON_WEIGHTS_LEARNED_ENABLED=0`.
- **오염은 이미 발생·inert 상태:** `evolution_history.jsonl` 마지막 = `2026-06-02T00:00:41 applied=true Scalp3m:-0.05 eligible(N>=30)=1` (구버전 N≥30/no-digest 로직). 이게 stale `weapon_weights.json`(Scalp3m 0.95, digest 無)을 쓴 주범. 현재 LEARNED=0이라 소비 안 됨(no-op).
- **N≥50 미충족 (unfreeze Step 3-4 게이트):** `paired_trade_status.py --json` → `n_eligible_engine_cells=0` (min_cell_samples=50). 최다: Scalp3m≈37 / Breakdown 28 / Day15m 26. 학습 unfreeze해도 현재 eligible=0 → no-op.
- **소비자 absent-safe 확인:** `weapon_weights_store.load_weapon_weights()` 파일 없거나 빈 weights → `{}` → 적용 no-op. `simulator.py:135` `apply_weapon_weights` default `False` + 켜져도 동일 loader 경유. 전 reader가 store loader 경유.
- **maker shadow 데이터:** `data/maker_shadow.jsonl` **2줄뿐**(would_submit 1=Day15m BTCUSDT + would_finalize 1=would_fill). Slice4 GO/NO-GO 판단 불가 — 관측 누적 필요.

## Files Changed

- `data/weapon_weights.json` — stale → neutral (empty weapon_weights, last_evidence_digest 제거, audit 필드 추가).
- `data/archive/weapon_weights.stale_pre_imp307_neutralize_20260602.json` — 원본 백업(`{"Scalp3m":0.95,"n_records":122}`).
- (코드 파일 변경 없음)

## Verification

```
load_weapon_weights() = {}      # 전 엔진 1.0 no-op
load_evidence_digest() = None   # 다음 (수정된) 스케줄러가 fresh digest 생성, 거짓 no_new_evidence skip 방지
```

- 런타임 영향 0: LEARNED=0이라 가동 봇은 이 파일을 읽지 않음. 효과는 forward-only(다음 unfreeze 시).
- pytest: 코드 미변경 — store/learner 테스트는 isolated tmp 경로 사용이라 본 데이터파일과 무관.

## Findings (severity)

- S0/S1: 없음. 본 작업은 오염 상태를 더 중립으로 되돌리는 위생 op(가역).

## Rollback

`cp data/archive/weapon_weights.stale_pre_imp307_neutralize_20260602.json data/weapon_weights.json` (원본 복원). 봇 재시작 불필요(LEARNED=0).

## Next (인계 갱신)

- **IMP-307 Step 3 (선택, fork):** scheduler ON + LEARNED=0 + 봇 재시작 → watermark/history 관측 개시. N<50이라 weight 변화 없음(eligible=0), 디스크 history만 축적. → 주인님 확인 필요(부분 unfreeze + 재시작).
- **IMP-307 Step 4:** 엔진별 n_net_r≥50 + 검증 후 LEARNED ON. (현재 미충족.)
- **maker Slice4:** shadow 데이터 축적 관측 후 체결률×fee절감 측정 → GO/NO-GO. (현 2건.)
- **P4 구조 오염 스윕:** read-only 아키텍처 감사(gpt-structure) — 마지막 검수 영역/장기 부채.
- **(off-handoff) BTC trigger/fill 가격 split:** 06:48 root-cause 보고서 S1 — testnet 학습데이터 fidelity. 옵션 B/C/D 미구현.
