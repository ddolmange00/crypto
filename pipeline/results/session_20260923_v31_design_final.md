---
type: result
status: awaiting-owner-ok
updated: 2026-09-23
tags: [crypto, v3.1, design-freeze, data-retention, desk-ui]
---

# session_20260923 · v3.1 설계 확정안 — 검수·86GB 근본 원인·UI 기능명세서·정본 반영

## 목표 (대표님 원문)
- "너랑 지피티가 합의한 최종설계문서 한번 더 검토해보자 흠없이 가야해 … 0,10,…,100 진행률 표시할 수 있게 설계 세부 자세하게 … 러스트환경 및 파이썬 환경 각각의 장점으로 빌드하고 덕디비나 아파치 … 데이터베이스가 너무 무한대 커지는거 방지 및 시나리오 아이디어 재설계로 진짜 완벽한 진입과 포지션관리 로직 … 설계완성시켜놔줘"
- "무한대로 디스크공간을 차지해버리잖아 크립토가 이걸 설계에서 막아야해 … 크게 잘못된거같아 명심해놔줘" · "86기가 있는 것도 너무 과하다 … 일정기간 지난 것들은 자동 압축해서 보관되도록 설계에 넣어야 해" · "86기가까지 비대해진 근본 원인을 찾아서 해결하는 설계방향으로"
- "결과 나오면 그거 토대로 새 설계 확정안으로 문서들 전부 업데이트하고 UI 화면구성 기능명세서까지 만들어서 최종 보고해" · UI: "러스트만으로는 모션 이쁘게 안 나온다 … 스톡봇 대시보드 구현 참고 … rewampui(글자 모션·로딩창·앱 실행창·위젯 박스·팝업) 참고"

## 한 일
| 단계 | 내용 | 산출·근거 |
|---|---|---|
| 검수 | 7렌즈(정합·진입·관리·Rust/Python·데이터·안전/PIT·진행률) 적대 검수 → finding마다 문서 반증 + 실효성 반증 | finding 147건: accepted 146 · disputed 1 · rejected 0 / S0 0 · S1 34 · S2 91 · S3 22 → `docs/research/2026-09-23-scenario-first-v3/11_review_findings.md` |
| 시나리오 재설계 | 3안(trader 44 · contract 50 · edge 45) 심사 → contract 뼈대 통합 v3.1 | `06_scenario_engine_v3_1.md` |
| 환경·데이터·진행률 | Rust/Python 분담, 데이터 수명주기, 진행률 0~100 사다리 | `07`·`08`·`09` |
| 완결성 비평 | gap 21(S1 4·S2 15·S3 2) → 부록 S-01~S-19로 해소 | `10_appendix_S_gap19.md` |
| 86GB 근본 원인 | 저장소 그룹별 실측·반증(6그룹; runtime 단독 그룹은 대표님 '간단하게' 지시로 중단, 원인은 timeline 그룹이 확인) | `12_data_bloat_rootcause.md` |
| 정본 반영 | 결정 시트(patch_plan §6 권장안 일괄 채택) → 작성자 7명 병렬 → lead 교차 확인·수치 정합(예산 76.5GB·failure matrix 26/26·cargo default-members) → 반영 | 아래 변경 파일 |
| 봇 재가동 결함 | 데스크 자동기동이 kill 래치를 이유로 `ctl bot start`를 불러 자동매매 토글을 ON으로 덮어씀 → 자동기동은 토글 ON일 때 `ctl bot keepalive`만 | 커밋 `b70d00fa` |

## 채택 결정 (대표님 "새 설계 확정안으로")
D-23~D-32 v3.1 권장값 일괄 · D-33 P6 진입 = M0 PASS ∧ M1 ≠ FAIL · D-34 2025-04~09 = LAB 소비/v3 BURNED · D-35 historical FINAL = Kraken 2018~2019 H1 + 미노출 perp · D-36 Arm A 라이브 영구 정지 · D-37 PB04 주 카드 유지(가설) · D-38 상위 TF 반대 구조 = THESIS_DEGRADE(EXIT 아님) · BNB MMR 0.010 · T22 → R08 · holdout = `config/v3/holdout_ledger.jsonl` · 레이크 writer = crypto-store 단독 · 진행률 = PLAN §1 10행 · §20 stub · UI = Rust crypto-surface + Svelte 5/Vite/TS. **대기**: COLD 보관 매체(OWN-G), 생성기 수정(OWN-H), 삭제·이동 단계별 승인(OWN-I·J) 외 PLAN §3.

