---
target: "CryptoTrader Desk 5페이지 (scripts/ops/desk/shell.html @ :9103) — U8 impeccable 패스 후"
total_score: 30
p0_count: 0
p1_count: 3
timestamp: 2026-09-13T09-04-08Z
slug: scripts-ops-desk-shell-html
---
Method: dual-agent (A: opus 설계 리뷰 `a34cc5b3e4d05e4fd` · B: opus 결정론 스캔 `a165a1e93c4f40475`) — 2026-09-13, target `scripts/ops/desk/shell.html` (U8 리팩터 직후, base `0bea3831`).
⚠️ 부분 degrade: **브라우저 미가동**(이 워크트리에는 데스크 서버를 띄우지 않았다 — :9103 은 메인 트리의 라이브 프로세스라 건드리지 않는다). 따라서 렌더 픽셀·대비비·라벨 겹침은 **미측정**이고, 아래 캐스케이드 판정은 선택자·특이도·순서 대조에 근거한 **정적 추론**이다. 또 detector 출력이 크리틱 이전 polish 단계에서 이미 부모 문맥에 들어와 있었다(A 는 격리돼 영향 없음, 부모 합성은 blind 아님).

## Design Health Score

| # | Heuristic | 점수 | 직전 | 핵심 이슈 |
|---|-----------|------|------|-----------|
| 1 | Visibility of System Status | 4 | 3 ▲ | `aria-live` 0→13 · `desk-announcer` 가 KILL·봇·포지션 **전이만** 읽음 · 스켈레톤 7면. 잔여 = 갱신 표시가 `flashSet` 2곳 vs 무음 `setIfChanged` 55곳 |
| 2 | Match System / Real World | 3 | 2 ▲ | `FAIL_SENTENCES` 9종 + `failBlock` 로 파이썬 예외 원문을 접힌 `<details>` 로 강등. 잔여 = `WEAPON_FORMAT §4`·`data/replay/bundles/*.json` 2곳, R·MFE·OBI·VPVR 용어 정의 0 |
| 3 | User Control and Freedom | 3 | 2 ▲ | TV 가로채기 원천 차단(`pointer-events:none` + `tabIndex -1` + Esc 반납). 잔여 = KILL 사유가 네이티브 `prompt()`, 같은 심볼 차트 2벌 기본 펼침 |
| 4 | Consistency and Standards | 2 | 2 ═ | 크리틱 시점: `:root` 5벌 · font-size 47종 · radius 16종 — 새 층이 옛 층을 **덮지 않고 얹혔다**. (→ 크리틱 후 수정, 아래 §후속) |
| 5 | Error Prevention | 3 | 1 ▲▲ | `armKill` 2단 무장 + 6초 자동해제 + 페이지 이탈 시 해제, `자동매매 ON ▸ 끄기` 상태/동작 분리. 잔여 = 2단계가 OS `confirm()` |
| 6 | Recognition Rather Than Recall | 3 | 2 ▲ | 범례 13글리프 → 항목 격자 · `aria-current="page"` · `<details>` 53→37. 잔여 = `title=` 20개 hover 전용 |
| 7 | Flexibility and Efficiency | 4 | 3 ▲ | 1–5 단축키가 차트 위에서도 산다(TV 기본 비무장) · Esc 3단 계층 · fold·사이드바 영속. 잔여 = 심볼 전환 단축키 없음 |
| 8 | Aesthetic and Minimalist Design | 2 | 2 ═ | 자동매매 첫 화면이 동일한 `미보유` 카드 6장 ≈ 564px(base 부터 존재) · `surface-flow` 5벌이 `display:none` 인 채 마크업 잔존 |
| 9 | Error Recovery | 3 | 1 ▲▲ | `dataFail` 이 사람 문장 + `다시 시도` · `setWatchStale` 가 마지막 정상 자료 유지 + 경과분. 잔여 = `alert('승인 요청 실패: ' + e)` 1곳 |
| 10 | Help and Documentation | 3 | 2 ▲ | 화면별 lede + 계약 문장 + `.fnote` 산식. 잔여 = 용어집 없음 |
| **Total** | | **30/40** | **20/40** | **+10 — Good 하한. 4·8 이 남은 병** |

