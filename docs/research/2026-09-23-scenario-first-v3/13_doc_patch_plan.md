---
type: research
status: active
owner_id: product-lead
updated: 2026-09-23
tags: [crypto, v3.1, design-evidence]
---

> **정본 아님.** 정본 = 루트 `STRATEGY.md`·`ARCHITECTURE.md`·`PLAN.md`·`plan/scenario_first_v3.md`(2026-09-23 v3.1 반영). 이 파일은 문서 반영안 원문 보존(D-6).

# v3 설계 반영안: 파일별·절별 계획 (operations-knowledge, 읽기 전용)

작업 기준: 2026-09-23 15:07~15:27 KST에 `date`로 확인했습니다. 파일 생성·수정은 0건입니다. 실행한 것은 파일 읽기, grep, wc, `git status/diff/log/show`, `./ctl bot status`, `df -h`, 생성기 메모리 dry-run입니다. dry-run은 `python -B` + `runpy`로 `build()`만 호출했고 docs 쓰기는 0입니다.

## 결론

1. **정본 배치.** 설계는 4종, 보완 부록은 1종입니다. 아래처럼 나눠 넣으면 ARCHITECTURE §10 규칙("매매 판단은 STRATEGY, 작업 순서는 PLAN")을 지킬 수 있습니다.
   - 매매 판단 → STRATEGY: v3.1 §A~§H, 부록 S-11(의미)·S-12~S-18.
   - 구조·데이터 → ARCHITECTURE: Rust/Python 설계, 데이터 수명주기 설계, S-02~S-05, S-19.
   - 작업 순서 → PLAN·plan/scenario_first_v3.md: 진행률 11눈금, check 표, 새 ID.
   - 원문 보존(정본 아님) → `docs/research/2026-09-23-scenario-first-v3/06~11`: v3.1 §I 작동 예시·§J·§K·§L, 설계 원문 5종.
   - 새 plan/backlog 파일은 만들지 않습니다.
2. **생성기 앵커 상태.**
   - 현재: 5장 모두 `empty`(파싱 실패) 블록 0, 노드 12개 '없음' 0, TEST-02 판정 42행, PLAN §2 ID 25개.
   - 헤딩 접두어를 보존하면 반영 뒤에도 0을 유지할 수 있습니다.
   - 깨지는 지점은 4곳입니다.
     - ① §6 `MGMT-01~06` 헤딩을 §F 이름으로 바꾸면 position 패널이 실패합니다.
     - ② T100~T137은 링크되지 않습니다. `\bT(\d{2})\b`가 두 자리만 잡습니다(build_cryptoplan.py:1482).
     - ③ `선행` 칸에서 `-b/-c/-e/-p/-d` 접미 ID는 링크되지 않습니다. 정규식이 `(?:-a)?`만 받습니다(:1480).
     - ④ "반례 28"이 하드코딩되어 있습니다(:36, :1525, :2081).
   - ②~④는 D08-b(생성기 수정)에서 고칩니다.
3. **반영 전에 lead가 판정해야 할 결함·사실 7건**

| # | 심각도(제안) | 내용 | 근거 |
|---|---|---|---|
| K-1 | S2 | 화면 진행률 오표시. 생성기는 PLAN §1 "완료 행 ÷ 전체 행"으로 계산하므로 현재 **5/14 = 36%**가 나옵니다. 설계 판정은 "0% 미도달"입니다 | build_cryptoplan.py:676-683, PLAN.md §1(완료 5행: V1·S01–S09·U0–U15·RF·W1) |
| K-2 | S2 | plan §1 P2 게이트 "BTC 1H에서 SC-RB·SC-SB 카드가 2026-09-18 경로에서 생성·ARMED·TRIGGERED 되는 것을 재생으로 재현"(plan:11)은 v3.1 FX-0918-A 결과("1H·4H 카드 0건")와 정면으로 충돌합니다. 그대로 두면 fixture를 통과시키려는 튜닝 압력이 생깁니다(SAF-14 위반 경로). v3.1 §J와 부록 S 어디에도 이 줄의 처분이 없습니다 | plan/scenario_first_v3.md:11 |
| K-3 | S2 | AGENTS.md 작업트리가 **16,494B**로 이미 상한 16KB(16,384B)를 넘었습니다. HEAD는 14,854B입니다. SAF-18(S0 구역 확장)과 §10(cargo 명령) 추가는 먼저 지우지 않으면 불가능합니다 | `wc -c AGENTS.md`, `git show HEAD:AGENTS.md \| wc -c` |
| K-4 | 사실 갱신 | 재기동 주체를 찾았습니다. 커밋 `b70d00fa`(2026-09-23 14:50:51 KST, 다른 세션): "데스크 `_ensure_observe_mode_bot`이 kill 래치 ON이면 `ctl bot start`로 기동 → 07:49·13:15 재가동". 설계 4종과 부록의 "재기동 주체 미확인"은 "원인 수정 커밋 있음, 효과는 24h start 마커 0으로 검증 대기"로 고쳐 반영합니다. 15:26 KST 실측: **미가동**, 마지막 start 13:15:35 KST, 마지막 stopping 05:24:01Z, kill 래치 ON(epoch 103), 포지션 0 | `git show b70d00fa`, `./ctl bot status`, logs/v3_runtime.log:2710638·2712425 |
| K-5 | S3 | ARCHITECTURE §10("crate·계약 객체는 `cargo metadata`·`grep "^pub struct"`로 실재 확인 뒤 §1·§2를 고친다")이 설계 반영과 충돌합니다. rust/에는 pub struct/enum이 0개이고(.rs 144줄), §2는 이미 목표 계약입니다 | `grep -rn "pub struct\|pub enum" rust`(0건), ARCHITECTURE.md:166 |
| K-6 | S2 | 부록 N-1(수량 양자화)은 수량만 고쳤습니다. 손익은 다시 계산하지 않았습니다(I-1b +31.9, I-2 +218, I-4 +55.6/−24.5/−52.5). 요약 벡터로 넣기 전에 다시 계산해야 합니다 | 부록 S-01 N-1 표 |
| K-7 | S3 | 인용 줄 번호가 어긋난 곳이 있습니다. MMR 표는 `venue_bracket.py:73-80`입니다(비평이 적은 :36-38 아님). leverage docstring은 `risk/liquidation.py:67`입니다(부록이 적은 :66 아님). 반영할 때는 확인된 줄 번호를 씁니다 | `sed -n` 확인 |

- 참고 실측
  - 디스크: C: 158G, G: 150G 여유(15:27 `df -h`). 14:04의 170G/161G보다 다시 줄었습니다.
  - STRATEGY §0-2에는 D-11이 없습니다(D-10 다음이 D-12, S3).
  - 루트의 `SCENARIO_FIRST_MASTER_SPEC.md`는 `docs/research/.../gpt/` 사본과 sha256이 다릅니다(범위 밖, 한 줄 제안).

