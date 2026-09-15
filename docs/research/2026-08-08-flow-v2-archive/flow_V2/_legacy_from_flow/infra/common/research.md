# infra/common — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #16 leaf(인프라 계층 시작). engine 미러 = `engine/infra/common/` (84 LOC: atomic_io 38·env 42·__init__ 4). 경량(계약·정합 SSOT).
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/common/plan.md`.
> 검수 = 리드 직접 read + **Codex MCP**(thread 019eeca8, atomic_io=kill_switch 영속 underpin 이라 safety-adjacent).

---

## 2026-06-22 — ① 자료조사 (atomic write concurrency SOTA, exa)
- **os.replace = 권장 atomic rename**(POSIX/Windows). 단 same-disk 필수. "very high probability atomic" 이나 공식보장 아님 → 동기화 primitive 권장.
- ⭐**fs-safe(openclaw)**: "Async replacements to same destination are serialized *inside the current process*. **Use a sidecar lock when multiple processes may write the same target.**" → 같은-프로세스=serialize 충분, **cross-process=unique tmp/lock 필요**(공유 tmp 덮어쓰기 손상 차단).
- **CRYPTO 대조**: atomic_io 가 SSOT(tmp→os.replace). 구 공유 ".tmp" 는 cross-process(CLI `--apply` ↔ 봇) torn-write 위험 → pid-unique 정정(아래 보완).

---

## 2026-06-22 — ③④⑥ 정밀 감사 + 보완

### 결론: **S0 = 0 · S1 = 0**. ⭐**보완 1건**(#9 적발 atomic_io 공유-tmp → pid-unique, Codex SAFE 검증).

### 감사 (2파일)
- **env.py**(42): `env_bool`/`env_flag`/`env_float` SSOT. ⭐**0-A 모범**: 의미 발산 변종(""→default vs ""→False, .strip 유무)을 *통합 안 함* — 각 모듈 계약 보존(naive 통합 시 게이트 임계/안전플래그 파싱 변형). 부호·div 무관. **clean, 변경 0.**
- **atomic_io.py**(38): `atomic_write_json`(tmp→os.replace, byte-identical 출력 보존). 호출부 10곳(kill_switch·weapon_weights_store·engine_params_store·self_evolution_scheduler·scenario_queue·data_rollup·pullback_queue·bayesian_threshold). **S0/S1=0.**

### ⭐ 보완 — atomic_io 공유 tmp → pid-unique (#9 risk 감사 적발)
- **결함**: `tmp = str(p)+".tmp"`(공유) → 다른 프로세스(CLI `--apply` 도구·외부 스크립트)가 같은 path 동시 기록 시 서로의 tmp 덮어써 부분쓰기(torn) → os.replace 가 손상 tmp 이동. kill_switch.json(안전!)·weapon_weights.json 등 상태파일 underpin.
- **수정**: `tmp = f"{str(p)}.{os.getpid()}.tmp"`(pid-unique) — 각 프로세스 자기 tmp. os.replace last-writer-wins(상태파일 의미상 허용, 각자 완전 파일). risk_engine._save_persisted_state(pid-unique) 하드닝 패턴과 정합.
- **Codex 검수(019eeca8) ①~④ PASS·SAFE**: cross-process torn-write 차단·tmp 리터럴/glob 회귀 0(maker test:213 은 maker 자체 tmp·atomic_io leftover 테스트 부재)·crash orphan 무해(glob consumer 0·risk_engine 동일·cleanup 불요)·os.getpid import OK. pytest ~220 PASS·pid-unique smoke(leftover 0).

### Codex 추가 관찰 (회귀 아님, 향후 lock 검토)
- pid-unique=cross-**process** tmp 충돌 해결. 같은-프로세스 동시 write 는 caller lock 필요 — 주요 상태경로 lock 보유(kill_switch·scenario_queue·bayesian). `weapon_weights_store`/`engine_params_store` 는 read-modify-write(다중 writer merge 안 함) — 본 변경 회귀 아니나 동시 writer 추가 시 lock 검토.

### 생성 아이디어
1. **stale .tmp housekeeping**(optional): crash orphan `{p}.{pid}.tmp` 누적 시 부팅 시 죽은-pid tmp glob 정리. 무해라 우선순위 낮음.
2. **fsync 옵션**(fs-safe): 전원장애 durability 강화 시 tmp fsync + parent dir fsync. testnet 이라 우선순위 낮음.

### 백로그
- weapon_weights_store/engine_params_store read-modify-write 동시 writer lock(동시 writer 추가 시) · stale .tmp housekeeping(optional).
