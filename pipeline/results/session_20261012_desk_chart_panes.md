# 2026-10-12 데스크 관찰 차트 칸 분리 · 장·중·단기 종합 패널 정리 (crypto-9f, 브리프 01)

정민님 지시(crypto-8c 조율): 관찰 차트 오른쪽 가격축이 아래 보조지표 칸까지 침범 → 점검·수정, 장·중·단기 추세 패널 점검·정리.
범위 = `ui/desk` 화면만. 종합 점수 가중치·임계값·수식은 바꾸지 않았다(예측력 조사 = 브리프 02). 작업 트리 반영만, **커밋·`ui/desk/dist` 빌드(:9113 반영) 안 함**.

## 1. 원인
- 보조지표 5종(거래량·CVD·OI·롱숏비·펀딩)을 메인 칸 하나에 overlay `priceScaleId` + `scaleMargins`로 겹쳐 그렸다. 캔들은 아래 41%를 여백으로 비웠지만(`scaleMargins.bottom 0.41`), 메인 가격축은 칸 전체 높이에 눈금을 찍어 지표 영역 옆에 70,000~60,000 같은 가격이 나왔다(`..._assets/before_BTC_4h_chart.png`). 지표 칸 경계선(`.psep`)도 HTML로 덧그린 가짜였다.

## 2. 변경 파일
| 파일 | 내용 |
|---|---|
| `ui/desk/src/lib/lwc.js` | `addXxxSeries(o, paneIndex)` → `chart.addSeries(Kind, o, paneIndex)` (lightweight-charts 5.2.1 네이티브 칸) |
| `ui/desk/src/lib/desk.js` | 아래 2-1~2-4 |
| `ui/desk/src/lib/shell.js` | 칸 이름표의 고정 `top:%` 제거(처음엔 숨김), `.psep` 3개 제거 |
| `ui/desk/src/desk.css` | `.psep` 제거 · 종합 행 2줄 그리드 · 성격 태그 · 배지 · 세 몫 줄 · 엔진 줄 · 넓은 대화상자 |
| `ui/desk/SCREENS.md` | 2026-10-12 절 추가(칸 분리·종합 패널) |

### 2-1. 메인 차트(`buildObs`)
- 칸 0 = 가격(캔들·EMA·VWAP·볼린저·겹침 레이어), 칸 1 = 거래량+CVD, 칸 2 = OI+롱숏비, 칸 3 = 펀딩. 높이 비율(stretch factor) 0.59 · 0.13 · 0.13 · 0.15(기존 `.psep` 59·72·85%와 같은 비율). 캔들 여백 위·아래 0.06.
- 칸 번호는 실제로 그린 칸 순서대로 준다 — 라이브러리 `_getOrCreatePane`이 없는 번호를 다음 빈 칸으로 당기므로(OI·롱숏 데이터가 없는 심볼이면 펀딩이 칸 2로 감). overlay 눈금은 `chart.priceScale(id, paneIndex)`로 그 칸에 적용.
- 지표 눈금은 숨긴다: 전역 `localization.priceFormatter`가 모든 축 형식을 가격 자릿수로 덮어(라이브러리 `_formatPrice`) 거래량·OI·펀딩 눈금을 제 단위로 못 찍는다. 현재값은 칸 이름표에 쓴다(롱숏비 이름표에 선 색 추가).
- 칸 경계 끌기 끔(`layout.panes.enableResize: false`), 경계선 색 `--line2`.
- `placePaneLabels`: 칸 이름표(HTML)를 칸 `getHTMLElement()` 위치로 맞춘다. 라이브러리가 칸을 추가한 뒤 몇 프레임에 걸쳐 배치하므로 "칸이 차트 안에 들어오고 두 프레임 연속 같은 위치"일 때 붙인다. 첫 구현(첫 프레임에서 읽음)은 이름표가 777/878/979px(차트 800px 밖)로 밀린 것을 측정으로 잡아 고쳤다. 없는 칸의 이름표는 숨긴다.

### 2-2. 겹침 레이어(칸 0)
- `Layer`의 clip 비율 인자 제거 — 칸 경계가 대신 자른다. 하단 범례(VPVR·청산 군집)는 칸 0 아래에 붙는다. 다른 차트의 `zoneLayer(1)`·`liqLayer(1)` 호출도 `()`로 정리(동작 같음).
- 기존 라벨 겹침 3건 수정: ① VPVR POC 이름표가 왼쪽 강한 구간 이름표 위에 겹쳐 찍힘 → 프로파일 끝 옆(x = 폭 20% + 8px)으로 ② 강한 구간 이름표 충돌 간격 15px → 28px(이름표가 두 줄이라 ETH 일봉에서 겹쳤다) ③ 단기 레벨·기준선 라벨은 선이 칸 밖이면 그리지 않음(1분봉에서 화면 밖 레벨 라벨이 하단 범례 위에 잘려 보였다).

