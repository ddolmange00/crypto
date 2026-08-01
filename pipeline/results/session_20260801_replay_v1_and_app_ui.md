# 세션 결과 — 11_replay R0 완료 + R1 착수(번들 스키마) + 앱 네이티브화·신 UI (2026-08-01)

> 대표님 지시: "백테스터부터 빨리. 전략-시나리오-매매(관리) 한 세트. 동적 관리 폐기 → 전략별 매뉴얼.
> 자연어→전략 생성. 백테스터는 앱 안의 기능(로딩→메인→브리핑/자동매매/성과/백테스트, 디자인 스킬로 세련되게)."

## 완료

**R0 조사 2건** — ①REPLAY_LAB_DESIGN 판정표(가능성 확정: virtual-clock 차단 = `ticks.py:312` 한 줄 · 설계 stale 5건 정정 · 데이터 1차 소스 = Binance 공개 아카이브 확정) ②SYSTEM_AUDIT 전수 3분류(결함17/미배선15/설계선택6/반증5 · RL흡수13/RL선행16/독립21) — 원장: `session_20260801_system_audit_triage.md` · `11_replay/research.md`.

**lead 판정 3건** — 패키지=`auto_trade/replay/` 단일 · **매뉴얼 실행기=프로덕션 `manage/playbook.py` 소유**(replay는 import — 관리자 이원화 금지) · `ticks.py:312`는 R1-2+2렌즈.

**R1-1 번들 스키마 착지** — `manage/playbook.py`(ManagementPlaybook: 선언 스텝 2어휘 PARTIAL_EXIT/MOVE_STOP, 오름차순·중복금지·합<1·no-retreat 불변식, digest) + `replay/bundle.py`(StrategyBundle = strategy_id ref + 매뉴얼 실물 + overrides, digest=재현성 축) + 계약 테스트 7 green.

**앱 네이티브화 + 신 UI** —
- `desktop/CryptoTraderShell.swift` + `build_desktop_app.sh`: swiftc arm64 네이티브 창(WKWebView, JS confirm/prompt→NSAlert 구현 — 미구현 시 제어 버튼 전멸이라 필수), 크롬 의존 폐지. 스모크: 네이티브 프로세스 기동→ensure 체인→**대시보드 HTTP 200**(Rosetta 사고 재발 0).
- `scripts/ops/desk_ui.html`: 대표님 스펙 그대로 — 부트 시퀀스(실프로브 연동 캔들 로딩, 시그니처) → 메인(계기 4 + 세로 메뉴, 키 0~4) → 브리핑/성과 자체 렌더(실키 대조 프록시 `/api/overview`·`/api/briefing`) → 백테스트 페이지(자연어 입력 → `data/replay/bundle_drafts.jsonl` append 큐 실배선). 디자인 = frontend-design 스킬(호박광/모노 워드마크/국내 손익색 빨강수익·파랑손실). 스크린샷 검증.
- desk `--ensure`가 대시보드 자동 기동 흡수(빈 화면 원천 차단), 스모크 후 전부 정지 복원(봇·대시보드·데스크 OFF — 대표님 지시 상태).

## 검증
- `pytest tests/auto_trade` → **5,179 passed**(+7 번들/매뉴얼 계약) · desk 계약 테스트 6 passed · desk 스모크(신 UI 서빙·overview 정직 false·draft 저장) 출력 인용 완료.
- 검수 채널: 스키마 슬라이스는 자체 검증만(self-reviewed) — R1-2(ticks 수정)부터 2렌즈 필수로 계약됨.

## 다음 (R1-2~R1-8 — plan.md 큐)
VirtualClock+HistoricalTransport → build_runtime(weapons=)+inert notifier → DatasetManifest+아카이브 다운로더 → driver+격리 store → 매뉴얼 실행기 → 종단 리포트 → 재현성 계약.

[남은 위험] 앱 실행 시 macOS가 미서명(ad-hoc) 앱 첫 실행 확인을 물을 수 있음(우클릭→열기 1회) · 데스크 상태는 대시보드 OFF면 전부 미확인(bot_alive 프로세스 프로브 = A-트랙 큐) · 렉 수술 미착수(자동매매 페이지의 대시보드 임베드는 수술 전까지 무거움).

## 2차 정정 반영 (같은 날 — 대표님 UI 피드백 + 대시보드 은퇴 확정)

- **대시보드 은퇴 1단계**: "대시보드 내용을 앱에 구현, 대시보드는 없어질 것" 확정 → desk가 `crypto_reader`
  **인프로세스 직독**으로 전환(HTTP 프록시·iframe·자동기동·dash 버튼 전부 제거). 실측: reader는 순수 stdlib이고
  인프로세스 v3_admin 0.91s — 구 15s+ 렉은 웹서버 껍데기 문제였음(은퇴 = 렉 해소). 부수 봉합 2건: bot_alive
  프로세스 프로브 1순위(잔상 오표시)·self-deadlock 실사고(비재진입 Lock 재진입 → RLock, 실측으로 발견).
