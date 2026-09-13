---
target: "CryptoTrader Desk 5페이지 (scripts/ops/desk/shell.html @ :9103)"
total_score: 20
p0_count: 2
p1_count: 2
timestamp: 2026-09-13T00-15-38Z
slug: scripts-ops-desk-shell-html
---
Method: dual-agent (A: opus design review · B: sonnet detector+browser) — 2026-09-13 10:0x KST, target `scripts/ops/desk/shell.html` (live http://127.0.0.1:9103)

## Design Health Score

| # | Heuristic | Score | Key Issue |
|---|-----------|-------|-----------|
| 1 | Visibility of System Status | 3 | KST 초침·fresh/stale/dead·BOT/KILL/POS 칩 우수. `aria-live` 0, 로딩은 스켈레톤 아닌 "불러오는 중…" |
| 2 | Match System / Real World | 2 | 판단 바로 밑 `ValueError — desk brief rejected 3 times…` 원문, `WEAPON_FORMAT §4`·경로·`/ctl bot restart` 유출 |
| 3 | User Control and Freedom | 2 | TradingView iframe 이 휠(줌)·키 `3` 가로챔, Tab 포커스 트랩, ESC 가 허브까지 튕김(fold·스크롤 상실) |
| 4 | Consistency and Standards | 2 | `:root` 토큰 2벌(hex/OKLCH) 공존·관찰 한 면 font-size 24종·radius 6종·집 차트(빨강=상승) vs TV(초록=상승) 색 의미 역전·모바일 내비 2벌 |
| 5 | Error Prevention | 1 | `자동매매 ON·재시작·KILL·매매 ON` 4버튼 동일 ghost 아웃라인, KILL 확인 단계 없음, 상태/동작 라벨 미분리 |
| 6 | Recognition Rather Than Recall | 2 | 범례 글리프 13종 한 문단, `<details>` 53개 중 2개만 열림, `aria-current` 0, 2,500px 아래에서 현재 심볼 표지 없음 |
| 7 | Flexibility and Efficiency | 3 | 1~5 단축키·ESC·해시 라우트·fold 보존은 진짜 가속기. 차트 안에서 전부 죽음, 심볼 전환 단축키 없음 |
| 8 | Aesthetic and Minimalist Design | 2 | 관찰 3,348px·H3 22·카드 17·표 15·본문 6,307자, 부정 단서 ×10; 자가발전은 `_README` 원문 blob 렌더 |
| 9 | Error Recovery | 1 | 유일한 실오류가 파이썬 예외명 그대로, 복구·재시도 버튼 없음 |
| 10 | Help and Documentation | 2 | lede 1줄 + `title` 37개(터치·키보드 불가시), R·MFE·OBI·VPVR·bp 용어 정의 없음 |
| **Total** | | **20/40** | **Acceptable 하한 — 출하 전 실질 개선 필요** |

## Anti-Patterns Verdict
**AI slop 아님(통과).** 카테고리 반사 1차(다크+네온+글로우)·2차(terminal-native 다크) 모두 회피 — Atlas 레이어(평면·hairline·radius 0·서술 없는 표)가 사내 관제 터미널로 읽힘. 절대금지 실측: side-stripe border **1건**(`.dx-scoreboard .dx-counter{border-left:2px solid var(--warn)}` shell.html:1209), gradient text 0, 글래스는 :137 선언 후 :603 `none` 덮임(죽은 CSS), hero-metric 없음, 동일 카드 그리드는 자동매매 `미보유` 4슬롯(첫 화면 40%), eyebrow 2곳(브랜드층 voice), 허브 01~05 는 키보드 단축키 숫자(정보 있음), 가로 오버플로 0.
**Deterministic scan(B):** `detect.mjs` 정적 5건 — layout-transition 3(shell.html:74,248,5489 `transition:width`), dark-glow 1(:432 rgb(255,84,73) glow), numbered-section-markers 1(허브 01~05 — 오탐, 단축키). 라이브 주입(5개 탭 동시 마운트라 뷰포트 필터 적용): 브리핑 29~49 · 관찰 29 · 자가발전 23 가시 findings. **B 의 low-contrast 는 흰 배경(#ffffff) 가정 오탐** — A 실측 대비 7.79~17.59:1 전량 PASS. 일치 항목: tiny-text(관찰 가시 51개 <12px, 9px 요소 26개), skipped-heading(H1→H3, H2 0 — 문서 1건), layout-transition. 시각 오버레이는 B 탭에서만 실행 후 종료(사용자 탭 없음).

## Overall Impression
뼈대는 옳다(평면 hairline 그룹핑·근거 정직성 문법·tabular-nums·국장 색 관례 토큰 커밋). 병은 **미설계 밀도**: 판단→근거→원천 동선이 (관찰) 라벨 14개가 차트를 덮고, (관찰) TV iframe 이 스크롤·키를 삼키며, (브리핑) 판단 바로 아래 파이썬 예외 원문이 뜨는 세 지점에서 끊긴다. 가장 큰 기회 = 관찰 한 면을 "판단 1화면 + 근거 서랍"으로 접고 차트를 하나로 합치는 것.

## What's Working
1. **대비·숫자 조판** — muted 7.79~8.1:1, `tabular-nums` 전역, 빨강=상승 토큰 명시, 다크 선택의 물리 근거 주석.
2. **규칙 기반 그룹핑(Atlas)** — 카드 배경·radius·그림자 제거, 1px 선 + 그리드 갭. 카드 수프 회피.
3. **근거 정직성 문법** — `.why`(값 없으면 `*_reason`), `.time-audit`, 원천 표, `공개 GET · 0초 전` 출처 스탬프.

## Priority Issues
- **[P0] 관찰 차트가 자기 데이터를 덮는다** — price-line 라벨 14개(저항/지지/추세선/빗각)가 불투명 pill 로 플롯 우측 60% 점유(1440·375 동일). 고침: 라벨 우측 gutter 분리·y거리<라벨높이 클러스터 병합(`저항 3 · 77.4k~77.6k`)·채움 pill → 1px 선+여백 텍스트·전문은 hover/선택. 명령: `/impeccable layout 관찰 차트 라벨` (dataviz 렌즈).
- **[P0] TradingView iframe 이 스크롤·단축키를 가로챈다** — 휠=줌, 키 `3`=TV 3분봉, Tab 4회 후에도 iframe 내부. 집 차트와 TV 가 같은 15분 BTC 를 2번(≈900px 중복). 고침: 하나 제거(집 차트 유지 권장 — 마커·빗각·레벨이 거기 있음), TV 를 남기면 기본 접힘 `<details>` + 포인터 차단 오버레이. 명령: `/impeccable distill 관찰`.
- **[P1] KILL 이 일반 버튼과 같은 무게 · 토글 상태/동작 미분리** — 고침: KILL 행 분리(우측 끝+구분선)·채운 위험색·2단 확인; `자동매매 ON ▸ 끄기` 식 상태+동작 분리. 명령: `/impeccable harden 컨트롤 바`.
- **[P1] 내부 문자열이 가장 눈에 띄는 자리에** — `ValueError — desk brief rejected…`, `data/replay/bundles/*.json — WEAPON_FORMAT §4`, 자가발전 `_README` blob·`/ctl bot restart`·`risk.per_leg_margin_fraction`. 고침: 한국어 1문장+원인+`다시 생성`, 원문은 접기, 설정 blob 은 표. 명령: `/impeccable clarify`.
- **[P2] 타입·토큰 이원화** — 관찰 font-size 24종(9px 26요소·9.44·9.6·9.76·9.92(71)·10(84)…22), radius 6종, `:root` 2벌. 고침: 5단 고정(11/12/13/15/22)·9~10.9px 전량 11px 하한·radius 0/2/3·죽은 1차 토큰(:13~:45)·죽은 글로우 CSS 60줄 삭제. 명령: `/impeccable typeset` + `polish`.

## Persona Red Flags
**Alex(파워 유저)**: 1~5 단축키가 관찰 차트 클릭 뒤 죽음(`3`→TV 3분봉) · 휠로 관찰 하단 도달 불가 · 심볼 전환 단축키 없음 · ESC 가 허브까지 튕겨 fold 53개·스크롤 상실 · 백테스트 `성적표 비교 완료 10건` 인데 화면에 없음 · 자동매매 첫 화면 40% 가 `미보유` 빈 슬롯 4개.
**Sam(접근성)**: `aria-live` 0(KILL 트립·신규 포지션·STALE 전환 무고지 — 최중) · H1→H3(H2 0) · `<main>` 0 · `aria-current` 0(색 단독) · 9px 본문 26개(대비 아닌 크기 실패) · `title` 37개 숨은 설명 · TV iframe 포커스 트랩 · `:focus-visible` 3중 재정의.

## Minor Observations
`word-break:keep-all` 이 1곳(:962)뿐 → `:lang(ko){word-break:keep-all}` 전역 · 모바일 내비 2벌(CSS 레일은 375px 에서 0×0 = 죽은 코드) · `#boot/#hub .glow` 죽은 CSS 60줄 · 살아 있는 장식 그라디언트 2개(`.dx-verdict`:629, `.watch-zone-map`:641) · KPI 값 슬롯에 문장(`평가 범위 → 2/2건 확인 · …`) · 브리핑 시세 표 `호가 매수/매도`·`상태강도` 열 5행 전부 `계측 없음` → 열 삭제+헤더 사유 1회 · 뉴스 6건 전부 영문+`한국어 해석 대기` · 관찰 초기 3초 백지(스켈레톤 없음) · `STALE/OK/MODELED/CURRENT` 영문 대문자 토큰 혼용 · side-stripe 1건(:1209).

## Questions to Consider
1. 관찰 3,348px·H3 22·표 15 중 실제 진입 판단에 쓰는 것은 몇 개인가 — 나머지를 "원천" 서랍으로 밀면 한 화면에 들어오는가?
2. 집 차트 vs TradingView — 하나를 지운다면 어느 쪽이 덜 아픈가(= 이 데스크의 차트 전략).
3. `계측 없음·표본 없음·해석 대기`가 화면 지분의 상당 — 빈칸을 예쁘게가 아니라 **빈칸 수를 한 줄로 세어 보여주는 것**이 디자인의 일 아닌가.

## 실측 계산값
body Pretendard 13px/19.24px · 관찰 텍스트 요소 1,156(Pretendard 1,042/JetBrains Mono 114) · font-size 24종 · 텍스트 색 17종·배경 14종 · 스크롤 높이 브리핑 4,138 / 관찰 3,348(모바일 6,155) / 자동매매 1,390 / 백테스트 848 / 자가발전 2,658 · 접근성 aria-live 0·main 0·aria-current 0·H2 0·aria-label 50·title 37 · 가로 오버플로 0(B: docScrollWidth==viewport).
