# infra/ops — 운영 도구 (완료보고서 · 엔진 대표 소개)

> ⚠️ 라벨 정정(2026-07-05 전면감사 P0-2): 본 파일 = **미러 스윕 완료보고서(감사 아카이브)** — 전향 작업계획(plan)이 아님. 신규 계획은 해당 10컴포넌트 `plan.md` 또는 `flow/SYSTEM_FLOW_MAP.md` Part D(로드맵) 소관.

> 미러 스윕 #19 leaf 완료(2026-06-22). engine 미러 = `engine/infra/ops/` (4456 LOC, 9 파일).
> 자료조사·감사 = [research.md](research.md).
> **상태: ✅ 감사완료 — S0/S1=0 (Codex xhigh confirmatory). 보완 2건=secret-leak 회귀방지 테스트 + avg_r gross-fallback basis 명시.**

---

## 1. 목적

**봇 운영을 위한 도구 층 — 매매 로직이 아니라 *관측·거버넌스·배선*.** review_optional(display/audit, 매매 무영향). 핵심:
1. **crypto_dashboard_state** — 봇 상태/성과/엔진/진단을 `crypto_dashboard.json` 1개로 집계 export → 외부 STOCKBOT_V3(9101) 대시보드가 passthrough. **net-R SSOT 표시**(gross 둔갑 금지 가드).
2. **crypto_env_governance** — 활성 `.env` 표면을 operator-knob / fixed-runtime / removal-candidate 로 분류하는 **read-only 감사 리포트 도구**(런타임 게이트 아님).
3. **crypto_engine_taxonomy** — 엔진 라벨/설명 + **진입 플러그인 레지스트리 SSOT**(`_CRYPTO_ENTRY_PLUGIN_SPECS`).
4. **crypto_entry_plugins** — 레지스트리 → 진입 시그널 플러그인 빌드(bot_scan 배선, LIVE 진입경로).
5. **crypto_dashboard_fetch** — 공개 마켓데이터 fetch(mainnet ticker 공개 GET + testnet balance HMAC read-only).

**불변**: 대시보드 = 순수 display(order-path mutation 0). fetch = mainnet 공개 GET·testnet read-only 만(발주 0). governance = 비-런타임 감사 도구. 성과 표시 = net-R SSOT.

---

## 2. 구조도 (9 파일, 4456 LOC)

```
engine/infra/ops/
├── crypto_dashboard_state.py    (3067)  display — crypto_dashboard.json 집계 export(status/pnl/engines/diagnostics/analysis/charts)
│     net-R SSOT(reconstruct_positions r_multiple_net), trading-state read-only, 유일 write=자신 JSON(atomic)
├── crypto_env_governance.py      (560)  audit — .env 표면 분류·드리프트 리포트(소비처=scripts/crypto_env_surface_report.py, bot.py 미배선)
├── crypto_engine_taxonomy.py     (253)  레지스트리 SSOT — 엔진 라벨 + _CRYPTO_ENTRY_PLUGIN_SPECS(31 flag, folklore default-OFF)
├── crypto_dashboard_algorithms.py(187)  엔진 인벤토리 빌더(preset×symbol → active/configured, 순수 read)
├── dashboard_autostart.py        (163)  V2(9000) 대시보드 autostart — DEPRECATED·default OFF(롤백용)
├── crypto_dashboard_fetch.py     (135)  마켓데이터 fetch — mainnet ticker 공개 GET + testnet balance HMAC(read-only)
├── crypto_entry_plugins.py        (63)  LIVE 진입경로 — 레지스트리→플러그인 빌드 + 중복방지 append
├── crypto_dashboard_env.py        (26)  대시보드 venue(paper/virtual) 판정 helper(표시용)
└── __init__.py                     (2)
```

---

## 3. 핵심 알고리즘