- **UI v2 (애플 디자인, apple-design 스킬)**: 허브 홈 = 가운데 정렬 세로 메뉴(대표님 정정 스펙) · 뉴트럴 다크
  ·SF 대형 타이포·press 즉시 피드백·reduced-motion/transparency 대응 · 페이지 = 반투명 툴바.
- **브리핑 한글화**: 서버측 문장 조립(`_briefing`) — 오늘 성적/진입/놓친 것(관망·기각 사유 상위, 한국어 라벨)/
  반복 패턴(detail 문장)/최근 7일 net-R 표. JSON 덤프 폐지.
- **검증**: 스크린샷 3면(허브·브리핑·자동매매) — kill 시각 키 버그(`tripped_at`→`kill_tripped_at`)를 스크린샷으로
  발견·수정 · desk 계약 테스트 6/6 · 종료 후 전부 정지 복원. 대시보드 은퇴 2단계(껍데기 파일 제거)는 앱 상주
  안정 확인 후 별도 슬라이스(plan A-트랙 큐).

## 3·4차 지시 반영 (같은 날 — 헤지펀드 브리핑·관찰 페이지·성과 차트·전체 이식 방침)

- **데이터 어댑터 신설** `scripts/ops/desk_data.py`: 한글 번역 사전(레벨 종류·레짐·오버레이·판정 근거 — 영어
  변수명 표시층 노출 금지 SSOT) · 관찰 payload(스냅샷 직독+Binance 공개 GET 시세/펀딩/OI, TTL 캐시) ·
  마켓 payload(야후 미장 6지수·크립토 보드·코인게코 도미넌스·경제 캘린더=봇 macro_calendar 재사용·뉴스 RSS
  이중소스) · 성과 시리즈(daily/mtm/growth/underwater/benchmark). 공개 호스트 = infra/endpoints SSOT 파생
  (safety_invariant_check PASS — 하드코딩 경고 4건 원천 해소).
- **UI**: 관찰 페이지 신설(심볼 탭 6·TradingView 그리기 차트·지지/저항/매물대/TF수급/근거 전부 한글) ·
  브리핑 상단 시장 4카드 · 성과 캔버스 차트 4종(라이브러리 0).
- **검증**: 어댑터 라이브 실측(BTC 62,929 −3.0%·S&P +1.05%·도미넌스 56.2%·NFP D-6.6·뉴스 6건) + 스크린샷
  4면(관찰 상/하단·브리핑·성과 차트) + safety PASS + desk 테스트 6/6.
- **전체 이식 방침**: 전수 판정표(완료12·유지1·변형24·폐기22 + 미배선 3건) =
  `session_20260801_dashboard_migration_inventory.md` — 변형 24가 은퇴 2단계의 실행 큐.

## 5차 지시 — 변형 24 이식 (같은 날)

- **한글 사전 3종 신설**(`desk_data.py` — 표시층 영어 0 원칙의 SSOT): 관리 상황 27종(SITUATION_KR)·액션 9종·
  게이트 거절 사유 25종·청산 액션. 실측 예: "구조 무효화 → 전량 청산 · 채택", "KILL 스위치 활성 · 낙폭 한도".
- **자동매매**: 오늘 산출량(KST 게이트/체결/관리 — 3축 0이면 경보) · 시나리오 큐 8행 · 게이트 최근 8+거절
  상위("동일 심볼 포지션 보유 29,730건") · 관리 저널 10 · 셀 졸업 · 재발 감사 · 로그 tail(/api/logs).
- **관찰**: 봇 시야 캔들차트(경량 캔버스 — 15분봉 96 + 지지/저항/매물대 점선 한글 라벨 + 도면 손절/익절 +
  진입▲청산▼ 마커 = 죽은 chart_markers를 shadow_account_fills 직독으로 재배선) · 활성 도면 카드 · 파생 관측 카드.
- **성과**: KPI 6(수익률·시가평가·미실현·최대낙폭·BTC 알파 −10.5%·재구성 검증됨 배지) · 먼지 구분 · 아쉬운
  청산 복기 카드. **브리핑**: 심볼별 성적 · 뉴스 = 봇 수집 우선(RSS 폴백).
- **실사고 1건**: innerHTML 직후 캔버스 렌더 → clientWidth 0 빈 차트 — rAF 2중 지연으로 봉합(성과 차트 동일
  클래스 전수 적용). 검증 = 스크린샷(캔들차트+TV·게이트 표) · desk 테스트 6/6 · safety PASS · 전부 정지 복원.

