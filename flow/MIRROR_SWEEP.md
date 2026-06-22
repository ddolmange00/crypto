# flow↔engine 미러 스윕 — 진행 트래커 + 루프 재개 프롬프트 (SSOT)

> **이 파일 하나만 읽으면 어느 세션이든 스윕을 정확히 이어받는다.** (대표님 2026-06-21: "루프 나중가서도
> 작업내용 기억 가능하게") — 컨텍스트 리셋·다른 세션·다음 턴 전부 이 파일 = 재개 상태.
> 권위: 진행상황·절차·규칙 = 본 파일 / 엔진별 상세 = `flow/<layer>/<pkg>/{plan,research}.md` / 전역 = `pipeline/improvements/PHASE_STATUS.md`.

## 0. 목표 (북극성)
세계 최고 수익률·정확도의 코인선물 자동매매 시스템(끝과 끝까지 발라먹는 단타·스윙). 안전은 제약(코드가드)이지 목표 아님.
**flow 는 engine(코드)의 1:1 미러** — engine leaf 엔 알고리즘 `.py`, flow leaf 엔 그 자리에 **`plan.md`+`research.md` 2파일**.

## 1. 규칙 (불변)
- **구조**: `flow/<layer>/<pkg>/{plan.md, research.md}` — engine 폴더 그대로 미러. **파일명 pkg-naming 금지**(`signal.md`❌ → `plan.md`✅, 대표님 2026-06-21).
  - `plan.md` = 그 엔진 **대표 소개 + 계획 → 완료 시 완료보고서**(목적/구조도/알고리즘/설계/완료사항/감사보고서).
  - `research.md` = **자료조사·생성적 아이디어·감사 findings** 날짜 누적.
- **한 루프 = leaf 폴더 1개**. 흐름 순서: observe→decide→risk→execute→manage→learn→infra.
- **이미 완벽해 보여도 패스 금지** — 알고리즘 정밀분석→버그/보완점 찾기→수정→완료보고서. (단 투기적 fallback 가드 추가 금지 = 0-C, 진짜 버그/개선만.)
- **안전 불변**: mainnet 실주문 차단·kill_switch 우회 금지·심볼제한. S0(실거래누수/lookahead/킬스위치우회) 발견 즉시 차단, S1~S3 보완입력.
- **성능검증(AUC/IC/PF)은 전 컴포넌트 완성+봇ON 후 *제일 마지막*** ([[feedback_design_first_data_last]]). 매 슬라이스는 설계·토대·observe-safe·정확성까지.

## 2. 한 루프 절차
```
① 자료조사  → research.md  ★**설치된 CLI 스택을 Bash로 직접 구동**(검증된 명령):
     · exa 시맨틱검색: `mcporter call exa.web_search_exa query="..." numResults=5 --output text`
     · 웹/아티클/GitHub README: `curl -s --max-time 40 "https://r.jina.ai/<URL>"`
     · GitHub: `gh search repos "..." --sort stars --limit 8` / `gh repo view <o/r> --json stargazerCount,description`
     · X: `twitter -c likes ddolmange00 -n 30 --full-text` / `twitter search "..." -n 10` / `twitter tweet <id>`
     · YouTube 자막: `yt-dlp --write-sub --skip-download`. agent-reach 스킬(=이 스택 라우터)도 가용.
     ⚠️**researcher 서브에이전트는 Bash 없음 → CLI 못 씀(2026-06-22 근본결함).** 웹 조사는 **메인루프 Bash** 또는
     **general-purpose 서브(Bash 보유)**로. 검색결과=가설→실코드 대조 0-A. 생성적 아이디어 렌즈. hype 검증(star/백테/벤더 과장 기각).
② 구현계획  → plan.md
③ 구현/코드 정밀감사·보완  (감사는 read-only researcher/Explore 다그룹 병렬 OK[코드읽기엔 Bash 불요], 프롬프트 매번 업그레이드.
                            단 *웹 SOTA* 는 ① 처럼 Bash 가능 경로로. 투기가드 금지 0-C.)
④ 검수  (/deep-review ≥2 적대렌즈 자급스택 + 자가검증[호출부·계약·부호·lookahead] + **Codex MCP 독립검수 적극**.
        ⚠️**2026-06-22 대표님 교정**: Codex 살아있음 — `codex exec` CLI 경로만 죽음, **`mcp__codex__codex` MCP 도구는 정상**
        (`cwd`=프로젝트·`sandbox=read-only`·`approval-policy=never`·`config={"model_reasoning_effort":"xhigh"}`). "Codex 다운"을
        소극성 핑계로 쓰지 말 것. review_priority(★) leaf 는 Codex MCP 로 REFUTE confirmatory 필수. 버그+아이디어. **S0만 차단.**)
⑤ 보완 → ⑥ 재검수 → pytest PASS
⑦ 완성: plan.md 를 완료보고서로 갱신 + 커밋 + 본 트래커 체크 갱신
```

## 3. 진행 현황 (✅완료 / 🟡부분 / ❎대기)  — **매 루프 끝에 갱신**
| # | layer | pkg | 상태 | 커밋 | 비고 |
|---|---|---|---|---|---|
| 1 | observe | **analysis** | ✅ | `1ccc25c` | 51파일 감사 S0/S1=0, A1 breadth N/ρ̄ 정합·A3 fail-closed, Codex xhigh S0=0 |
| 2 | observe | market_context | ✅ | `f682616`+M-1 | 감사 S0/S1=0 + M-1 Amihud illiquidity observe metric(record-only, Codex xhigh S0/S1/S2=0). 잔여 M-2~M-5=데이터/order-path 게이트(후속) |
| 3 | observe | scanner | ✅ | (이 커밋) | 21파일 감사 S0=0(mainnet 공개GET 경계 clean) + F1/F2/F3 social 미래-ts lookahead·aware 위생(5592 PASS, 자급검증 — Codex 다운). backlog: stablecoin kill가드·WS-CVD forming·classifier SSOT |
| 4 | observe | regime | ✅ | (이 커밋) | 5파일 감사 S0/S1=0 + ⭐regime=소프트 prior 도리준수 확인(5소비처 방향 hard-veto 0). F-clean dead 방향-veto 프로퍼티 제거 + M-1 VR/ER record-only 축(5597 PASS, 자급검증). **observe 계층 4/4 ✅** |
| 5 | decide | signal | ✅ | (이 커밋) | ~86파일 4그룹 감사+웹SOTA S0/S1=0(성숙·forming-drop 이중방어·부호 전엔진 clean·alt_gate 차단부호 정확). docstring 드리프트 3건 정정(④-D′ tilt 거짓라벨). backlog: multi_tf √N_eff·online eligibility·consensus 실측상관 |
| 6 | decide | scenario | ✅ | (이 커밋) | 6파일 order-path 코어 감사 **S0 4축 clean·S1=0**(born_pct 부호·좌표 lookahead·frozen-mutation·kill우회). 코드결함0 → 변경없음(order-path+Codex 다운=대표님/Codex 게이트). backlog: maker-fill·expected-net-R observe |
| 7 | decide | thesis | ✅ | (이 커밋) | 3파일 감사 S0/S1 code defect 0. ⭐D1~D8 방향 hard-veto ZERO(도리#1 준수: D1좌표/D2 RR/D6 panic=방향무관, D3 regime=journal-only veto 폐기). stale docstring 정정(배선 bot.py→pipeline). backlog: rvol parity·D2 expected-net-R |
| 8 | decide | grade | ✅ | (이 커밋) | 5파일 감사 S0/S1=0 전부 clean. 등급↔레버리지 단조성 정상(80/70/60→A+/A/B/C→레버리지/사이징 단조 역전0)·lookahead 없음(engine_params default OFF)·kill우회 불가. 코드변경0(order-path/risk). **decide 4/4 ✅** |
| 9 | risk | **risk** | ✅ | (이 커밋) | 23파일 자급 5-렌즈 + **Codex MCP confirmatory**(살아있음, 대표님 교정) 감사 **S0/S1=0**. ⭐코드증명 invariant(Codex 독립확인): carve-out SL-배타성·D8 tighten-only·kill 우위(손상→진입fail-CLOSED)·방향 hard-veto ZERO·lookahead 0. Codex 가 self-stack 맹점 1건 적발=**event_reduce None-branch ALL_BLOCK 우회(S2→leaf #11**, reduce_only·prod 주입됨이라 S0 아님). leaf #9 코드변경0(order-path→Codex/대표님). pytest 480 PASS. backlog: weekly/max-DD breaker·corr-adj heat·Kelly √N_eff. **risk 1/1 ✅** |
| 10 | execute | **entry** | ✅ | (이 커밋) | 11파일 감사 + Codex MCP **S0/S1=0**. facade=후보 정규화기(주문X·broker/risk 미접촉)·**dual-impl 아님**(단일 직렬 enqueue→fire 경로, Codex HOLDS). dead surface(EntryEngine 게이트·entry_plan·system_registry)=clarity docstring 보완. ⭐**대표님 채택 2-leg 블렌딩 평단 RR 게이트** 설계(ENTRY_ORDER_REDESIGN §7, fill≈0 치료)+Codex S1 5건 반영(F2+F3 원자·leg분할·carve-out 좁게·학습위생). pytest 96 PASS |
| 11 | execute | **execution** | ✅ | (이 커밋) | 최대 leaf 66파일 13k LOC, 자급 3렌즈 + Codex MCP **S0=0·S1=0(감사시점)**. ⭐mainnet 누수 0(3중게이트)·킬우회 0(event_reduce 유일 raw=fix 적용)·방향veto 0·회계/SL 부호 정확. **보완 2건**: event_reduce None-branch ALL_BLOCK fix(Codex SAFE)·reversal status 드리프트 정정. ⭐**신규 확정 S1=coid 멱등 double-fill**(uuid coid+scenario_queue retry, Codex 검수3 yes)→별도 codex_required 슬라이스. pytest 150+ PASS. **execute 2/2 ✅** |
| 12 | manage | **manage** | ✅ | (이 커밋) | 출구엔진 5,611 LOC 20+파일, 자급 3렌즈 + Codex MCP **S0/S1=0**. SL no-retreat(set_stop_loss lock)·carve-out SL-배타성·disaster backstop·kill우회0·reduce_only·lookahead0·pyramiding Σrisk·adopter 무방비window0 전부 코드증명. ⭐**보완=tp_downward TP-vs-current-SL geometry 가드**(Codex 적발 S2: ratchet-SL 너머 손실측 TP 하향, 리드 disproof 를 Codex repro 가 반증=독립성 실증). pure function 가드+test 3건, Codex 재검수 5/5 PASS, pytest 14+회귀 PASS. ghost-drop/adopter S1-uncert=Codex non-issue 판정 |
| 13 | manage | **monitor** | ✅ | (이 커밋) | preset_safety 198 LOC + flat monitor.md 폴더 이전 완료. 자급 read + Codex MCP S0/S1=0. ⭐**보완=preset_safety 실작동 불능 복구**(Codex 적발: same-pair_id 매칭이 실 trade_logger 규약[opener.pair_id=closer.id]과 달라 실데이터 0매칭=silent no-op → id-map+mode+lookahead+daily-agg+crash 방어. Codex 실증 313매칭/STOP 도달). pytest 10 PASS(회귀3). **manage 2/2 ✅** |
| 14 | learn | **review** | ✅ | (이 커밋) | ~10k LOC 25+파일, 자급 3렌즈 + **Codex MCP /codex-quant(§6 강제)** **S0(lookahead)=0·S1(survivorship/net-R)=0**. ⭐Codex 검수1 lookahead HOLDS 4축(reconstructor closed-only·인과창 2s grace·shadow forward·rollup archival)·검수2 survivorship/net-R SSOT HOLDS. ⭐**보완 3건**(learning-loop 하드닝): future_grace 단일상수(120s 누설 재발 drift 차단)·data_rollup win=net(gross 낙관오염)·engine_health 주석. pytest 244 PASS |
| 15 | learn | **ai_native** | ✅ | (이 커밋) | 8.5k LOC 20파일, 자급 2렌즈 + **Codex MCP §6 강제** **S0(lookahead+order-path)=0**. self_evo=CLOSED net-R·watermark·bounded·LLM order-path 이중게이트·carve-out 미도달·no-retreat·HOLD fallback. ⭐**S1 신규(Codex 적발, 자급 맹점)**: weapon_weight 자동학습 **ARMED**(.env:61 SCHEDULER=1·override·실행흔적, 자급 "default OFF" 오판) — 표본누적 시 OOS 없는 in-sample 자동적용 snooping. bot_scan.py:690 주석 정정 + **task chip(대표님 결정: 비활성/WFA게이트/수용)**. **learn 2/2 ✅** |
| 16 | infra | **common** | ✅ | (이 커밋) | 84 LOC(atomic_io·env), 리드 read + Codex MCP **S0/S1=0**. env=0-A 모범(발산 ""의미 보존). ⭐**보완=atomic_io 공유-tmp→pid-unique**(#9 적발: CLI --apply↔봇 cross-process torn-write 차단, kill_switch.json 등 안전 영속 강화, risk_engine 패턴 정합). Codex ①~④ PASS·SAFE·orphan 무해. pytest ~220 PASS |
| 17 | infra | **state** | ✅ | (이 커밋) | 620 LOC 7파일, 리드 read + researcher + Codex MCP **S0=0**. singleton 정상경로 robust·regime lookahead 0·position broker SSOT 정합. ⭐**S1×2**: ①보완=position/regime non-atomic write_text→atomic_io 전환(byte-identical, Codex PASS) ②chip=singleton stale-lock TOCTOU(더블인스턴스 race, flock 전환 task_18fce6db). dormant 3모듈(cooldown/exposure/session)=SYSTEM_ARCHITECTURE doc-drift. pytest 121 PASS |
| 18 | infra | **policy** | ✅ | (이 커밋) | 1038 LOC 4파일, 리드 read + researcher **S0/S1=0**. shadow_policy_lab=lookahead 0·auto-apply 0(live_policy_change=False·human gate)·tier_policy_resolver fail-safe(unknown→small_alt 보수·resolve실패 fail-CLOSED). ⭐**보완=shadow_policy_lab tier 이중구현→classify_symbol_tier SSOT 위임**(label-preserving 검증·alt_gate IMP-055 선례). pytest 108 PASS. backlog: outcome net 통일·addon hi=2.0 천장·bootstrap Sharpe |
| 19 | infra | **ops** | ✅ | (이 커밋) | 4456 LOC 9파일(display/audit/registry, review_optional). researcher 2렌즈 + **Codex xhigh confirmatory 3축 REFUTE → S0/S1=0**. crypto_dashboard_state=순수 display(order-path mutation 0·유일 write=자신 JSON atomic)·net-R SSOT(gross 둔갑 가드). fetch=mainnet 공개 GET ticker + testnet HMAC balance read-only(발주 0). env_governance=read-only 감사도구(드리프트 0). 플러그인 레지스트리 무결(folklore default-OFF). ⭐**보완 2건**: ①secret-leak 회귀방지 테스트(env sentinel 7종→JSON 누수 단언) ②per-engine avg_r gross-fallback `avg_r_basis` 명시(Codex S2, net 둔갑 차단). pytest 81 PASS(4 ops) |
| 20 | infra | **notify** | ✅ | (이 커밋) | 650 LOC 3파일(Telegram notifier + 명령 봇). 리드 2파일 read + safety-reviewer + **Codex xhigh 2축 REFUTE**. order-path 누수 0·kill 우회 0(killall ALL_BLOCK 보호SL carve-out 유지)·allowlist 우회 0·injection 0·crash 전파 0. ⭐⭐**Codex 가 self-stack "token 누수 이론상만" REFUTE→S1 재현**(CPython 3.9.6: scheme 없는 base→ValueError full-url / malformed token→InvalidURL token-path 가 raw 로깅 누수). **보완 3건**: ①token redaction 양 모듈(`_redact` 전 로깅/reason 사이트) ②allowlist fail-CLOSED+strip(빈값 거부·owner-lockout 수정) ③telegram.py no-raise 계약 복원. 회귀테스트 4(Codex repro 재현). pytest 22(notify)+85(소비처) PASS |
| 21 | infra | **ws** | ✅ | (이 커밋) | 1620 LOC 6파일(공개 스트림 + 계좌 user-data). safety-reviewer(4파일) + 리드 read + **Codex xhigh(user_data_stream 2번째 렌즈)**. fast_path=**dormant·notify-only**(signal_callback=텔레그램+로깅, executor/broker 0=order-path 무관)·testnet 공개스트림·지수 backoff. user_data_stream=**read-only CONFIRM**(주문/SL/청산 0)·**delta/ghost-drop CONFIRM correct**(test-locked)·testnet. ⭐**S2 listenKey 로그 누수 실증**(websockets 15.0.1 InvalidURI 가 listenKey-URL 을 str 에 담음=실증) + Codex 적발 latent S0-hardening(base_url 무검증). **보완 3건**: ①listenKey redaction(_redact) ②base_url mainnet-reject 가드(§2 fail-CLOSED) ③keepalive thread join. 회귀테스트 4. pytest 18+45 PASS |
| 22 | infra | **backtest** | ✅ | (이 커밋) | 2956 LOC 11파일(simulator/loader/optimizer/metrics). backtester(data/metrics/optimizer) + 리드 read + **Codex xhigh /codex-quant(simulator 2번째 렌즈)**. **lookahead 코어 안전**: HTF 닫힌-바 필터·primary 자신 close 만·enriched at_or_before·US 21:00 게이트 = 양 렌즈 CONFIRM(5627 pytest). net-R(fee 양쪽)·70/30 walk-forward holdout 확인. ⭐**S0-class forming-bar(양 렌즈 합의)**: data_loader end_ms=now 가 미완봉 소비, 라이브 IMP-250 drop 누락=parity 위반+학습루프 피드 → **보완=`_drop_forming_tail`**(라이브 parity, 회귀테스트). + simulator docstring 정직 caveat(intrabar TP-first·exact fill·fee·Sharpe √252·multiple-testing 낙관가정 공개). S1 backlog(deflated-Sharpe/WFE §6). pytest 111 PASS |

> flat 잔재 폴더 이전 완료: `flow/manage/monitor.md`→`flow/manage/monitor/{plan,research}.md` (#13, 2026-06-22). decide/signal·scenario 는 2026-06-21 정합 완료. **잔존 flat 0.**

## 4. 매 루프 마지막 브리핑 양식 (대표님 지정)
```
[7단계 중] N.<layer>
flow - N.<layer>
├─ <pkg>  ✅/🟡/❎  [커밋]  (검증: pytest PASS · Codex S0=0)
├─ ...
```
헤더 = 요약·검증·커밋수. 트리 + 슬라이스별(자료조사/감사/보완/검수/완료보고서) ✅. (ruff 미설치 → 그 자리엔 pytest EXIT·Codex S0/S1=0, 위조 금지 — [[feedback_slice_tree_briefing]].)

## 5. 🔁 재개 프롬프트 (이걸 그대로 던지면 이어감)
> 다음 세션/루프에서 아래를 그대로 사용:

```
flow↔engine 미러 스윕 계속. 먼저 flow/MIRROR_SWEEP.md 를 읽어 규칙(§1)·절차(§2)·현황(§3)을 복원해라.
§3 표에서 가장 위의 ❎(또는 🟡=감사미실시) leaf 1개를 골라 한 루프 수행:
자료조사(research.md, 설치된 검색스택 최대활용·서브에이전트 프롬프트 업그레이드)→구현계획(plan.md)→코드 정밀감사·보완
(이미 완벽해보여도 알고리즘 분석·진짜 버그/개선만, 투기가드 금지)→검수(Codex xhigh 영역슬래시 + 역할에이전트 ≥2 적대렌즈)
→보완→pytest→plan.md 완료보고서 갱신→커밋→§3 표 상태·커밋 갱신→§4 양식으로 브리핑.
안전 불변(mainnet차단·kill_switch·S0 즉시차단). review_priority(★) leaf 는 Codex/safety 우선. 봇 OFF 유지(observe-only는 재시작 불요).
```

## 6. 참고
- 작업방식 상세 = `pipeline/improvements/PHASE_STATUS.md` §Work Method + `AGENTS.md`. 검수 위임 = `.claude/rules/codex_delegation.md`.
- 컴포넌트 매핑(①시장분석~⑤포지션관리) = `flow/README.md`. 설계 SSOT = `pipeline/improvements/*_REDESIGN.md`.
