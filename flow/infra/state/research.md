# infra/state — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #17 leaf. engine 미러 = `engine/infra/state/` (620 LOC, 7 파일). 상태 영속·정합.
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/state/plan.md`.
> 검수 = 리드 직접 read(singleton·position·regime) + researcher 1렌즈 + **Codex MCP**(thread 019eecc7).

---

## 2026-06-22 — ① 자료조사 (singleton lock / atomic write SOTA, exa)
- ⭐**"Nobody does pidfiles right"**(Richard Maw): PID 파일 단독=비신뢰(비정상 종료·PID 재사용). **해결 = flock(2) LOCK_EX**(또는 fcntl F_WRLK) — 프로세스 사망 시 **OS 자동 해제** → stale 정리 로직 불필요. unlink-then-recreate 패턴은 race 취약(경고).
- **atomic write**: tmp→os.replace(same-disk). 동시 writer = 정책상 lock 또는 unique tmp.
- **CRYPTO 대조**: singleton_guard 는 O_EXCL+stale-detect+unlink(=취약 패턴) → flock 전환 권고(S1 chip). 상태 store 6개 중 2 LIVE 가 non-atomic write_text → atomic_io 전환(보완).

---

## 2026-06-22 — ③④⑥ 정밀 감사 + 보완

### 결론: **S0 = 0**. ⭐**S1 × 2**: ①singleton TOCTOU(chip) ②비원자 write(보완 적용). 보완 = position/regime atomic_io 전환.

### 안전 invariant
- **singleton 정상경로 robust**: O_EXCL atomic create + PID-alive(os.kill 0) + race-loser sys.exit(2) → 정상 더블기동 차단 견고(singleton_guard.py:115-148). **유일 갭=stale-simultaneous TOCTOU(S1 아래).**
- **regime lookahead 0**: 라이브 propose() 전부 now=None(wall-clock), executor.py:1111=record-only 라벨. hysteresis(min_duration dwell).
- **position_state SSOT**: sync_from_broker 가 broker(거래소 SSOT)와 정합. 실청산/리스크게이트는 broker/userTrades 직접([[feedback_exchange_position_ssot]]) — position_state 는 재시작 SL/TP 참조용.

### ⭐ S1 #1 (chip task_18fce6db) — singleton_guard stale-lock TOCTOU
두 봇 동시기동 + 같은 stale lock(죽은 PID) → 각자 `:135 unlink` 후 `:140 O_EXCL` 경쟁. A fresh lock 생성 후 B 가 늦게 unlink → **B 가 A 의 fresh lock 삭제 → 둘 다 진행 = 더블인스턴스**(2026-05-24 SOL 4 dup+6 orphan 사고 재현 가능). 빈도 극저·testnet=S1(S0 아님, Codex 확정). **수정안=flock(LOCK_EX|LOCK_NB)**(OS 자동해제→stale 정리 불필요, TOCTOU 소멸). 기존 테스트(_write_lock_atomic/O_EXCL 가정) 동시 교체 필요 → dedicated chip(Codex: chip 적절).

#### ✅ 해소 (2026-06-22, 미커밋 — 봇 OFF)
`singleton_guard.py` 를 **fcntl.flock(LOCK_EX|LOCK_NB)** 로 전환(O_EXCL+stale-detect+unlink 폐기). fd 를 모듈전역 보관(프로세스 생존 동안 락 유지), **lock 파일 unlink 안 함**(unlink↔flock race 차단), 재진입 idempotent 가드. 테스트 계약 교체: `_pid_alive`/`_write_lock_atomic` 제거, **barrier 동기화 + stale-PID 사전주입 동시 6프로세스 stress(정확히 1 acquire)** + 정상종료 해제 + SIGKILL OS-자동해제 + disabled-무파일.
- **Codex /codex-safety 3패스(thread 019eeebc)** — 초기 5건(S1×3 reclassified·S2·S3) + confirmatory 신규 3건(EINTR S1·dir-perm S2·multi-user S2) **전부 해소, S0/S1 잔존 0 확인**:
  - 기본 lock 경로 `/tmp` → `~/.cryptobot/singleton.lock`(0700·유저소유·tmp-cleaner 비대상) — tmp-cleaner reap·심링크 클로버·외부소유 lockout 차단.
  - open 하드닝: `O_NOFOLLOW` + `S_ISREG` fstat + dir group/world-writable chmod 0700.
  - flock errno 분리: `InterruptedError`(EINTR 재시도) / `BlockingIOError`(contention=exit2) / 기타 `OSError`(미지원=errno 로깅 후 fail-closed).
- 회귀 pytest 전체 exit=0(state 파일 24 PASS). **점화는 다음 봇 기동 시 자동 — 봇 OFF 상태 유지(infra 가드, 라이브 거동 변화 없음).**

### ⭐ S1 #2 보완 적용 — position/regime atomic_io 전환
LIVE 2모듈(position_state·regime_state)이 `write_text(json.dumps(...)+"\n")` = non-atomic(SIGKILL/동시기록 torn-write → load() json.loads raise). 코드베이스 나머지는 R1-4 에서 atomic_io 이전됨 — **이 2개만 누락**. → `atomic_write_json(p, payload, indent=None, ensure_ascii=True, sort_keys=True, trailing_newline=True)` 전환. atomic_io 에 `trailing_newline` param 추가(byte-identical 보존). **Codex 검수(019eecc7) ①byte-identical ②torn-write ③load정합 ④기존호출부 무영향 PASS·커밋가능.** byte-identical smoke=True, pytest 121 state PASS.

### 기타 (S2/S3)
- **S2 dead code(DORMANT)**: cooldown_state·exposure_state·session_state 소비자 0(grep 전수). risk-gate 우회 아님(애초 미배선). ⚠️**SYSTEM_ARCHITECTURE.md:575-583 가 active 로 문서화=drift**. → 대표님 결정(배선 vs 제거): 특히 exposure_state(total_notional/total_risk)를 risk_engine heat 에 연결할지는 포트폴리오 리스크 설계.
- **S2** regime_state propose() dwell 중 updated_at 미갱신(record-only 무해, 디버깅 혼동).
- **S3** _now_iso/_ensure_utc/_parse_iso 5모듈 중복(common 통합 가능).

### 생성 아이디어
1. ⭐**singleton flock**(=S1#1 수정안, chip) — TOCTOU 소멸 + stale 로직 제거(단순화).
2. **exposure_state → risk_engine heat 배선**(dormant 활용): 포트폴리오 노출 영속 — 단 설계변경=대표님.
3. **state 헬퍼 common 통합**(S3): _ensure_utc/_parse_iso → infra/common.

### 백로그
- ~~singleton flock(chip task_18fce6db)~~ ✅ 해소(2026-06-22, 위 S1#1 §해소) · dormant 3모듈 배선vs제거(대표님 + SYSTEM_ARCHITECTURE doc 정정) · state 헬퍼 common 통합 · position_state SSOT drift 빈도(봇ON 관측).