## Anti-Patterns Verdict
**AI slop 아님(통과).** 지배적 실패는 slop 이 아니라 **선언과 구현의 불일치**였다.

| 절대금지 | 결과 |
|---|---|
| side-stripe border(>1px 컬러) | **0** (직전 1건 `.dx-counter{border-left:2px solid var(--warn)}` → 면 틴트로 교체) |
| gradient text | **0** |
| 장식 glassmorphism | 선언 3 · 렌더 **0**(`backdrop-filter:none` 2곳이 덮음 — 죽은 CSS) |
| hero-metric 템플릿 | 구조적 사망(`.v.hero` 와 `.strip .v` 가 같은 `--t-lg`). `cell(k,v,true)` 플래그는 효과 0 인 채 데이터층에 잔존(S2) |
| 동일 카드 그리드 | **6장 적중** — 포지션 0건 시 `.position-slot.vacant` × 6 |
| eyebrow / numbered-section | authored 5벌 · 렌더 0(`display:none`) + 허브 01–05(단축키 숫자 = 정보) |
| 텍스트 오버플로 | `.kv .why` 24ch 말줄임이 파일 자신의 "사유는 1급 표시 요소" 계약을 무효화 |

**Deterministic scan (B):** `detect.mjs` **5 → 1**(warning 4 → 0). 사라진 4건은 감지기 통과가 아니라 grep 으로 소스에서 실제 소멸을 확인 — `transition: width` 3(→ `transform: scaleX`·전환 제거), `dark-glow` 1(`.axis .dot` box-shadow 삭제). 남은 1건 `numbered-section-markers`(advisory)는 **오탐 아님**(허브 01–05 + `surface-flow` 5벌이 실제 매치). 하니스 `61/61` · `4/4` PASS.

## Priority Issues (크리틱 시점)
- **[P1] 페이지 제목이 카드 제목과 같은 15px 로 렌더** — `.workspace .card h3, .workspace .page-heading h1 { --t-lg }` 가 `.toolbar h1 { --t-xl }` 를 특이도로 이겨, "페이지 제목"으로 선언한 22px 이 제목에 한 번도 걸리지 않았다. 관찰 화면 위계가 평탄화(H1 15px = 카드 h3 15px > 판단 3패널 h3 13px).
- **[P1] 타입 하한·모서리가 컨트롤 바에서 즉시 깨짐** — `.btn.mini` 10.56px 가 자기 수식어(11px)보다 작고, 한 행의 버튼 4개가 모서리 0/2/3/4px 를 섞어 썼다.
- **[P1] 선언한 스케일이 allowlist 열거식이라 목록에 빠진 선택자는 조용히 구값 유지** — sub-11px 7 선택자 · off-scale radius 7 생존(정적 판정).
- **[P2] 같은 심볼·TF 차트가 기본 펼침으로 두 번** — 가로채기는 완전 해소됐으나 중복은 그대로(≈840px).
- **[P2] 라벨 수용량 예약분의 단위 불일치** — `- 6` 이 LWC 에선 6줄, 캔버스에선 12줄을 예약해 과병합. `capacity` NaN 방어 없음.
- **[P2] `dataFail` 호출 9건 중 7건이 손에 쥔 `reason`/`e` 를 버려** `failBlock` 이 "사유가 기록되지 않았습니다"만 냈다.

## Persona Red Flags
**Alex(파워 유저)** 자동매매 첫 564px 가 빈 카드 6장 · 종일 보는 컨트롤 라벨이 화면 최소 크기 · 관찰 첫 두 화면이 같은 차트 · 12초 폴링에서 어느 숫자가 변했는지 표시 없음(`flashSet` 2 : `setIfChanged` 55) · KILL 사유를 `prompt()` 로 입력.
**Sam(접근성)** `<main>` 1 · `sr-only <h2>` 5 · `aria-live` 13 · `aria-current` 적용으로 직전 최중 결함 해소. 잔여 = `title=` 20개 hover 전용 · 시각적 H2 0 · `.glance-axis .rd` 가 1152px 이하에서 `display:none`(200% 확대 시 판독문 소거).
**Dana(첫 사용자)** 유일한 조작 안내(`1–5 바로가기 · ESC`)가 화면에서 가장 작은 글자 · `PAPER-SHADOW`·`STALE`·`MODELED` 영문 토큰에 한국어 설명 없음 · 용어 정의 0.