## 6차 지시 — 봇 시야 차트 TF 정합 + UI 전면 개편 (같은 날)

**[원인]** ①차트의 "근거 없는 근접 저항선"(대표님 실지적) = 표시층이 LevelBook 전 TF를 무필터 덤프 —
실측: 현재가 −0.005%의 "지지"는 5m 잔요철, 진짜 구조 지지는 4h −0.19%. 봇 자체는 이미 방어됨
(관리층 구조 읽기 = `levels/query.py:84` H1 하한 · TP = 경제 하한 0.303%). ②세로 장문·빈칸·촌스러움 =
860px 센터+1열 스택(진단 SSOT = desktop/DESK_UI_CRITIQUE.md).

**[수정]** 서버 = `_levels_kr`에 structural 플래그(봇 SSOT 거울) · TF별 klines(15m/1h/4h)+RSI(14) ·
exit_reviews verdict 조인 · desk_brief(AI 해석) 배선. UI = 풀블리드 1560px·2열 관제 그리드·KPI 스트립
전면 개편 + 봇 시야 차트 v2(TF 셀렉터·구조 진하게+TF 라벨/단기 흐리게·라벨 충돌 회피·거래량 밴드·
진입밴드 음영·TV interval 동기). 버그 3 = TTL sentinel 42억분 · 승률 x100(구 코드 유래, 실측 51.0%) ·
perf 스트립 fetch 경합.

**[검증]** 스크린샷 4면(관찰 15m/4h·브리핑·자동매매·성과) · API 실측(momentum {15m:44.9,1h:34.2,4h:36.9} ·
verdict "아쉬움/잘함" 실데이터 · AI 해석 실존) · desk 테스트 6/6 · safety PASS. **[잔여]** 봇쪽 근본 =
240-bin 과분할 소스 수리(query.py 주석 "별도 캠페인" — Replay Lab 후 후보) · 포지션 확장 필드 실물 검증은
봇 가동 후. 데스크는 새 UI로 가동 유지(대표님 열람 중 — 앱 리로드만 하면 반영).

## 7차 지시 — 관찰 공백 재배치 + 자가발전 페이지 (같은 날, 커밋 1b08df0c에 코드 포함)

- 관찰: 좌열(차트)이 우열(레벨표)보다 짧아 생기던 좌하단 공백 — RSI/TF수급/파생/판정근거를 풀폭 3열로
  하강 배치해 균형. 판정 근거의 미구현 오버레이 4축 영어 원문 → 한글 상태 문장.
- **자가발전 페이지 신설**(허브 6번): 규칙 기반 진단 — 근거 수치 전부 원장 인용, 다이얼 제안은
  NUMERIC_TUNING_KEYS 실존 키만(0-A). 실측 7건: KILL 래치(주의) · 손절 과민 65%(entry.buffer_atr 등
  다이얼 3) · 슬롯 병목 90%(RS 3슬롯 레버) · 아쉬운 전략 L1_fvg −7.91R · 기여 1위 RF6 +11.11R ·
  관망 병목 · 셀 졸업. + 전략별 성적표(표본/승률/합계R, 표본부족 라벨) + 다이얼 오버라이드 현황.
  성격 = 제안(봇 매매 무영향), 최종 판단 = 대표님.

## 8차 지시 — 그록 개편 감사·복구 + 창 확대·캘린더 업그레이드·부트 모션 (같은 날)

- **그록 개편 판정**: 골격 발전(레일 셸·월 캘린더 그리드·기간 탭·초안 큐 배선·결론 카드) = 유지.
  **소실 4건 전수 복구** = TF수급 CVD 기울기·괴리 컬럼 · 오버레이 경보 칩+레벨 품질 · 구조 판정
  보류(abstained) 표기 · RSI 과열/과매도 태그. **재발 2건 재봉합** = 관찰 좌하단 대공백(하단 풀폭
  3열 재적용 — cols.thirds CSS도 그록이 지웠던 것) · 레벨 표 역할 세로 줄바꿈.
- **경제지표 달력 v2**: 서버 일정을 upcoming 5건 → 이번 달 이후 전체(13건·8~12월)로 확장 + kind.
  ◀▶ 월 네비(+오늘 복귀), 일정 행 펼치면 지표 해설(CALENDAR_GUIDE — 무엇/호재 조건/악재 조건/
  읽는 법. 컨센서스 수치는 무키 소스 부재라 미제공 명시 — 지어내지 않음 §3-A). 9월 이동 실검증
  (NFP 9/4·CPI 9/11·FOMC 9/16).
- **창 확대**: 1280x840 → 1560x980(UI 풀블리드 폭 정합), 화면 작으면 visibleFrame 클램프,
  minSize 1000x680, 배경 #000 정합 — swiftc 재빌드(arm64).
