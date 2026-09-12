# 2026-09-10 UI 정보 표시 디테일

목적: 배치 개선에 이어 손익 금액·수익률·평가시각·조회상태를 정확히 표시하고 글자/행/빈 차트 높이를 보완한다. 변경 범위는 활성 inline shell, `/api/trade`의 기존 필드 투영, 표시 회귀와 관련 문서. 엔진/계산/원장/봇 실행은 변경하지 않는다.

## 조사와 구현

- impeccable 제품 화면 기준 적용. researcher는 `crypto_reader` 생산자→`crypto_desk` trade 화이트리스트→shell 소비자 추적. qa는 기존/새 fixture 화면의 상태·높이·읽기 동선 검수. test_contracts는 지정 두 테스트 파일만 작성. lead가 shell/API·통합 소유.
- 기존 브리핑 seat는 R 단위만 표시했다. 미실현 USDT/ROE는 이미 전달됐으며 qty/마크 시각은 reader에서 만들어도 API가 누락했다. API에 세 필드를 그대로 추가했다.
- 손익 상태(이익/손실/0/미확인), 부분합의 확인 건수, 가격/거리/보유 필드를 반영. 실제 비용 제외 basis와 ROE 추정 증거금 분모를 명시했다.
- 자동매매의 account 실패/admin 성공 응답에서 `positions_available:false`가 0건으로 보이는 경로 수정. 조회 실패·실제 무포지션 구분.
- 현금 잔고 수익률/초기 seed 비율/포지션 ROE 구분. 기존 MTM의 펀딩 제외와 마크 누락 한계를 표시하고 마지막 curve 시각을 인용. 계산식을 재작성하지 않는다.
- 제목18px/요약17px, 필드13px/설명12px. 모바일 헤더에서 뒤로가기 단독 행 제거, 상태 말줄임 제거. 비오늘 계좌 접기 상태는 기존 fold 보존 경로 사용. 백테스트 실행 DOM을 제작 앞에 배치.
- 성과 빈 차트 높이 축소, 유효값 복귀 시 기존 차트로 복원. 0을 빈 값으로 처리하지 않는다.

## 검증

- Python: `.venv-win/Scripts/python.exe -B -X utf8 -m pytest tests/test_crypto_desk.py tests/test_desk_route_contract.py -o addopts= -q --tb=short -p no:cacheprovider --basetemp <TEMP>/desk-details-final-py` → **134 passed**. 기존 금액/% 계약 검사는 더 정확해진 현금 잔고 라벨로 갱신. 원본 투영 양수/음수/0/null 추가.
- `node tests/desk_chart_harness.mjs` → **ACTIVE 47/47**. dormant 모드는 제외.
- 브라우저 1차 확장: **19검사/40상태, errors0**. `TEMP/desk-briefing-YR1txj`. 부호·결측 소계·조회 실패/0건·HTML escape·접힘과 폴링 보존.
- qa 독립 시각5상태: `TEMP/desk-final-qa-d7c58a2b` 포지션1920/375, 지표375, 성과1920/375. overflow/console/예상 밖 요청0. lead가 포지션375와 지표375 직접 확인.
- 최종 확장 브라우저 **21검사/40상태 통과, 오류0**. `TEMP/desk-briefing-NTC4sP/browser.json`. 빈→0값 포함 유효자료(180px 복구)→빈 상태를 네 차트에서 검증. MTM 마지막 시각/mark_gap true·false·missing/악성 문자열/펀딩 제외 표시 검증. `git diff --check` 통과.

실제 운영 화면과 모델 생성은 이번에 확인하지 않았다. API는 브라우저 fixture로 가로채고 Python 원장은 임시 경로만 사용했다. 서버/collector 시작·재시작, control POST, 거래상태 변경 없음. API의 추가 투영 필드는 실행 중 서버에 자동 반영됐다고 주장하지 않는다.

후속: 관찰/자가발전 빈 상태 및 시장 좌우 길이 차이. MTM 생산자의 펀딩·누락 마크를 포함하는 완전한 총자산 계약은 별도 검토가 필요하며, 이번에는 해당 수치를 정확한 현재 총자산으로 부르지 않도록 표시를 보완했다.