### 3.1 crypto_dashboard_state (net-R SSOT 집계)
`build_crypto_dashboard_state(data_dir, reports_dir, project_root, fetch_balance)` → trading-state 파일(position_state·trade_log·kill_switch) read-only 로드 → `reconstruct_positions`로 net-R 포지션 복원 → 헤드라인 성과(`avg_r`=net 평균·`win_rate`=net_pnl>0·일별 P&L=net) 집계 → status/pnl/engines/diagnostics/analysis/charts contract → `export_crypto_dashboard` 가 atomic(tmp→replace) write. **gross r_multiple 을 net 자리에 쓰지 않는 명시 가드**(degraded fallback 만 예외, 라벨됨).

### 3.2 crypto_env_governance (read-only 거버넌스 감사)
`.env` AST 파싱 → 각 키를 `_FIXED_RUNTIME_KEYS`(operator-knob)·`usage_count==0`(removal-candidate)·app/gate/risk 마커로 분류 → `DEFAULT_SYSTEM_ENV_VALUES` 와 실코드 getenv default 드리프트 검출 리포트. **런타임 안전 결정 미관여**(kill/broker/mode 무관).

### 3.3 crypto_entry_plugins (LIVE 진입 레지스트리 빌드)
`_CRYPTO_ENTRY_PLUGIN_SPECS`(taxonomy SSOT) 순회 → `_plugin_enabled(flag, default_enabled)`(env="1" 가역) → import module → `EntrySignalPlugin` 빌드 → `append_entry_signal_plugins` 가 `engine_class_name` 기준 dedup append. folklore 6종 default-OFF(C-5 차단 정합).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa ops dashboard/env-governance SOTA(openpolytrader env-reference: SSOT 3중·paper/live 분리·runtime validation) → research.md.
- [x] ② 구조매핑 — 9파일 display/audit/registry 역할 표(본 §2).
- [x] ③ 정밀감사 — researcher 2렌즈(A: governance/taxonomy/plugins, B: dashboard/viz) 각 전파일 read + 소비처 grep + REFUTE.
- [x] ④⑥ 검수 — Codex xhigh confirmatory(3축 독립 REFUTE: mainnet/order-path/net-R+secret) + 자급 2렌즈. review_optional = 매매 무영향. Codex S0/S1=0, S2 1건(avg_r fallback) → 보완.
- [x] ⑤ 보완 2건 — secret-leak 회귀방지 테스트 + per-engine avg_r gross-fallback `avg_r_basis` 명시(Codex S2). pytest 81 PASS(4 ops 파일).
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #19.

---

## 5. 감사보고서 (S0~S3)

**결론: S0=0 · S1=0** (Codex xhigh 독립 confirmatory). display/audit/registry 층 — mainnet 발주 0·secret export 0·order-path mutation 0·net-R SSOT 표시·governance 드리프트 0·플러그인 레지스트리 무결. Codex S2 1건(avg_r fallback basis) → 보완 완료.

### ⭐ 보완 1 — 대시보드 secret-leak 회귀방지 테스트
대시보드 JSON 은 외부 V3 로 passthrough → secret 부재가 데이터 거버넌스상 중요한데 수동 grep 의존. env sentinel 7종 주입 → 직렬화 JSON 에 secret 값/키패턴 부재 단언. 순수 additive·display-only.

### ⭐ 보완 2 — per-engine avg_r gross-fallback basis 명시 (Codex S2)
`entry_algorithms[].avg_r` 는 net 경로선 net-only(gross 둔갑 금지)이나, reconstructor 전체 미가용(degraded)일 때만 legacy gross fallback 발화 — basis 무표기라 net 둔갑 가능. 양 분기에 `avg_r_basis`(`"net"`/`"gross_degraded"`) 추가 → 렌더러가 degraded gross 를 net 으로 오독 차단. 제거 아닌 라벨(degraded 정보 보존)·additive.

### backlog (display-only, defer)
- avg_r_basis 배지(degraded gross 가시화) · recent_trades net R 동반노출 · safety-floor drift 테스트 확장(kill_switch 플래그) · governance 빈값 리포트 구분.

> **인프라 4/7** — 다음 notify·ws·backtest(3 leaf, 경량).