- **부트 모션**: 글자별 블러 해제 스태거(T는 포인트 레드) + 은은한 글로우 pulse + 시머 그라데이션
  바 + '관제 데스크' 트래킹 서브라벨 + 종료 시 스테이지 스케일 전환. reduced-motion 전부 대응.
- 검증: 스크린샷(허브·브리핑 캘린더 8월/9월·관찰 하단 3열) · desk 테스트 6/6 · safety PASS.

## 9차 지시 — 헤지펀드 데스크 브리프 + 허브·부트 세련화 + 풀폭 정합 (같은 날)

- **데스크 브리핑 서사 신설**(`desk_data.desk_view` — 룰 기반, 전 수치 공개시세·봇 원장 인용):
  시장(미장 톤 판정 위험선호/회피/혼조·선물 갭 힌트·VIX 수준·달러/금리) · 크립토(미장 동조/디커플링
  판정·알트 breadth·도미넌스) · **BTC 도면**(구조 지지/저항 박스 + 봇 레짐 + 유력 시나리오 좌표 +
  관측 신선도 정직 표기). 브리핑 좌측 메인 = 이 서사 + AI 해석 승격, 봇 기록·최근7일은 우측으로.
- **허브 v2**: 레드 T 마크·글로우·메뉴 6종에 설명 서브라벨+번호+hover 화살표+스태거 진입.
- **부트**: 감상 시간 3.0s(대표님 "천천히"), 글자 스태거 1.0s로 확장.
- **풀폭 정합**: .content 1560 캡 제거(1880 안전선) + 우측 열 clamp(380~480px) — 1·4·5페이지
  우측 빈 띠 소멸(창 확대에 UI가 따라옴). 검증 = 스크린샷(허브·브리핑·성과).
- impeccable(product 레지스터) 적용: 부트/허브만 브랜드 모먼트, 페이지는 밀도·절제 유지.

## 10차 지시 — 자동매매 3뷰 + Replay Lab R1 병렬 착수 (같은 날, 진행 중)

- ✅ 자동매매 3뷰(운영·보유 전략 19종 roster·성과 통합) 커밋 70ee17cd — 스크린샷 검증.
- 🔄 R1-2(VirtualClock+HistoricalTransport) opus 일꾼 진행 중 — lead 판정 전달: bookTicker는
  optional 입력(아카이브 2024-03 이후 미발행 실측 — R1-4 프로브), 조용한 폴백 금지·정직한 부재.
- 🔄 R1-4(DatasetManifest+다운로더) 1차 완료(dataset.py + 테스트 18, dry-run 271파일, CHECKSUM
  대조·404=MISSING 기록·digest에 built_at 배제) — metrics 시리즈 1행 추가 지시로 재개.
- lead 실측: build_runtime에 clock/transport/notifier 주입 seam 기존재(bootstrap.py:431) ·
  가상시계 차단점 = watch_tick의 time.monotonic() 1줄(ticks.py:312 — 수정 시 2렌즈) ·
  notifier 미주입 = env로 실발신 위험(F3 — replay 드라이버에서 inert 강제 예정).
- 별건 표면화: test_dashboard_level_regime_mirror 실패(코덱스 ea777767 창 계약 미러 드리프트)
  — 스코프 밖이라 분리 태스크 칩(task_bde0b424)으로. desk 테스트는 lead 환경 6/6(일꾼 보고
  4건 실패는 재현 안 됨 — 환경 특이로 기록).

## R1-2·R1-4 착지 + 2렌즈 검수 완료 (2026-08-01 오후)

- 커밋 b1a6022a(가상시계·과거전송·데이터셋) — lead 재검증 replay 38 passed·safety PASS.
- **2렌즈 REFUTE(quant+safety, opus) 합의: S0=0 · S1=0** — lookahead(형성봉·미래구간·미래펀딩) 전부
  차단 확인, 실네트워크/주문/서명 표면 0, 리다이렉트/traversal/스머글링 기각.
- S2 12건·S3 12건 = 전부 R1-5(driver) 착수 게이트로 편입(plan.md ①~⑪): 핵심 = F1(metrics 4경로
  서빙 없으면 종단 리플레이 스냅샷 0) · F7(watch 레인 host monotonic → 트리거 영구 STALE) ·
  S2-1(notifier 미주입 = 텔레그램 실발신) · S2-2(오배선 양방향 무가드) · F6/S2-3(gap 조용 강등).
- 미완(정직): R1-5 driver·R1-6 매뉴얼 실행기·R1-7 리포트·R1-8 재현성 계약 + 백테스트 페이지 배선.
  실데이터 다운로드(301파일)는 대표님 국면 1회 실행으로 확정 예정.