### 2-3. 종합 패널(`RULES`·`signals`·`composite`·`buildSynth`) — 화면만
- (a) 추세 추종 vs 역발상 구분: `RULES`에 성격 열(추종 · 역발상 · 구조 · 심리 · 환경 · 혼합). 행마다 성격 태그(역발상은 보라), 성격 순으로 묶어 정렬. 지평마다 **"추종 · 역발상 · 기타" 세 몫**을 보인다 — 기존 점수 = 세 몫의 합(가중 기여 w·판정/ΣW×50을 성격별로 나눈 것, 수식·가중치 불변). 예: XRP 중기 −7 = 추종 −19 · 역발상 0 · 기타 +12(서로 상쇄돼 '중립'이 되는 구조가 보임). 공포·탐욕은 극단(80↑·20↓)일 때만 역발상, 그 밖은 심리로 셈.
- (b) 펀딩 쏠림 이중 반영: 단기·중기 두 칸 모두에 그대로 두고(점수가 실제로 두 번 포함) '단기·중기 공통' 배지 + 해석 규칙 확인 사항에 "두 점수에 모두 들어감(이중 반영)".
- (c) 엔진 추세 사실: 12개 readmodel 스키마(`rust/crypto-domain/schemas/readmodel/*.v1.json`)에 TF별 direction/health/maturity가 없다(엔진에는 `crypto-map/src/trend/`, LSM 덤프 `crypto-runtime/src/dump/lsm/lines.rs`에만 있음; surface 라우트는 rm 축·피드 파일뿐). → 패널에 "엔진 추세 사실 … readmodel 미제공" 줄을 두고, 4시간·일봉 EMA 추세 행에 '데스크 EMA' 배지. 헤더에 "데스크 계산 · 예측력 조사 결과 반영 전".
- 행 레이아웃: 성격 | 신호·배지 · 기여 막대 / 값 · 의미(두 줄). 1280px에서도 값이 잘리지 않는다(이전 한 줄 배치는 1680px에서도 신호 이름이 두 줄로 꺾였다).
- 해석 규칙 표에 성격·확인 사항(알려진 한계) 열: 4H 모멘텀(인용 문헌은 1~4주 모멘텀 · 고정 % 임계), 호가 잔량 불균형(**미연결** — `S[s].book`을 아무도 채우지 않아 점수에 빠짐), 펀딩(이중 반영), 강한 구간 안 위치(**근거 기각** — `C:/pt/wt_hier/pipeline/results/session_20261012_map_hierarchy.md` §2), EMA 추세 2종(첫 봉 시드 · 진행 중 봉 포함 — 피드 h4·d1long 마지막 봉이 진행 중임을 확인), 공포·탐욕(혼합 셈).

### 2-4. 회귀 복구
- `a8f91581`(fix(runtime): harden shadow recovery…)이 클릭 처리부를 다시 쓰면서 `#rulesBtn`(해석 규칙)·`[data-rule]`(행 → 근거)·대화상자 배경 닫기 처리기 3개를 지웠다 → '해석 규칙' 버튼과 기여 행이 눌러도 아무 일 없음(SCREENS.md v7 명세 "누르면 근거"와 불일치). `650dc2ac` 원본을 되살리고 행 대화상자에 지금 값·지평별 점수 기여를 더했다.

## 3. 다른 차트
`#btcLiq`·`#dChart`·`#rpChart`·`#eqMini`·`#btEq`·`#btPx`: overlay 보조지표가 없는 단일 칸 → 같은 문제 없음(코드 확인). Layer 인자 정리만 반영.

## 4. 확인 방법과 결과
- 화면: `ui/desk` dev 서버(vite 127.0.0.1:5180, `/api` → :9113 프록시) + headless Chrome(CDP, 임시 프로필, 움직임 줄임) 스크립트 `session_20261012_desk_chart_panes_assets/cdp_shot.mjs`. Claude in Chrome 확장은 계정 불일치로 연결이 안 돼 CDP로 대신했다.
- 전·후 스크린샷(`session_20261012_desk_chart_panes_assets/`): BTC 4H 전·후, BTC 1분, ETH 1일, XRP 1시간(1280px), 종합 패널 전·후, 해석 규칙·펀딩 행 대화상자. 후: 가격 눈금이 가격 칸 옆에만 있다.
- DOM 측정(800px 차트): 칸 0 454 · 칸 1 100 · 칸 2 100 · 칸 3 115 · 시간축 28px, 칸 이름표 459/560/661px = 각 칸 위 +4px. 같은 봉 버튼을 두 번 더 눌러 재생성 → 차트 1개·캔버스 19개 그대로(쌓임 없음). 데이터 빈 칸 모의(페이지 메모리만): OI·롱숏 없음 → 칸 3개(522/115/133), OI 이름표 숨김, 펀딩 이름표 643px; 펀딩 없음 → 칸 3개, 펀딩 이름표 숨김. 해석 규칙 열림·배경 클릭 닫힘 확인. 모든 실행에서 콘솔 오류·경고 0.
- 나머지 화면: 메뉴 7개(브리핑·관찰·자동매매·전략·백테스트·시스템·기록)를 차례로 그려 콘솔 오류 0 확인, 기록 화면 리플레이 차트(구역 레이어 = 바뀐 `Layer`)는 그림으로 확인. 브리핑·관찰 밖 화면은 오류 점검만 했고 화면 검토는 하지 않았다(바꾼 것 없음).
- 빌드: `npx vite build --outDir C:/pt/desk_build_check` 성공(122 모듈, js 360 kB). `node --check desk.js` 통과.
- 안 돌린 것: `npm run build`(아래 5-1), `svelte-check`(tsconfig `checkJs: false`·include가 ts/svelte뿐이라 바뀐 JS를 검사하지 않음), `tests/v3/desk_projection.mjs`(대상 `data.js`·`scenario-projection.js`는 안 바꿈).

