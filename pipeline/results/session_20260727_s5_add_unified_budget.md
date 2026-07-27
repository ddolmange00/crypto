# session_20260727 — 전담팀 S5: ADD-2 통합 예산 + 결합위험 봉합

- **커밋**: `a09a8bd3` (16 files, +463/−39) · **배포**: 봇 재시작 PID 71712
- **설계 SSOT**: `DESIGN_POSITION_TEAM.md` §4.2 F5(판정1·2·3, ⑧-1·⑧-2) · §8.2 S5 · §8.3-6·7·9
- **캠페인 위치**: S1~S5·S7 ✅ — 잔여 **S5-b(계획 유닛 라쳇 blended-base — 설계가 독립 검수 요구, 다음)**·S6·S8(🔴선행=λ̂ 분모)·S9·S10

## [원인]
추가매수 2계열이 같은 물리량을 별도 카운터(3+3=최대 6유닛)로 세고, fav_pre 무상한(레그1 이익 무한 반납), partial-then-add 캡 구멍, SECONDARY의 runway·MR 규율 부재 — "계획 없는 추가" 한 뿌리.

## [수정 내용] (검수 반영 포함 — 위 커밋 메시지가 상세 SSOT)
통합 유닛 예산(다이얼 병행 실동)·간격 ATR화(상단도 tick cap 단위 통일)·⑧-1 희석 바운드(q≤Q·g/(fav−g), g=tick milestone cap)·⑧-2 has_filled_add 승격·MR secondary 금지(charter-first)·SECONDARY barrier_room_ok+전용 사유·kill 미러 재검·spacing 검증·문서 3건 정정.

## [검증 결과]
`pytest tests/auto_trade -q -o addopts=` → **4913 passed** EXIT=0. 3채널 REFUTE(safety·quant opus + grok) **S0=0**. 신규 lock: 통합예산·다이얼 실동·희석 손계산 4점·κ 스윕 공밴드·partial-then-add·MR reaped-row·budget=0·kill 미러.
- **F1 기각 실증**(safety "charter 해독 불가" deploy-blocker 주장): `git show HEAD | grep -c add_favorable_ceiling_r` = 2 — 키는 S1부터 payload에 존재, S5는 리졸버만 추가. 검수 주장도 실코드 대조 후 채택한다는 원칙의 실례.
- **판정2 대조(06 blended-R)**: `risk/sizing.py:222-223` ADD 경로가 기존 leg 리스크를 per-trade R에서 netting — 유닛 수와 무관하게 blended 총리스크 유계 실확인(Turtle roll-up 등가의 실집행부).

## [남은 위험 요소 / defer 등재]
- **S5-b(다음 슬라이스)**: 계획 유닛 체결이 signal-exit 라쳇을 끄는 절벽(F5 부작용) — base_quantity durable 산출 필요, 2렌즈+모델독립 별도 검수(설계 명시).
- ⑧-2 무기한 재무장: add-then-partial 코호트가 blended 평단 노이즈 밴드 재진입 시마다 캡 재점화(보수 방향·후퇴 없음) — `rung_preserved` abstain census 전후 비교로 판정(quant S3-2).
- legacy(무charter) 구조 최대 3+3+1=7 vs kill add-rate 24/6=4 — 과-트립(안전측) 선재 결함, chartered는 해소(quant S2-6).
- Turtle ½N의 축 이식(전진 간격→되돌림 하한) 정당화 부재 — S6 구조 앵커에서 재론(quant S2-5).
- `_KIND_ADD_UNITS[MR]=1`의 의미(ladder rung)와 카운팅 계약(ladder 비대상) 모순 — 사문이나 훗날 이중계상 위험(quant S3-1) · bare dict → 4번째 ThesisKind 시 KeyError(quant S3-4).
- 앵커 κ=2도 deep milestone(피크≥2R)에선 pullback 밴드가 점으로 붕괴 — continuation 모드만 잔존(설계 coherent 판정 유지, 관측).

## 다음
S5-b(라쳇 blended-base) → S6(구조 앵커 생산자) → S8(선행: `learn/scan_disposition` λ̂ 분모 창-교집합 재정의 — 미봉합 소비=PIT S0).
