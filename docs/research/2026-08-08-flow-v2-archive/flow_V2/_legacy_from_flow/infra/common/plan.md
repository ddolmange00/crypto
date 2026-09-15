# infra/common — 공통 계약·정합 SSOT (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #16 leaf 완료(2026-06-22, 인프라 계층 시작). engine 미러 = `engine/infra/common/` (84 LOC).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0/S1=0. 보완=atomic_io 공유-tmp→pid-unique(#9 적발, Codex SAFE).**

---

## 1. 목적

**코드베이스 전반의 산재 패턴을 단일 소스로 통합한 commons SSOT**(PIPELINE_RESTRUCTURE R1). 2개:
1. **atomic_io** — atomic JSON write(tmp→os.replace) SSOT. 스케줄러 write ↔ 봇 read 경합의 torn-write 방지. kill_switch·weapon_weights·engine_params·scenario_queue 등 상태파일 영속 underpin.
2. **env** — `env_bool`/`env_flag`/`env_float` 파서 SSOT. ⭐의미 발산 변종은 통합 *안 함*(각 모듈 계약 보존, 0-A).

---

## 2. 구조·알고리즘

```
engine/infra/common/
├── atomic_io.py (38)  atomic_write_json(path, data, *, indent, ensure_ascii, sort_keys)
│     → parent mkdir → {p}.{pid}.tmp 기록 → os.replace(tmp, p)   [pid-unique cross-process safe, #16]
│     → 호출부가 자기 json 인자 그대로 넘김(byte-identical 출력 보존)
├── env.py (42)
│     env_bool(name, default)  : None/"" → default,  {"0","false","no","off"} → False
│     env_flag(name, default)  : None → default,    ("0","false","no","off","") → False  (""→False)
│     env_float(name, default) : None/"" → default,  float() 실패 → default
└── __init__.py (4)
```

**env 3함수 의미 구분(중요)**: `""`(빈문자열) 처리가 다름 — env_bool/env_float 는 ""→default, env_flag 는 ""→False. 이 발산은 *의도적*(각 모듈 안전플래그/게이트 임계 계약). naive 통합 금지(0-A).

---

## 3. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa atomic write concurrency SOTA(os.replace·fs-safe sidecar lock/unique tmp) → research.md.
- [x] ② 구조 — 2파일 SSOT 매핑.
- [x] ③ 정밀감사 — 리드 직접 read(atomic_io·env 전문) + 호출부 10곳 grep.
- [x] ④⑥ 검수 — Codex MCP(019eeca8) atomic_io pid-unique ①~④ PASS·SAFE.
- [x] ⑤ 보완 — atomic_io 공유-tmp → pid-unique(#9 적발). pytest ~220 PASS·smoke leftover 0.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #16.

---

## 4. 감사보고서 (S0~S3 · 리드 + Codex)

**결론: S0=0 · S1=0.** env=0-A 모범(발산 의미 보존, 변경 0). atomic_io=byte-identical 출력 보존.

### ⭐ 보완 — atomic_io pid-unique tmp
공유 `.tmp` → `{p}.{pid}.tmp`. cross-process(CLI `--apply` ↔ 봇) 동시기록 torn-write 차단 — kill_switch.json 등 안전 상태파일 영속 강화. risk_engine 하드닝 패턴과 정합. Codex SAFE 검증(회귀 0·orphan 무해·cleanup 불요).

### 백로그
- weapon_weights_store/engine_params_store read-modify-write 동시 writer lock(동시 writer 추가 시) · stale .tmp housekeeping(optional, crash orphan).

> **인프라 계층 1/7 시작** — 다음 state·policy·ops·notify·ws·backtest(6 경량 leaf).