## 5. 남은 문제
1. **반영 대기**: crypto-surface는 요청마다 `ui/desk/dist`를 디스크에서 읽는다(`rust/crypto-surface/src/routes.rs` `read_static`, `scripts/ops/crypto_surface.py` `DIST`). `npm run build` = :9113 즉시 반영이라 정민님 승인 뒤 실행. 커밋도 승인 뒤. → **3차에서 배포 완료**(커밋 dd2f45aa 외, surface·runtime·데스크 — `session_20261012_desk_trend_readmodel.md` §7-3).
2. **엔진 추세 사실 미노출**: 화면에 엔진 direction/health/maturity를 나란히 보이려면 readmodel 스키마 + surface 투영(Rust) 변경이 필요하다 — 이 브리프 범위 밖. → **후속(같은 날 2차 지시)에서 처리**: readmodel map 축 TREND 행 + 데스크 엔진 추세 칸 — `session_20261012_desk_trend_readmodel.md`.
3. **종합 점수 로직**(표시만 했고 고치지 않음): 호가 잔량 불균형 미연결, 펀딩 이중 반영, 강한 구간 근거 기각, EMA 시드·진행 중 봉(리페인트), 4H 모멘텀의 심볼 공통 고정 % 임계, 추종·역발상 한 평균 → 브리프 02(예측력 조사) 결과 뒤 정리. 브리프 02 결과(`session_20261012_signal_predictiveness.md` §0: 데스크 방향으로 통과한 신호 0, 4h 짧은 되돌림은 부호 반대)는 이 작업 중에 나왔고 화면 점수·문구에는 반영하지 않았다 — 채택 여부는 정민님 결정(화면 문구는 "조사 결과 반영 전"으로 둠). → **후속에서 처리**: 조사 §7 권고대로 합산 점수 삭제·포지셔닝/맥락 분리 — 같은 파일.
4. **피드 데이터**: 레이크 구간 거래량·OI가 1e8배 작던 결함(전 화면: 4H 547봉 중 509봉 거래량 0, OI 08-28~09-25 0.001 고정)은 crypto-8c가 `scripts/ops/crypto_desk_feed.py`에서 고쳤다(미커밋, 이 작업은 그 파일을 건드리지 않음). 최종 BTC 4H 스크린샷에서 거래량·OI가 전 구간에 그려지는 것을 확인. 1년 VPVR·'1년 거래 %'는 피드의 느린 갱신 주기 뒤 다시 볼 것.
5. 칸 경계 끌기는 꺼 두었다. 원하면 칸 이름표를 칸 프리미티브(캔버스)로 옮겨 켤 수 있다. → 3차에서 다시 켬(이름표 추적·비율 유지).
6. 종합 패널이 두 줄 행 때문에 1680px에서 약 438px → 563px로 길어져 차트가 그만큼 아래로 내려간다. 1280px에서도 값·배지가 잘리지 않게 하려고 고른 절충이다. 더 짧게 원하면 0점 신호를 접는 방식 등을 정민님 판단으로 고를 수 있다.

## 6. 정리
- 띄운 것: vite dev 서버(5180, PID 확인 뒤 종료 → 포트 해제 확인), headless Chrome(실행마다 종료, 남은 프로세스 0 확인).
- 임시물 삭제: scratchpad 스크린샷·Chrome 임시 프로필 108 MB, `C:/pt/desk_build_check` 376 KB → 약 108 MB 확보. 증거 PNG 10장·캡처 스크립트(1.3 MB)는 `session_20261012_desk_chart_panes_assets/`에 남김.
- `ui/desk/dist` 수정 시각 = 10-08 그대로(이 작업에서 빌드 반영 없음).