## 변경 파일
| 파일 | 변경 |
|---|---|
| `STRATEGY.md` | 270,154B → 392,487B. §0(D-23~D-38·개정 이력) · §3·§4(지도·LSM 21행·추세·정렬) · §5(카드 4종·트리거·레시피·진입·u(P) 사이징) · §6(관리 R0~R19·반납 제어·kill 래치) · RISK-00·EXEC-00·EVID-00·PARAM-00 교체 · §13 TEST-03(T43~T137) · §14·§15·§22·§23 행 편집 · §20 stub(+§20-5 보존) |
| `ARCHITECTURE.md` | v3.1 전면 재작성(97,723B): crate 10·모듈 소유·금지 import · §3 저장 계약표 a~w·커널 입력 레지스트리·저장 금지 N1~N15·기간 경과 자동 압축 보관 7단계(`RetentionApplied`)·워터마크 W0~W5·예산 B_v3 76.5GB·착수 게이트 115GB·86GB 감축 LG1~LG7 · 결정론 · failure matrix 26행 · Rust/Python 분담·빌드 명령 |
| `PLAN.md` | 14,467B(≤16KB). §1 진행률 10행(10%~100%, 화면 % = 완료 행 ÷ 10, 0% = 설계 동결) · §2 ID 색인 · §3 결정 대기 |
| `plan/scenario_first_v3.md` | 109,284B. §0 산정 규칙 · §1 체크포인트 게이트 · §2 ID 상세(I20-b 저장 계약·I20-d 레거시 감축·I20-f 자동 압축 보관 포함) · **§6 UI 화면구성 기능명세서(SCR-01~12, 셸·Splash·모션·토큰·상태 6종)** · §7 경제성 트랙 |
| `AGENTS.md` | 16,379B(≤16KB). 저장 상한 규칙 1줄 · v3 Rust 검증 명령 · basetemp 고정 이름 재사용 · §11 v3 crate 구역 · 중복 축약 |
| `aibrain/state/STATUS.md` · `PHASE.md` | 커서 갱신 |
| `docs/research/2026-09-23-scenario-first-v3/06~13` · `README.md` | 설계 원문·검수 기록·근본 원인 보존 |
| `docs/cryptoplan*.html` | 재생성 |

## 실행한 검증
- `.venv-win/Scripts/python.exe scripts/viz/build_cryptoplan.py` → "노드 12개 · '없음' 처리 0건", `class="empty"` 5장 모두 0, 표지 "진행률 0%"(이전 36% 오표시 해소). "상한 초과 1장"(12만 자, 내용 유지).
- `scripts/diagnostics/prompt_drift_audit.py` → 1차 FAIL(`missing_absence_claim_gate` — AGENTS 축약 때 표식 삭제) → 표식 복원 뒤 **PASS**.
- `git diff --check` → 오류 0.
- STRATEGY 붙여넣기: EDIT 51건 원문 1회 일치 확인, §0~§23 헤딩 각 1개 확인(`scratchpad/wf2/splice.py`).
- 데스크 수정(`b70d00fa`): `tests/test_windows_desktop.py` 34 passed · 데스크 테스트 3파일 202 passed/1 failed → 실패 1건 일반 우선순위 단독 1 passed(저우선순위 타이밍 오탐).
- **안 한 것**: 외부 GPT(astra) 검수(D08 "대표님 지시 시") · 코드 테스트(문서 변경) · 데스크 테스트 11파일 중 7파일 완주(900초 제한으로 중단) · rewampui 원문(자바스크립트 앱이라 본문 판독 불가 — 스크램블 수치는 초기값).

## 남은 위험
1. 봇은 정지 상태이나 kill 래치 ON(epoch 103). 데스크가 다시 켜져도 토글 OFF면 자동기동 안 함(`b70d00fa`).
2. 디스크: 12:40 여유 160GB(다른 세션의 C:/pt 정리로 회복, 주체 미확인). 착수 게이트 115GB ∧ runway 30일은 아직 FAIL(실측 3회 필요).
3. 모든 v3.1 수치는 `# unverified initial`. 작성자 판단이 들어간 곳(OBS-07 OI 결손 행, R4 5분 EXIT, R7 캠페인 래치)은 20% 체크포인트 전 재확인.
4. 생성기가 T100 이상을 링크하지 못함(OWN-H 승인 필요).