---

## 1. 배치 규칙 (무엇을 어디에)

| 설계 내용 | 정본 | 이유 |
|---|---|---|
| 카드·LSM·여지·사이징 의미·관리·보호 의미·kill 의미·mark 폴백 판정 규칙·파라미터·반례 T | STRATEGY | 매매 판단(ARCH §10). T의 SSOT는 §13입니다(PLAN §2 머리) |
| crate 의존·모듈 소유·계약 객체·결정론 헌장·저장 계약·커널 입력 레지스트리·예산·워터마크 임계·프로세스 | ARCHITECTURE | 구조·데이터 |
| 진행률 11눈금·check 표·새 ID·게이트 명령·되돌림 규칙·BURNED 시드 목록 | PLAN(요약) + plan/scenario_first_v3.md(상세) | 작업 순서. 새 backlog 파일 금지(AGENTS §6) |
| Rust `fn` 시그니처 블록(v3.1 B-8·C-8·D-6·E-8·F-12), Rust §2-2 모듈 파일 표 | plan check 행의 '파일·모듈' 열 + 원문 보존 | STRATEGY는 판단만 담고, ARCH는 crate 수준까지만 |
| v3.1 §I 작동 예시·§J 변경점·§K finding 반영표·§L-6 위험, 비평 JSON | docs/research 원문 + 세션 결과 | 근거이지 권위가 아님 |
| AGENTS 문구(kill 명령·S0 구역·검증 명령) | **제안만** | 지침 파일. 대표님 지시로만(PRINCIPLES §7) |

---

## 2. 파일별·절별 반영표

크기는 모두 **추정(가정)**입니다. 현재 크기는 `wc -c` 실측입니다.

### 2-1 STRATEGY.md (270,154B → 추정 345~365KB)