## Minor Observations
미선언 CSS 변수 3개(`--bad`·`--line-strong`·`--warn-bg`, 전부 fallback 있음) · `.empty .hint` 가 U8 xs·sm 목록에 동시 등재(자기모순) · `.axgroup` CSS 5줄은 생산 마크업 0 · JS 인라인 font-size 110건은 전부 스케일 안이나 **토큰이 아닌 하드코딩 px** · `@keyframes` 4개 전부 참조됨(죽은 애니메이션 0) · `|| 0` / `|| '—'` 형태의 침묵 폴백 0건.

## Questions to Consider
1. `--t-xl` 이 페이지 제목에 한 번도 안 걸린 것을 왜 못 봤나 — 토큰을 **추가**해 통일한 것이 원인이다. 다음엔 옛 선언을 **삭제**해야 한다.
2. 재갈(`armTv`)이 필요한 위젯을 기본 펼침으로 두는 것은 두 결정의 충돌 아닌가.
3. `confirm`/`prompt`/`alert` 8건을 `armKill` 이 이미 만든 인라인 2단 패턴으로 끌어올 때 아닌가.

## 후속 — 같은 세션에서 닫은 항목 (실측 인용)
크리틱 직후 P1 3건 + P2 2건 + B 의 코드 결함 7건을 수정하고 재측정했다.
- H1: `.workspace .page-heading h1, .toolbar h1 { --t-xl }` 를 카드 제목 규칙 **뒤**로 옮겨 22px 회복 · `.dx-decision-grid h3` 를 카드 제목과 한 단으로 편입.
- 스케일: U8 allowlist 확장 후 **allowlist 밖 11px 미만 생존 선언 21 → 0 · 스케일(0/2/3px) 밖 radius 생존 22 → 0**(base 대비, `u8_measure.mjs` 정적 판정).
- 라벨 수용량: 예약분을 호출부가 선언(`LWC 6 · 캔버스 3`) + `plotPx/labelPx` 비수치 시 수용량 강제를 **끄지 않고** 전 묶음 유지로 떨어뜨림.
- `dataFail` 7 호출부가 `reason`/`e.message` 를 전달 · 백테스트 예외가 미이스케이프로 `innerHTML` 에 닿던 유일 경로를 `failBlock` 으로 교체 · 브리핑 렌더 예외 시 뼈대가 영구 표시되던 경로에 `paintBrief` try/catch.
- `armTv` 가 iframe 없이 "켜짐"을 단언하던 경로 → `차트 미장착 — 조작할 대상 없음` · `armKill` 이 확인 창 **전에** 무장을 풀던 순서 → `killOp().finally(disarmKill)` + `aria-pressed`.
- kinetics 의 사유 없는 빈칸 1개 → `이 블록에 horizon_seconds 가 실리지 않았습니다`.
- 히트맵 축 시각 UTC → KST(설명줄과 같은 시계) · 칸 값에 단위 병기.
- 포지션 0건 → 동일 카드 6장 대신 단일 빈 상태 + 게이트 판정 딥링크(동일 카드 격자 금지 해소).

**미해결로 남긴 것(사유 포함)**
- TV 중복 차트: `#tv-card` 의 `open` 제거가 `tests/desk_briefing_harness.cjs:182` 의 `open===true` 계약과 충돌 — 제품 결정이라 lead 판단으로 올린다.
- `surface-flow` 죽은 마크업 5벌 · `title=` 20개 · 용어집 · `confirm/prompt/alert` 8건 · `.kv .why` 24ch 말줄임 · `flashSet` 커버리지 2/57 — 이번 슬라이스 범위 밖(별도 `clarify`/`distill` 패스).
- 렌더 픽셀 실측은 브라우저 없이 **미확인** — 1440/375 스크린샷은 lead 소관.
