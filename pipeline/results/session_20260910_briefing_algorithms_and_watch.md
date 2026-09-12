# 2026-09-10 관찰3열·브리핑 지표/인물 해석

범위: 관찰 배치와 브리핑 수집/해석 보완. 자동매매 운영/분석/전략 개편은 DESIGN_DESK_V2 §18 설계 후 대표님 승인 대기이며 구현하지 않았다. 기존 dirty 변경과 매매 엔진/원장은 보존했다.

## 확인한 원인과 반영

- 관찰 RSI가 차트 옆 적층에 있어 왼쪽 공백을 유발했다. 구조/단기/RSI420px3열, 한 열 스크롤 구간,420px 실시간 차트와 전체폭TradingView로 재배치. 모바일은 한 열, TV340px/구간380px. 달력 details를 제거해 상시표시.
- `fetch_macro_releases.build_bls_release_rows`: 배열12칸 전 비교가 결측월을 건너뛰어 CPI YoY를 잘못 계산했다. 정확한 YYYY-MM로 비교하며 결측은 보존. CPI·근원·고용·임금의 동일 vintage 전월값을 별도 기록.
- `crypto_desk._macro_release_cycle` → `run_collection_cycle` → `BriefingObservationStore`: 기존 macro lane에 역사자료 일1회 수집 연결, BLS시간당1회. 평소 최대1시간·발표주변120/60/30초 기동. `desk_jobs._macro_slot_or_skip`는 구24시간 receipt도 마지막실행+1시간으로 보정, DB직접수정 없이 동일 claim키 유지. source STALE/ERROR와 row 오류를 job오류로 전달.
- `desk_data._macro_surface_rows`: 실제전월추세/예상대비/경제적 의미/시장반응 분리. CPI둔화≠물가수준하락, 고용둔화의 양면 명시. `_macro_history_with_releases`가 아니라 실제 함수명 `macro_history_with_releases`에서 월/단위/수집시각 대조 후 새 vintage 선택. shell의 월 불일치·null실제값 미병합도 수정, 기존 원본보존.
- 인물 실제보관24건 중14ready/10error. 근거refs2·숫자3·timeout5 및 재시도 정체. `dashboard/desk_interpretation.py` schema refs enum/90초/검증실패1회보정/총5호출, error와new교차. 고래자산별안정scope·최신head선택으로 신규고래 작업 폭증 완화. 진단응답은 로컬만 저장.

## 검증

최종 명령(운영 API는 요청하지 않음):

```powershell
.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_desk_interpretation.py tests/test_desk_route_contract.py tests/test_crypto_desk.py tests/test_briefing_observations.py tests/test_desk_historical_series.py tests/test_desk_jobs.py tests/test_desk_journal_route.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp "$env:TEMP/desk-final-macro-people-0910-b"
$env:NODE_PATH='C:/Users/ddolm/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules'
node tests/desk_briefing_harness.cjs
node tests/desk_chart_harness.mjs
git diff --check
```

- Python **290 passed /55.88s**. 앞선 agent실행의 Windows CSRF 연결중단1건은 표적61개 및 최종290개에서 재현되지 않았다.
- 활성 차트 하니스 **47/47**. CDN/캔버스 폴백·빈자료·실제캔들 렌더 경로 검증.
- 마지막 고용 순감소 표현 보완 후 지표 표적 **45 passed**. 음수 고용이 덜 음수가 되는 상황을 고용 증가로 설명하지 않는 반례를 추가했다.
- Browser **27검사/40상태, errors0**. 모든 API와 외부TV는fixture. `C:/Users/ddolm/AppData/Local/Temp/desk-briefing-HO75mH/browser.json`. 시각검수1920/375는 `desk-briefing-cEXPS1/watch-zones-*.png`, 최종 동일배치 회귀.
- 공식 공개데이터 TEMP수집: `macro-official-verify-z8yjxqyk`, BLS5종·FRED2198개월·rowerrors0. CPI3.3648%, 전월3.5314%, 변화−0.1666%p. 원천 [BLS CPI](https://www.bls.gov/news.release/cpi.htm), [발표일정](https://www.bls.gov/schedule/news_release/cpi.htm), [API한도](https://www.bls.gov/developers/api_faqs.htm). BLS ICS 관련일정0건은 `BLS_SCHEDULE_NO_RELEVANT_EVENTS`로 보존하며 정상이라고 숨기지 않았다.
- 실제 실패 인물원문1건, TEMP보관본으로 기존 `gemma4:12b` 생성: **ready,11.05초,1호출**. `desk-person-local-verify-83j86zf_/result.json`. 전체운영error복구 주장이 아니다.
- 사용스킬: impeccable, root-cause-trace, safe-probe, 외부원천확인 agent-reach. 역할: lead(UI통합·실검증), researcher(공식수집·계산·스케줄러), test_contracts(인물구현·독립UI계약검토), qa(독립macro검토·배치검증). UI검수 null월실제값 미병합 finding 채택해수정.

## 운영 경계와 남은 일

최종 독립 QA: 월/단위/vintage·발표전 예상치·carry수집시각·시간당스케줄/구영수증·이력수집경계를 실코드와 assertion으로 대조, 추가 수정이 필요한 확정 결함 없음. 새 collector가 GET에 연결되지 않았음을 확인했다. 기존 GET의 해석자료 archive 기록을 무부작용이라고 주장하지 않는다. QA는290개 테스트를 재실행하지 않았으며 위 숫자는 lead 실행 결과다.

서버/collector 재시작·운영DB변경·봇제어·주문·설정변경 없음. shell은 새로고침으로 새파일을 읽지만 프로세스가 이미 import한 Python모듈의 운영반영은 재시작/새producer프로세스 실행에 달려 있다. 자동매매 탭은 대표님 승인 후 착수한다. 공개원천 지연·실패와 관측반응 결측은 화면에 남으며 즉시확정된 방향으로 만들지 않는다.