| 절(현재 줄) | 현재 | 바꿀 내용 요지 | 출처 | 증감 | 생성기 앵커 주의 |
|---|---|---|---|---|---|
| §0-2 결정 표(16-41) | D-1~D-22(D-11 결번) | 결정된 것만 넣습니다(대기분은 PLAN §3). ① D-23~D-38 16행 추가. ② D-8을 "A군 = 정책 플래그(기본 false, 측정만) / B군 = 코드 불변식(설정 키 금지)"으로. ③ D-17: `risk_value = u(P)`, target = T1 근접 경계, room_min_r은 정렬별. ④ D-18: R0_plan/R_filled 분리, 미체결 예산 이월 금지. ⑤ D-20: P6 진입 = D-33, "PyO3로 커널 호출" → "주 경계는 프로세스·파일, PyO3는 순수 함수만" | v3.1 결론 5·§J, 진행률 C00-03, 부록 D-35~D-38, Rust §1-1 P-4 | +6~8KB | 첫 표 열(#/쟁점/결정/영향 절)과 D-1 셀의 `측정 사다리 1개**:`…`단계당` 문자열을 보존(:726) |
| §0-3·§0-4(42-53) | 이력 3행·목차 | 이력 1행 추가(2026-09-23 v3.1+부록 S). 목차의 §6·§20 설명 교체 | — | +0.7KB | `^### §0-3\. ` 보존 |
| §2 용어(:165, :176) | 승격 = "목표·러너 정책만 갱신", 우선순위 문자열 별도 | :165 → "목표·러너·보호선 갱신". :176 → v3.1 §F-3 단일 문자열 | v3.1 §F-3·§F-10 | +0.1KB | 7영역 표 두 개의 열 이름(입력/출력, 코드 패키지/계약 객체) 불변 |
| §3 OBS(184-260) | OBS-05 "9 전이" 계열, :203 "폐구간", :257 완료 시험에 "CONVICTION 미승격" | 절별 교체: OBS-03 ← B-2 생산자·탐색 범위 / OBS-04 ← B-1·B-3~B-7 2층·sTF 뷰 7단계·blocking 표·등급·PIT 산출 시점, relative_position 문장 통일 / OBS-05 ← C-1~C-5 21행·가격 원천·대역·형태 / OBS-07 ← C-6 결손 표. OBS-07에 S-16(1m·BOOK 행 분리), S-12(MARK 행), 저장 워터마크 효과 행(W3 = SCOUT 금지, W4 = 신규 0) 추가. :203 → 반개구간 `[open, open+interval)`. :257 "CONVICTION 미승격" 삭제. **C-7은 넣지 않고 ARCH §5로 보냄**(S-03) | v3.1 §B·§C, 부록 S-03·S-05·S-12·S-16, Rust §3-3 | +14~18KB | `## §3\. 시장관측·구조의 목표 상태` 접두어, `### OBS-01`~`OBS-07` 접두어, `**완료 시험:**` 줄 보존 |
| §4 STATE(261-308) | rank 행 겹침, :297 인용 | STATE-01④ 성숙도. STATE-03 ← first-match rank 전함수 + map_bias_source. STATE-04 ← 정렬 단일 규칙·BTC min()·SECONDARY SCOUT 예외·:297 인용 교정. STATE-05 ← 예정 거시 발표만, 펀딩 제외 | v3.1 §D-0·§F-9·§J | +2~3KB | `### STATE-03`/`STATE-04`, §4 `**완료 시험:**`(:306) 보존 |
| §5 SC(311-387)·트리거 문법(410-434)·PB02(:470)·주력 범위(:524) | 무효화 3층, emergency 3표현, 분기 3값 | A-1 공통 원칙, A-2 카드 4종, A-3 변형·레시피, A-4 비대상, D-1 카드 수명, D-2 논지 = 짝 발화, D-3 심볼 안 충돌, D-4 결정적 키(배분 수행 주체 문구는 campaign, S-02), D-5 재진입, D-6 TTL, E-1 단계표, E-2 I·E 식. 트리거 문법은 ACCEPT 계수·BREAK_FAIL = mid·LEAVE = n_leave·ε·departure_ok로. T33은 "시장가·종가 추격만 금지"로 한정 | v3.1 §A·§D·§E-1·§E-2·§J, 부록 S-02 | +10~13KB | `### PB-CORE` 표의 "시나리오" 행(:563), `#### 공통 트리거 문법`, `### PB0N · `, `**가설:**`, `#### 주력 범위` 보존 |
| §6 MGMT(528-607) | MGMT-00~07 구판 | **헤딩 ID는 유지하고 본문만 §F로 교체.** MGMT-00 ← F-1(S-15: R7 → THESIS_DEGRADE). MGMT-01 ← F-3 R0~R19 + 우선순위 문자열. MGMT-02 ← F-4 T 매트릭스·규칙 C. MGMT-03 ← F-6 PYRAMID 식. MGMT-04 ← F-5. MGMT-05 ← F-2 보호 2선 + "새 E_rt는 다음 1m 경계의 ③부터"(S-03) + S-12 판정 요지. MGMT-06 ← F-10 PROMOTE·REPLAN + F-11 청산 사유. MGMT-07 ← F-7·F-8 HOLD_CHECKPOINT·F-9 + §23-4 채택/기각(S-14). F-12 kill은 §8 RISK-06으로 이동 | v3.1 §F, 부록 S-03·S-12·S-14·S-15 | +5~7KB | position 패널이 `MGMT-01`~`06`을 읽음(STAGE_PANEL_SPEC). STRATEGY 안 `MGMT-0x` 참조가 59곳이라 ID 유지가 가장 적게 깨짐 |
| §7(608-654) | LAB-R01 헤지 | D-27(one-way)과 맞추는 1줄 | v3.1 D-27 | +0.2KB | `LAB-R00/01`, `#### 반드시 비교할 기준선` 보존 |
| §8 RISK(655-733) | liq k=3, 클램프, kill 1종 | RISK-00 ← E-3 u(P)·R0_plan/R_filled, 클램프·EVENT 배수 삭제. RISK-03 ← admission_key + allocate `CAPACITY_RANKED_OUT`. RISK-04 ← F-6 레이어·캠페인 제약. RISK-05 ← E-6 + S-13(ISOLATED, L* = E 조건을 만족하는 **최고** 레버리지, equity_basis, 증거금 물리 한도, `max_total_margin_fraction` = D-8 A군 플래그). RISK-06 ← AuthorityState·KILL 2종·genesis KILL_ENTRIES·inbox 판독 불가면 fail-closed(S-11의 **의미만**. 함수·파일 경로는 ARCH) | v3.1 §E-3·§E-6·§D-4·§F-6·§F-12, 부록 S-11·S-13 | +5~7KB | `### RISK-01`~`06`, §8 `**완료 시험:**`(:730) 보존 |
| §9 EXEC(734-791) | 가격 기준 일반론 | EXEC-00 ← E-4(p* 정확 선형식·3·cost 하한)·E-5 페그·시간 상자·taker 0. EXEC-01 ← mark 폴백 사슬 S1~S4·PROT_UNION·`_LATE`·MARK_UNAVAILABLE(S-12). EXEC-04 ← 상주 stop 모형·EXIT 내부 순서. EXEC-05 ← C-8 재기동 복구 | v3.1 §E-4·§E-5·§F-2·§C-8, 부록 S-12 | +4~6KB | `### EXEC-01`~`05`, `ACCOUNT-01`, §9 `**완료 시험:**`(:788) 보존 |
| §10 EVID-00(794-815), :810 | 절제 6축, "같은 기간" 비교 | 절제 ⑦~⑲, 1급 지표(E-8), FX 강등, BURNED 분류 규칙("열람 확정 불가 = BURNED", 단위는 (심볼, 창)), P5 3값, M1 대상 = H1 tier policy_fingerprint(S-07), 조기 경제성 계속 조건(S-18), H-0 튜닝 규약. :810 → "기준선 창 = 2026-09-18T08:07Z~09-22T22:40:29Z, 봉인 원장 대 v3 재생"(S-09·S-10) | v3.1 §H-0·§H-3·§E-8, 부록 S-07~S-10·S-18 | +4~6KB | `### EVID-01`~`06` 보존 |
| §12 PARAM-00(899-925) | 구 표 2.3KB, :913 liq_distance_k, :916 be_fallback, :917 emergency_buffer | 교체: H-1 표(+S-13 6행, 격자 열 제목 "후보 격자(R07-a 목록에서만)"), H-2 삭제 목록, R07-a 38설정 표(S-17). :916 근거 → "D-2 비교 arm 전용". :923에 config/engine 2등급 | v3.1 §H-1·§H-2, 부록 S-13·S-14·S-17 | +10~12KB | `### PARAM-01` 보존(setup 패널) |
| §13 TEST-01(979-1023)·TEST-02(1025-1072) | "필수 반례 28개" 제목 아래 실제 42행, 판정 42행 | 제목 → "필수 반례 T01~T137"(접두 `### TEST-01 · ` 유지). T32·T35·T36 문구(G-3), T42(S-16). 행 추가: T43~T109(v3.1 §G-2), T110~T125(부록 S-06 표), T126~T137(부록). 열 순서는 ID/주입/기대를 유지하고 새 열은 뒤에. TEST-02에 T43~T137을 `**MISSING**(v3 설계)` 행으로 넣고 요약 줄을 "**COVERED 21 · PARTIAL 5 · MISSING 111"로 재계산. "#### FX 계약 벡터 요약" 표(FX-0918-A/B, I-2~I-5, N-1 양자화 + 손익 재계산 뒤)는 `#### 설계·구현·경제성 완료는 분리한다` 뒤에 | v3.1 §G·§I, 부록 S-01·S-06·N-1 | +26~32KB | TEST-02 행이 없는 T는 heat 칸이 PARTIAL 색으로 잘못 표시됨(`VERDICT_CLASS.get(v,"v2")`, :1556). 경계 헤딩 `#### 계약 실재 확인`, `### COVER-01 · ` 보존 |
| §14(1093-1189) | :1113 "1R 미만 BE 금지", :1115 "feasibility k=3", :1128 `pyramid_proof_r`, :1150 "TTL·T1 사건으로 대체" | :1113 ← S-14 교체문. :1115 → "E 기준 feasibility(§E-6)". :1128 → 레벨 사건 불타기(§F-6). :1150 → HOLD_CHECKPOINT. §14-4는 D-37 결과대로 | 부록 S-14, v3.1 §F-8 | ±0.5KB | `### §14-N.` 첫 표의 열 수와 마지막 열("차이 → PLAN") 유지 |
| §15(:1207) | 보유 ≤4h 문구 | → HOLD_CHECKPOINT | v3.1 §J | ±0.1KB | 생성기가 §15 표 9열을 **위치로** 읽음(r[1]~r[8]). 열 순서 불변 |
| §16 | Arm A 코드 지도 | 불변 | — | 0 | 16-0~16-14 표 보존 |
| §17 | v3 근거 목록 | 원문 06~11 파일 줄 추가 | — | +0.4KB | `#### S\d+ · ` 형식 유지 |
| §18·§19·§21·§22·§23 | :1753, §18-2 트레일 확대, :1905·:1906·:1910·:1944·:1948 | §18-0 vintage 1줄. §18-2 "트레일 확대" 삭제, "BE 플랫" → RESEARCH_CANDIDATE. §19 :1753 KILL_FLATTEN 구분. §21-3 `mmr_table.v1`(BNB 값은 결정 필요). §22 A8·A20 kill 2종·창 규칙. §23: :1905·:1906 → 연구 후보, :1910 → D-37, :1944 항목별 분리, :1948 `cluster_limit.enabled=false`(측정만) | v3.1 §F-9·§J, 부록 S-13~S-15 | +1.5~2KB | §17~끝이 code 페이지 '출처' 접힘에 통째로 들어감(:1819) |
| §20(1764-1835, 9.4KB) | 관리 매트릭스, proof_r, :1777 기본 행 | **헤딩은 stub으로 유지**: "정본 = §6 MGMT-01(R0~R19)·MGMT-02(T 매트릭스). 화면 파생 표는 D08-b". §20-5(대표님 원칙 → 행 대조)만 R행·T칸으로 다시 가리켜 남기고, §20-0~§20-4·:1777·proof_r 행은 삭제 | 부록 S-15. §20-5 보존은 이 반영안의 수정 제안(원문 추적, PRINCIPLES §1-2) | −6~7KB | STRATEGY 안 `§20-*` 참조 16곳은 모두 다시 가리켜야 함(검증 §5-6) |

### 2-2 ARCHITECTURE.md (23,883B → 추정 46~50KB)

| 절(현재 줄) | 현재 | 바꿀 내용 요지 | 출처 | 증감 |
|---|---|---|---|---|
| 머리말 :3, :5 | "2026-09-23 현재 정지", "컴파일 타임 아키텍처 테스트" | 측정 시각을 붙임(15:26 KST ctl 실측 미가동). "cargo test 트립와이어(소스 스캔) + 의존 그래프 테스트"로 | K-4, Rust §6-3 | ±0 |
| §0 Arm A 행 | "P6 dual-run이 필요할 때만 승인 후 다시 비교 실행" | D-36 결과로 교체(권장 (a): Arm A 라이브 영구 정지, 비교는 봉인 원장) | 부록 S-10 | ±0.1KB |
| §1 crate 표(:28-37)·:38 | crypto-data가 네트워크·Parquet 소유, store는 잎, py→runtime | 행 2·7·8·9·10과 :38을 부록 S-19 교체문으로. 목표 의존 그래프 블록 추가. **모듈 소유 표**(S-02): risk_geometry/room_gate/admission_key/thesis → scenario, allocate/sizing/feasibility/leverage_rule/thesis_health/manage → campaign, protection → shadow(map·scenario·campaign import 금지). 매매 의미는 서술하지 않고 STRATEGY 절 번호만 적음(S-01) | 부록 S-01·S-02·S-19, Rust §2-1·§2-3 | +2~3KB |
| §2 계약 객체(:42-65) | ProtectionState 1선, LevelEvent 9종 | CampaignView, ThesisSignal, AuthorityState/OperatorCommand, ZoneView/EpisodeGeom/LsmState, ProtectionState 2선(close_stop·realtime_stop·version), InstrumentSpec(+mmr·mmr_cum·mmr_table_version), CapabilityMask, RunKey/DecisionChain, RetentionPolicy·보존 클래스, StreamRegistry 추가. LevelEvent 열거는 v3.1 §C 사건 목록으로. :65 relative_position 문장 통일 | v3.1 §C·§F-2·§L-5 SAF-01, 부록 S-02·S-11·S-13, 데이터 §2 | +3~4KB |
| §3 데이터 플레인(:67-83) | 7행 표, DataFusion "배치·재생 조인", 보존 1문장, :83 "폐구간" | **저장 계약표 11행(a~k, writer 1개씩)**, **커널 입력 레지스트리 R1~R11**, 보존 클래스 8종, **예산 B_v3 76.5GB**, 디스크 게이트(여유 ≥ 115GB ∧ runway ≥ 30일, 20GB 초과 변동은 '불안정' FAIL), 작업별 preflight, 워터마크 W1~W5, 도구 역할(DuckDB는 VIEW만·레이크 쓰기 0, 데이터 §7의 DataFusion 행 삭제). :75 → "비기본 feature `sql`, 소비자 0". :83 → 반개구간. capability tier에 H1 mask 정의(S-07). 수치는 전부 `# unverified initial` | 부록 S-04·S-05·S-07, 데이터 §2~§7, Rust §6-6·§6-7 | +10~12KB |
| §4 프로세스(:85-94) | Python 패키지 4개 | crypto_contracts를 더해 5개. 인터프리터 역할(.venv-win RO, python/.venv, 전역 금지). LLM subprocess 경로. 정비 태스크. `operator_command()` 단일 함수·inbox | Rust §4-1·§4-3·§5-6, 부록 S-11, v3.1 §L-5 SAF-15 | +1~1.5KB |
| §5 결정론(:96-103) | :99 "실행 모델 seed" | **결정론 헌장 요약**: 수치 타입(Px/Qty i64 e8, Vol i128, Money i128 e16, Rate, Ts µs), 경계 반올림, 시간 헌장, 부동소수 허용 범위, 전순서 키·barrier·step ①~⑪(S-03 유일 정본), 정준 JSON·SHA-256, RunKey(release_bundle 제외)·DecisionHash 체인, 난수 0, 단일 스레드 + 심볼 catch_unwind. :99 seed 삭제 | Rust §3-1~§3-9, 부록 S-03 | +4~5KB |
| §6 이벤트 소싱(:105-111) | durable 목록 | AuthorityChanged·EventQuarantined·ProtectionTriggered·ProtectionSourceChanged·RetentionApplied·BarrierClosed(Tape) 추가(회전을 도입하면 SegmentOpened/Sealed도). 부팅 규칙 genesis KILL_ENTRIES. 원장 P0~P3 레인, 행 상한 16KB | 부록 S-04·S-11, 데이터 §3-3 | +1~1.5KB |
| §7 검증(:113-123) | :120 "같은 기간" | D-36 문구. 지도 parity 기준(인덱스 exact, 좌표 e8 ±1틱. pycompat는 oracle 쪽). Golden Decision Tape 형식. arch 테스트 3종 | Rust §5-4·§6-3, 비평 gap '과설계' | +0.8~1KB |
| §8 | Arm A 지도 | 불변 | — | 0 |
| §9 배치(:153-163) | 7줄 | python/src/crypto_contracts, rust/crypto-domain/schemas, tests/v3/{golden,holdout}, config/v3/holdout_ledger.jsonl, data/{lake(+_staging),runtime_v3,replay_v3,research_v3} | Rust §5-1, 부록 S-04 | +0.6KB |
| §10 갱신 규칙(:165-168) | 실재 확인 후 수정 | "목표 계약 = D08 승인으로 갱신하고 '(목표)' 표기 / 구현 실재 = cargo metadata·grep 대조" 두 층 | K-5 | +0.2KB |

- ARCHITECTURE와 plan/은 생성기가 읽지 않습니다(입력 5파일, build_cryptoplan.py:6). 앵커 위험은 없습니다.

### 2-3 PLAN.md (13,526B → 추정 23~26KB)

| 절(현재 줄) | 현재 | 바꿀 내용 요지 | 출처 | 증감 | 생성기 주의 |
|---|---|---|---|---|---|
| §0 목표표 G1~G9 | G2 "Arm A 09-18~09-23", G7 "M0·M1 판정" | G2 → 기준선 창(S-09). G7 → "판정 **기록**(D-33)". 본문에 3배지 1줄(설계 g/12 · 플랫폼 NN% · 경제 M0~M3) | 진행률 §1-1·§8 | +0.4KB | §0의 **첫 표는 목표표로 유지**(PLAN_T["0"]) |
| §1 슬라이스 표(1683B) | 완료 역사 5행 + P0~P8 | **결정 C1 권장안 (A)**: 10눈금 표로 교체(10%~100%, 열: 눈금·이름·상태·포함 ID·게이트 요지·기존 P). 완료 역사 5행은 삭제(CHANGELOG 대응 줄 존재 확인, "열린 것만 적는다" 규칙). 0 게이트(D08)는 §2 D08 행과 설계 배지로 | 진행률 §2·§4-4, 부록 S-06 | +1~1.5KB | 현행 식(완료 ÷ 전체)이 그대로 **k×10%**를 표시 → K-1이 코드 변경 없이 해소 |
| §2 작업 ID(6,762B) | 25 ID | **새 11행**: D08-b, I20-b, I20-c, I20-e, I21-a, I23-d, I32-p, I33-p, I34-a, I34-b, R07-a. '주차' 다음에 '눈금' 열 추가. **기존 행 수정**: D08 수용 "P0=0/P1=0" → "S0·S1 accepted 0 · 설계 check 12/12". I20 → 진행 중 표기로 되돌림 + 수용 "정지 실측 + 24h start 마커 0 + b70d00fa 효과 확인". I21 → holdout 부분은 I21-a로 분리. I22 +lake reader·StorageBudget·holdout 로더 거부·CoreSymbol·AuthorityState. I24 "9 전이" → "21행(L01~L21)". I26 수용에서 T73 제거. I28 "OFI = 1m 롤업(원시 0)". I29 "청산 k=3" → "E 기준 feasibility·ISOLATED·L*·MMR 표"(+T73·T131·T132). I30-a 선행 I29 → D08, 범위에 kill.py flatten·manage_execution kill-exit. I33 순서 재배치. I34 → I34-a/I34-b로 분할. I36 재정의(D-36). I37 +plateau·백업·레거시 처분. R06 착수 조건 T48. R07 잔여분. R08 +T22·T28. '작업 순서' 줄 → "눈금 순서(DAG = plan §1)" | 진행률 §5, 부록 S-02·S-05·S-07·S-09·S-10·S-13, v3.1 §J | +4~5KB | `선행` 칸의 `-b/-c/-e/-p/-d` 접미는 D08-b 전까지 링크 없음(표시는 됨). ID 열에 백틱·굵게를 쓰면 `id-` 앵커가 `strip("*` ")`에 의존 |
| §3 결정 대기(584B) | OWN-A·B·E | §6 묶음 A/B/C를 행으로 추가 + OWN-F(python/.venv 설치) + OWN-G(COLD 매체) + OWN-H(AGENTS 개정) + D08-b 승인. OWN-E 문구 갱신 | — | +2.5~3KB | 첫 표 형태 유지 |
| §4 안전 경계(:90) | "Rust는 컴파일 타임 부재 테스트" | → "cargo test 트립와이어 + 의존 그래프 테스트" | Rust §6-3 | ±0 | `## 4. ` 헤딩 유지(§3 끝 앵커) |

### 2-4 plan/scenario_first_v3.md (17,194B → 추정 50~58KB)

| 절 | 현재 | 바꿀 내용 요지 | 출처 | 증감 |
|---|---|---|---|---|
| 신설 §0 진행률 산정 규칙 | 없음 | 3배지, check 필드(`check_id`·소유 ID·명령·기대 정규식·증거·T·층), green 4조건, `P = 10k + ⌊10·g/n⌋`, %를 올리지 않는 것, 판정 절차. n은 0 게이트에서 동결 | 진행률 §1-1~§1-6 | +2KB |
| §1 단계 게이트(P0~P7, :5-16) | :10 "LSM 9 전이", **:11 P2 = 09-18 카드 TRIGGERED 재현(K-2)**, :14 "M1 하한 > 0", :15 "P5 PASS" | **11눈금 게이트 표**로 교체(포함 ID·산출물·게이트 명령 → 기대 출력·T·대표님 확인·롤백). DAG(§4-2)·병렬 줄기(§4-3)·되돌림 규칙(§7) 추가. P2 문구 → "FX-0918-A 1회 보고(비게이트, 카드 0 예상) + FX-0918-B 주입 벡터 T101 재현". P5/P6 조건 → D-33. 디스크 게이트 115GB(S-05). 기존 P 열로 매핑 유지 | 진행률 §2·§4·§7, 부록 S-05·S-06, K-2 | +6~8KB |
| §2 ID 상세(:18-124) | 25절 | 각 ID 절 아래 **check 표 C<눈금>-<nn>**(진행률 §3의 약 130개). 부록 반영분: C10-14(kill 배선, S0 검수), C50-14(조기 경제성), T73 이동(C50-04 → C60-06), C10-04 = 115GB, C90-11 T 배정(S-06). C10-03 → "원인 커밋 b70d00fa, 효과 검증"(K-4). **새 11절**. I20 절: 완료 표기 제거, S-09 두 창 문장. **I21-a 절: BURNED 시드 표 B01~B08**(S-08). I30-a 절: 처분 대상 범위(§14-8은 30%에서 신설). :49 "9 전이" → 21행. :72 k=3 삭제. :100 fixture 문구 → FX-0918-A/B. :120 "표본 3일" → "5년". Rust W01~W24는 check 행의 '파일·모듈' 열로 흡수하고 별도 표는 두지 않음 | 진행률 §3·§5, 부록 S-02·S-05·S-06·S-08·S-09·S-11·S-18, Rust §9-2 | +25~30KB |
| §3 산출물 위치 | 1줄 | python/src/crypto_contracts, tests/v3/golden·holdout, config/v3/holdout_ledger.jsonl, data/replay_v3·research_v3 | 부록 S-04 | +0.3KB |
| §4 옛 ID 이관표 | v2 → v3 | "I34 → I34-a·I34-b", "I21(holdout) → I21-a" 행 | 진행률 §5 | +0.2KB |
| §5 하지 않는 것 | 10항 | + DataFusion 결정 경로 · rand/ChaCha · Kraken·Deribit 라이브 어댑터 · L2 diff·bookTicker 원시 저장 · pycompat 운영 커널 · Python/DuckDB 레이크 쓰기 · Arm A 라이브 dual-run(D-36 (a)) · disposition parity(CON-22) · fixture 통과용 파라미터 변경(SAF-14) | 부록 S-03~S-05·S-10, 비평 CON-22 | +0.6KB |

### 2-5 기타 파일

| 파일 | 바꿀 내용 요지 | 증감 |
|---|---|---|
| aibrain/state/STATUS.md(2,035B) | 불릿 4개 교체. 현재: v3.1+부록 S 반영, 플랫폼 0% 미도달·설계 g/12. 가동: 15:26 KST 미가동 실측 + 재기동 원인 b70d00fa, 효과 검증 대기. 다음: 0 게이트 결정 묶음 A/B/C. 결정 대기: PLAN §3. `- **현재**:` 형식 유지(생성기가 `- ` 불릿을 읽음), 한 화면 ≤ 2.5KB | +0.3KB |
| PHASE.md :19·:21 | "P0=0/P1=0" → "v3.1+부록 S 반영·재검수(S1 5·S2 13 처분표)". 진행률 막대 참조 1줄 | ±0 |
| docs/research/2026-09-23-scenario-first-v3/ | 원문을 그대로 보존: `06_scenario_engine_v3_1.md` · `07_rust_python_env.md` · `08_data_lifecycle.md` · `09_progress_0_100.md` · `10_appendix_S_gap19.md` · `11_critique.md`(비평 JSON). 각 파일 머리에 1줄: "정본 아님 · 정정 = 10 · 반영처 = STRATEGY/ARCH/PLAN". **원문은 고치지 않음**(부록 '반영 순서 4'의 삭제 문구는 원문 편집 대신 10번 파일이 대체). 폴더 README와 docs/research/README.md 색인에 행 추가(생성기 절 9가 읽음) | 추정 +150~200KB |
| pipeline/results/session_20260923_v3_design_completion.md | 새 세션 결과 1개(AGENTS §6 형식: 목표·변경 파일·실행 검증·남은 위험) | 신규 |
| CLAUDE.md | 변경 없음(`@AGENTS.md` import만) | 0 |
| AGENTS.md | **제안만**(§6 C5). 현재 16,494B > 16,384B | 순증 ≤ 0 필수 |
| 다른 세션 미커밋 파일 | `00_auto_trade/src/auto_trade/storage/scenario_store.py`, `research/lab/backtest/target_playbooks_v1/integration/timeframes.py`는 손대지 않고 add에서도 제외 | — |

### 2-6 비평 gap·부록 S → 반영처 대조

| S | STRATEGY | ARCH | PLAN/plan | 원문만 |
|---|---|---|---|---|
| S-01 모듈 의미 두 벌 | §13 T126, FX 요약(N-1) | §1 모듈 표는 절 번호만 | C60-03 | Rust §2-2(10이 대체) |
| S-02 crate 배치 | §5 D-4 문구 | §1·§2·:38 | T73 → I29, C10-10 | — |
| S-03 스레드·순서 | MGMT-05 1줄, T130 | §5 | C40-06·C80-07 | v3.1 §C-7·§F-2 원문 |
| S-04 저장 계약 | — | §3 표 | C10-05·C20-09/12·C80-05 | 데이터 §3·Rust §5-1 |
| S-05 레지스트리·예산 | OBS-07 워터마크 효과 | §3 | I28 문구, C10-04 | — |
| S-06 사다리 단일화 | §13 T110~T125 | — | PLAN §1, plan §0·§1 | 나머지 3 사다리 |
| S-07 M1 대상 | EVID-00 | §3 tier | I33-p·I34-b | — |
| S-08 BURNED | EVID-00 규칙, D-35 | — | I21-a 시드 표 | — |
| S-09·S-10 기준선·D-36 | EVID-00 :810, D-36 | §0·§7 | I20·I36 | — |
| S-11 kill | RISK-06 의미 | §2·§4·§6 | C10-14·C60-07·C90-10 | AGENTS §1(P7 제안) |
| S-12 mark | OBS-07·EXEC-01·MGMT-05 | §3 R3/R6 | C80-03·C80-10 | — |
| S-13 증거금 | RISK-05·§12·§21-3 | §2 InstrumentSpec | I29 | — |
| S-14~S-17 | §6·§12·§14·§20·§23 | — | C60-02·C90-03 | — |
| S-18 조기 경제성 | EVID-00 계속 조건 | — | C50-14 | — |
| S-19 수신·기록 | — | §1 행 2·7·8 | — | 데이터 §4 소유 열 |

---

## 3. 생성기 앵커 계약 (반영 중 반드시 유지)

현재 개수는 실측입니다. 반영 뒤에도 같은 수여야 합니다.

| 앵커(정규식 또는 이름) | 파일 | 현재 개수 | 소비 |
|---|---|---|---|
| `^### §0-1\. ` · `§0-2` · `§0-3` · `^### 새 큰 그림` · `^##### 7영역 ↔ 현행 코드 10단` · `^### 용어를 고정한다` · `^## §3\. 시장관측·구조의 목표 상태` · `^## §4\. 시장상태·국면·경쟁 가설` · `^## §8\. 포트폴리오·리스크·사이징` · `^## §9\. 집행·보호·회계·복구` · `^### TEST-01 · ` · `^#### TEST-02 · ` · `^#### 계약 실재 확인` · `^#### 설계·구현·경제성 완료는 분리한다` · `^### COVER-01 · ` · `^## §1[4-7]\. ` · `^#### 주력 범위` | STRATEGY | 20 | 절 2·3·4·6·7·9 |
| 헤딩 접두 `OBS-01~07 · STATE-03·04 · PB-CORE · 공통 트리거 문법 · RISK-01~06 · EXEC-01~05 · ACCOUNT-01 · MGMT-01~06 · EVID-01~06 · LAB-R00·01 · 반드시 비교할 기준선 · OPS-01~04 · 부분 관측·재계획 · PARAM-01` | STRATEGY | 44 | 노드 패널(STAGE_PANEL_SPEC) |
| `^### PB0[1-5] · ` + `**가설:**` 줄 | STRATEGY | 5 / 6 | 절 4 |
| `^### §14-N\.` / `^### §16-N\.` 첫 표 | STRATEGY | 8 / 15 | 절 3·4·7 |
| `**완료 시험:**` 줄(§3·§4·§8·§9 안) | STRATEGY | 4(+§6 1) | 패널 |
| §15 표 9열 위치, TEST-01 열 0~2, TEST-02 열 0~4 + 헤더 "구현", 요약 줄 `**COVERED` | STRATEGY | — | 절 4·6 |
| `^## [0-4]\. ` + 각 절 첫 표(§1 '상태', §2 'ID'·'상태'·'선행'·'수용…', 줄 '작업 순서') | PLAN | 5 | 절 1·2·5 |
| `- ` 불릿 | STATUS | 4 | 절 1 |

---

## 4. 반영 순서

| 단계 | 내용 | 선행 | 비고 |
|---|---|---|---|
| 0 | 대표님 결정 묶음 A/B/C 회신 + 반영 범위 승인. 다른 세션 파일 해시 기록: `git hash-object 00_auto_trade/src/auto_trade/storage/scenario_store.py research/lab/backtest/target_playbooks_v1/integration/timeframes.py` | — | 승인 전에는 읽기 전용 |
| 1 | 원문 보존(docs/research 06~11 + README 2곳) | 0 | 정본이 인용할 대상을 먼저 고정 |
| 2 | STRATEGY: §0-2 → §3 → §4 → §5 → §6 → §8 → §9 → §10 → §12 → §13(T·FX 요약, K-6 손익 재계산 포함) → §14·§15·§18~§23 셀 → §20 stub → §0-3·§0-4·§17 | 1 | 절마다 편집한 뒤 §5-1 dry-run 1회로 파싱 실패 0 확인(테스트 아님, 쓰기 0) |
| 3 | ARCHITECTURE §0~§7·§9·§10 | 2 | STRATEGY 절 번호를 참조하므로 뒤에 |
| 4 | PLAN(§0~§4) → plan(§0~§5) | 2·3 | K-1·K-2 해소 |
| 5 | STATUS·PHASE | 4 | — |
| 6 | 검증(§5 표) → 세션 결과 → 커밋 1회(명시 `git add`: STRATEGY.md ARCHITECTURE.md PLAN.md plan/scenario_first_v3.md PHASE.md aibrain/state/STATUS.md docs/research/2026-09-23-scenario-first-v3/ docs/research/README.md docs/cryptoplan*.html pipeline/results/session_20260923_v3_design_completion.md) | 5 | 문서 반영만이라 PRINCIPLES §2⑤ 테스트 없음. rust/·.gitignore·AGENTS·생성기 작업트리분의 포함 여부는 C00-10 결정에 따름 |
| 7 | D08-b 생성기(별도 승인, 코드): `\bT(\d{2,3})\b` / `(?:-[a-z])?` / 반례 수 동적 / TEST-02 결측 = MISSING / 진행률 g/n·3배지 / `--check` exit≠0(현재 :2223 무조건 `return 0`) → ⑤ 해당 테스트 1회 | 6 | 인프라 영역이라 검수는 opus code-reviewer(AGENTS §11) |
| 8 | AGENTS | 대표님 지시 | §6 C5 |

---

## 5. 반영 후 검증

| # | 검증 | 명령 | 통과 기준 |
|---|---|---|---|
| 5-1 | 생성기 dry-run(쓰기 0) | `PYTHONDONTWRITEBYTECODE=1 .venv-win/Scripts/python.exe -B - <<'EOF'`<br>`import runpy,re; g=runpy.run_path("scripts/viz/build_cryptoplan.py",run_name="dry"); d,b,_=g["build"]()`<br>`print({n:len(re.findall(r'<div class="empty">',h)) for n,h in d.items()}); print([x for x in g["PANEL_REPORT"] if x[2]]); print(len(g["verdict_map"]()), len(g["PLAN_OPEN_IDS"]))`<br>`EOF` | 5장 모두 0 · 패널 미싱 `[]` · 판정 137 · ID 수 = 25 + 11 − 분할된 I34(표 설계에 따름) |
| 5-2 | 실제 재생성 | `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py` | "노드 12개 · '없음' 처리 0건". 표지 진행률 0%(K-1 해소). 장별 120,000자 초과 여부 기록(전략 장 74.7K + T 95행 → 상한 근접 예상) |
| 5-3 | 앵커 수 | §3 표의 grep 3종(`grep -cE …`) | 20 / 44 / 5 그대로 |
| 5-4 | 폐기어 잔존 | `grep -n` 대상: "9 전이"(현재 PLAN:57, plan:10·49) · "proof_r"(STRATEGY:1128·1769·1794·1795) · "liq_distance_k"(:913) · "k=3"(STRATEGY:1115, PLAN:62, plan:72) · "컴파일 타임"(ARCH:5, PLAN:90) · "반례 28"(:979·:1025) · "P0=0/P1=0"(PLAN:52, PHASE:21) · "실행 모델 seed"(ARCH:99) · "폐구간"(STRATEGY:203, ARCH:83) · "CONVICTION 미승격"(:257·:1023) · "동일 기간"(PLAN:70) · "같은 기간"(STRATEGY:810, ARCH:120, plan:112) · "1R 미만 BE"(:1113·:1944) | 전부 0. 단 기각 문맥으로 명시 인용한 곳은 예외로 목록화 |
| 5-5 | 번호 일관성 | Python 읽기 전용 1회: TEST-01 T01~T137 연속·중복 0 / PLAN·plan에 나온 모든 `T\d+`가 TEST-01에 존재 / PLAN §2 ID마다 plan에 `### <ID> · ` 존재 / D-1~D-38(D-11 결번은 명시) / C 번호 중복 0 | 불일치 0 |
| 5-6 | 링크 | 변경한 md 안의 `](상대경로)`가 존재하는지 확인 · STRATEGY `§20-[0-4]` 참조 0(현재 16곳 → 다시 가리킴) · `MGMT-0[0-7]` 헤딩 8개 존재 | 깨진 링크·참조 0 |
| 5-7 | 크기 | `wc -c` 5파일. AGENTS를 바꿨다면 ≤ 16,384 + `python3 scripts/diagnostics/prompt_drift_audit.py` | 반영표 추정 ±30% 안(벗어나면 사유 기록) |
| 5-8 | 범위 | `git status --porcelain` · 0단계 해시와 두 파일의 `git hash-object` 대조 | 다른 세션 파일 불변, 의도 밖 변경 0 |

---

## 6. 대표님 결정 항목 (선택지와 권장안 1개)

### 묶음 A: 진입·관리 (STRATEGY)

| # | 항목 | 선택지 | 권장 | 이유 |
|---|---|---|---|---|
| A1 | D-23~D-32 | v3.1 결론 5 표 권장값 일괄 / 개별 수정 | **일괄 채택** | 대안은 전부 절제 arm(⑦~⑯)에 등록되어 있어 사후 비교 가능 |
| A2 | D-37 PB04 | 주 카드 유지 / 부 카드 한정 | **주 카드 유지**(:1910 → 가설, 절제 ⑱) | 부 카드면 SCOUT 0·×0.7이라 이미 0건인 밀도가 더 떨어짐(v3.1 §I-1a) |
| A3 | D-38 R7 상위 TF 반대 구조 | EXIT / 강등(HOLD·러너 0·증가 0) | **강등** | 구역이 유지되는데 청산하면 '조기 손절' 고통을 재현. 손실은 E로 1R 안에 묶임 |
| A4 | BNB MMR | 0.010 / 다른 값 | **0.010**(provenance C) | Arm A 보수 폴백 `_CONSERVATIVE_FALLBACK_MMR = 0.01`(venue_bracket.py:82). leverageBracket은 SIGNED(:3)라 실측 불가 |
| A5 | T22 헤지 | v3 유지 / R08 이관 | **R08 이관** | D-27(심볼당 one-way) |

### 묶음 B: 검증·데이터 (STRATEGY EVID·ARCH §3·PLAN)

| # | 항목 | 선택지 | 권장 | 이유 |
|---|---|---|---|---|
| B1 | D-33 P6 진입 | M1 PASS / M0 PASS ∧ M1 ≠ FAIL | **M0 PASS ∧ M1 ≠ FAIL** | forward 창이 수백 일(진행률 §8 가정)이라 PASS를 요구하면 순환(VER-02) |
| B2 | D-34 2025-04-01~09-30 | LAB Phase-2 / v3 | **LAB 소비, v3는 BURNED(B08)** | phase2_prereg_v1.md:25-26에 이미 등록 |
| B3 | D-35 historical FINAL | (a) Kraken 2018~2019 + 미노출 perp 셀 / (b) 미노출 perp만 / (c) forward만 | **(a)** | (c)는 M1이 390~870일 뒤(가정). 조건: LAB prereg v2로 ERA-A 축소(N-3) |
| B4 | D-36 Arm A | (a) 라이브 영구 정지·I36은 봉인 원장 비교 / (b) 유지 + 보존 핫픽스 | **(a)** | prune 호출자 0·retention 0인 저장소가 dual-run 기간에 다시 커짐(데이터 §1-2) |
| B5 | holdout 원장 위치 | config/v3 JSONL / data/research_v3 SQLite / tests/v3 | **`config/v3/holdout_ledger.jsonl`(git, prev_sha256) + `crypto-runtime holdout` 단일 writer** | git 이력이 곧 append-only 증거(부록 S-04 d) |
| B6 | 레이크 writer | crypto-store 단독 / Python native 파티션 허용 | **crypto-store 단독, Python은 staging까지만** | StorageBudget preflight를 거치지 않는 쓰기 경로 제거(S-04 f) |
| B7 | COLD 매체(OWN-G) | 외장·NAS / G: | **외장 또는 NAS 1개 지정** | 12:08에 C:와 G:가 동시에 77M/73M까지 찼음(데이터 §0). 같은 기기의 G:는 같은 소비원 영향권 |

### 묶음 C: 문서·도구

| # | 항목 | 선택지 | 권장 | 이유 |
|---|---|---|---|---|
| C1 | 진행률 표 위치 | (A) PLAN §1을 10눈금 표로 교체 / (B) §0 신설 + D08-b 필수 | **(A)** | 생성기를 고치지 않아도 곧바로 k×10%를 표시하고 36% 오표시(K-1)가 사라짐. g/n 세부는 D08-b에서 |
| C2 | §20 | 전부 삭제(S-15 원안) / stub + §20-5 보존 | **stub + §20-5 보존** | 대표님 원칙 원문 → 행 대조를 잃지 않음. 헤딩 번호 유지로 참조 16곳을 쉽게 다시 가리킴 |
| C3 | v3.1 §I 작동 예시 | STRATEGY 전문 / docs 원문 + §13 요약 벡터 | **docs 원문 + 요약 벡터** | STRATEGY +14~16KB 절감, T101 벡터는 20%에서 재동결 |
| C4 | D08-b 생성기 수정 | 승인 / 보류 | **승인** | 0% 통과 조건(C00-09). T100+ 링크·`-x` 접미·`--check` 없이는 화면 parity 불가 |
| C5 | AGENTS 개정 | 지금 / 20%(C10-12) / 안 함 | **지금**. §10 cargo 3줄, §11 rust 구역 추가(+약 500B). 같은 양 이상을 삭제: :54 의존 방향 중복 365B(위 :40-47 코드 블록과 같음), :48 D-22 중복 150B, :10-11 부재 게이트를 PRINCIPLES §1-5 참조로 압축(약 250B 절감) → 목표 ≤ 16,000B. 작업트리의 기존 변경분(+1,640B)도 대표님 지시로 기록(C00-11) | 이미 상한 초과(K-3). S0 구역이 rust/ 경로로 넓어지지 않으면 v3 S0 코드의 검수 채널이 정해지지 않음(SAF-18) |
| C6 | 설계 원문 저장 | docs/research 06~11 / 저장 안 함 | **06~11 저장** | D-6 원본 보존 규칙. 새 backlog가 아님 |
| C7 | 설치·의존 변경(OWN-F) | 지금 / 10%(C10-07·08) | **10% 시점** | 문서 반영에는 불필요 |

## 7. 미확인

- 반영 뒤 파일 크기(모든 증감은 추정입니다)
- 전략 장이 120K자 상한을 넘는지
- CHANGELOG에 V1·S01–S09·U0–U15·W1이 한 줄씩 있는지(09-13·09-14 세대 줄은 확인했고 나머지는 확인하지 않았습니다)
- b70d00fa 수정의 효과(24h start 마커 0으로 판정)
- C: 여유 감소의 원인(14:04 170G → 15:27 158G)
- 비평 입력에 원문이 없는 CON 번호의 내용

## 관련 파일

- C:/Users/ddolm/orca/crypto/STRATEGY.md (16-41, 165, 176, 203, 257, 297, 810, 899-925, 979-1072, 1113, 1115, 1128, 1150, 1207, 1764-1835, 1905-1948)
- C:/Users/ddolm/orca/crypto/ARCHITECTURE.md (3, 5, 12, 28-38, 65, 67-83, 99, 120, 165-168)
- C:/Users/ddolm/orca/crypto/PLAN.md (52-74, 90)
- C:/Users/ddolm/orca/crypto/plan/scenario_first_v3.md (10-16, 25-28, 49, 72, 100, 112, 120)
- C:/Users/ddolm/orca/crypto/scripts/viz/build_cryptoplan.py (6, 36, 321-760, 1428-1520, 1523-1600, 1809-1830, 2081, 2174-2223)
- C:/Users/ddolm/orca/crypto/AGENTS.md (10-11, 40-58, 111-135)
- C:/Users/ddolm/orca/crypto/aibrain/state/STATUS.md, C:/Users/ddolm/orca/crypto/PHASE.md (19, 21)
- C:/Users/ddolm/orca/crypto/00_auto_trade/src/auto_trade/app/venue_bracket.py (3, 73-82), risk/liquidation.py (28-29, 67), storage/kill.py (148, 1497, 1554)
- C:/Users/ddolm/orca/crypto/logs/v3_runtime.log (2709606, 2710638, 2712425-2712426)