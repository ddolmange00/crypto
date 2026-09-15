# infra/ops — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #19 leaf. engine 미러 = `engine/infra/ops/` (4456 LOC, 9 파일). 운영 도구 층(대시보드 state·env 거버넌스·엔진 taxonomy·진입 플러그인 레지스트리·마켓데이터 fetch). **review_optional**(display/audit 도구 — 매매 무영향).
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/infra/ops/plan.md`.
> 검수 = researcher 2렌즈(거버넌스/레지스트리 + 대시보드/viz, 각 REFUTE) + Codex confirmatory(net-R SSOT·order-path 무관) + 자급검증(secret-scan 테스트).

---

## 2026-06-22 — ① 자료조사 (ops dashboard / env governance / observability SOTA, exa)
- ⭐**openpolytrader env-reference**(GitHub): 운영 env 거버넌스 SOTA 패턴 — **SSOT 3중**(`.env.example` + `dashboard/.env.example` + `config/env.ts` validation+defaults). **paper/live mode 분리 강제**(`TRADING_MODE=paper`|`TRADING_ENABLED=false` = local-safe), **live 모드 진입 시 runtime validation 이 필수 키 강제**(API key/secret/passphrase), **OPS_API_TOKEN 세션 게이팅**(/ops/* 접근). priority-key 계층화.
- **CRYPTO 대조**: `crypto_env_governance.py` = env 표면을 operator-knob / fixed-runtime / removal-candidate 로 분류하는 **read-only 감사 리포트 도구**(런타임 게이트 아님). SSOT validation 은 각 모듈 `os.getenv` + `DEFAULT_SYSTEM_ENV_VALUES` 드리프트 테스트. paper/live 분리 = `crypto_dashboard_env.is_paper_broker`(표시용) + `CRYPTO_BROKER`(코어). 갭=openpolytrader 식 "live 모드 필수키 runtime 강제" 는 CRYPTO 가 실거래 차단(testnet/paper 전용)이라 비해당.
- **observability 정렬**: 대시보드 = STOCKBOT_V3(9101) passthrough(`crypto_dashboard.json`), V2(9000) autostart 는 DEPRECATED·default OFF([[project_dashboard_arch]] 정합).

---

## 2026-06-22 — ③④⑤ 정밀 감사 (researcher 2렌즈 REFUTE + Codex confirmatory)

### 결론: **S0 = 0 · S1 = 0** (Codex xhigh confirmatory 독립 확인). display/audit 도구 층 — order-path/mainnet/secret 누수 없음. ⭐**보완 2건**(secret-leak 회귀방지 테스트 + per-engine avg_r gross fallback basis 명시).

### Codex confirmatory (xhigh, read-only) — 3축 독립 REFUTE 시도
- **mainnet 누수 S0 = confirm clean**: HMAC 서명 호출 base = `testnet.binancefuture.com`(`fetch.py:58,62`, balance read-only). mainnet 접촉 = 공개 GET `/fapi/{v}/ticker/price`(`:85,113,117`) 한정. POST/order/account mainnet 경로 grep 0.
- **order-path mutation S1 = confirm clean**: state 모듈에 risk/broker/executor/sizing import 0(`:25,39,102`). trading-state(position_state `:299,303`·trade_log `:85,410,2344`·kill_switch `:2352`) read-only. 유일 write = export atomic(`:3032-3035`).
- **net-R SSOT S2 = REFUTE(self-stack S3→S2 격상) + secret confirm clean**: headline avg_r/daily/win_rate 는 net(`:891,903,949,1979`). 단 per-engine `avg_r` 가 reconstructor None 일 때 legacy gross fallback(`:599`) → **basis 미표기 = net 둔갑 가능**. secret 은 export dict(`:2995-3025`)에 env/header/signature 주입 경로 0(+sentinel 테스트 `:413-438` 확인).

### 렌즈 A — env 거버넌스 + 분류/플러그인 (governance·taxonomy·entry_plugins·dashboard_env)
- **env governance 안전플래그 정합 = YES**: governance 가 선언하는 default(`disaster_stop="1"`·`buffer_bps="50"`, governance.py:178-179)가 실코드 getenv default(`binance_virtual.py:564,612`)와 **정확히 일치**(드리프트 0). 드리프트 가드 테스트 존재(`test_crypto_env_governance.py:152-170`).
- **위험 default 완화 = NO**: governance 는 **런타임 안전게이트가 아니라 read-only 감사 도구**(유일 소비처 = `scripts/crypto_env_surface_report.py`, bot.py grep 0). kill_switch/broker/mode 결정 미관여 → S0 표면 자체가 없음.
- **플러그인 레지스트리 = 정상**: `_CRYPTO_ENTRY_PLUGIN_SPECS`(taxonomy.py:156-188) 31 flag 전부 고유, 중복 없음. folklore 6종 default-OFF(`:182-187`)가 `pattern_reliability.FOLKLORE_ENGINES`(C-5 차단)와 정합. append dedup 대칭(plugins.py:19-20,30-31). bot_scan 배선 정합(`bot_app/scan_helpers.py:634-644`).
- **taxonomy 분류** = 라벨/대시보드용, 학습 귀속 오귀속 경로 없음.

### 렌즈 B — 대시보드/시각화 (dashboard_state·algorithms·fetch·autostart)
- **net-R SSOT 표시 = YES**: 헤드라인 성과(`pnl.avg_r`·`status.win_rate`·per-engine `avg_r`·일별 P&L)는 전부 `reconstruct_positions`의 `r_multiple_net`/`net_pnl`(fee 양쪽 반영) 기준. **gross 둔갑 명시 가드**(`crypto_dashboard_state.py:569-602, 1979-2004, 2043-2045`). [[feedback_cohort_stats_use_reconstructor]]의 "gross +3.44→net −0.34 flip" 함정 정확 방어.
- **secret 노출 = NO**: 3067줄 state 모듈 + env helper 전체에 API_KEY/SECRET/HMAC/signature 를 contract/JSON/로그로 내보내는 경로 0. secret 은 `crypto_dashboard_fetch.py` 의 **testnet** balance HMAC 호출에만 일시 존재(`X-MBX-APIKEY` 헤더), export JSON 미기록.
- **mainnet 경계 준수**: `_fetch_mainnet_last_price`(fetch.py:113-117) = 공개 GET `/fapi/{v}/ticker/price` 무서명(정책 허용). HMAC 서명은 testnet `/fapi/v2/balance` read-only 만(`:58-63`). POST/`/order` 0 → CLAUDE.md §2 경계 준수.
- **order-path 무관 = YES**: trading-state 파일 전부 read-only 로드, 유일 write = 자신 `crypto_dashboard.json`(atomic tmp→replace, `:3034-3035`). risk_engine/broker/sizing 호출 0, mutation 0. 순수 display.
- **div0/None/lookahead**: 모든 평균/비율 `if n else None/0` 가드, ticker `math.isfinite` 방어, 누적곡선=과거 `close_ts` 일별 누적(미래데이터 0).

### ⭐ 보완 적용 — 대시보드 secret-leak 회귀방지 테스트 (S2 안전망)
대시보드 JSON 은 외부 V3 로 passthrough 되므로 secret 부재가 데이터 거버넌스상 중요. 현재는 secret 부재가 **수동 grep 에만 의존** → 미래에 누가 env-dump 필드를 contract 에 잘못 추가하면 silent 누수.
→ `tests/test_crypto_dashboard_state.py::test_dashboard_json_does_not_leak_secrets` 추가: env 에 sentinel secret 7종(testnet key/secret·telegram token·gemini/news/cryptopanic/fred key) 주입 → `build_crypto_dashboard_state`(/nonexistent state, fetch_balance=False) → 직렬화 JSON 에 ① sentinel 값 부재 ② secret 키패턴(`api_key`·`secret_key`·`signature=`·`x-mbx-apikey`·`passphrase`·`bot_token`) 부재 단언. 순수 additive·display-only·flaky 0(고정 fixture).

### ⭐ 보완 2 적용 — per-engine avg_r gross fallback basis 명시 (Codex S2)
self-stack S3 → Codex S2 격상(strict net-R SSOT). `entry_algorithms[].avg_r` 는 net 경로(`recon_positions is not None`)에선 net-only(gross 둔갑 금지, `:592-595`), 그러나 reconstructor 전체 미가용(degraded)일 때만 legacy gross fallback(`:599-602`) 발화 — **basis 무표기라 consumer 가 net 으로 오독 가능**. → 양 분기에 `b["avg_r_basis"]` 추가: net 경로=`"net"`, fallback=`"gross_degraded"`. 렌더러가 "(net 미가용·gross)" 배지로 구분 가능. 순수 additive(consumer 미지필드 무시)·display-only·degraded-mode 정보 보존(제거 아닌 라벨). pytest 81 PASS(4 ops 파일).

### 기타 (S3 — display-only, defer)
| sev | finding | 처리 |
|---|---|---|
| S3 | `recent_trades[].r_multiple` = raw close-row gross 표시(같은 행 `net_pnl`/`fee` 는 net 교정). per-row 디테일, 헤드라인 왜곡 아님 | defer(아이디어 2로 net 동반노출 시 해소) |
| S3 | `dashboard_autostart` V2(9000) = DEPRECATED·default OFF | reject(이미 관리됨, 운영노트) |
| S2-uncert | governance `_value_state` 가 빈값 `KEY=` 를 "false" 리포트(report-only, 실 getenv 무영향) | defer |

### 생성 아이디어
1. ⭐**degraded gross-fallback 가시화**: per-engine 버킷에 `avg_r_basis: "net"|"gross_degraded"` 필드 추가 → 렌더러가 "(net 미가용)" 배지. degraded 상태 gross 오독 차단(표시전용). S3 #1·#2 동시 해소.
2. **`recent_trades[].r_multiple_net` 동반 노출**: 행에 이미 net `net_pnl`/`fee` 존재 → enrichment 지점(`:781-794`)에 `r_multiple_net` 1키 추가, per-row R 도 net 일관.
3. **safety-floor drift 가드 확장**(렌즈 A): governance 드리프트 테스트를 kill_switch 계열(`CRYPTO_KILL_FAIL_CLOSED_ENABLED`·`CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT`·`CRYPTO_FREQ_KILL_*`)로 확장 → 미래 누가 kill 플래그 default 를 unsafe 측으로 바꾸면 CI 가 적발.

### 백로그
- avg_r_basis 배지 · recent_trades net R · safety-floor drift 테스트 확장 · governance 빈값 리포트 구분 · outcome basis net 통일(infra/policy 와 공통).
