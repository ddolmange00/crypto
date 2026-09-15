# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md) · 열린 작업 = [PLAN.md](../../PLAN.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html) 표지 + 4장(큰 그림·전략·계획·코드 지도).
> 갱신 2026-09-16 밤 (`date` 실측). 세션 종료: 코드 작업은 다음 주(대표님). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **정답지 v2 초안 = 대표님 검수 대기.** `STRATEGY.md`에 2차 지시 반영: §0-5 결정 D-8(리스크 = 진입 정밀도, A 제거·B 유지)~D-12 · §18 이벤트·지표 결정 규칙(LLM 없음)+PB06 · §19 LLM 배치 계약(3자리·불변식 10) · §20 포지션 관리 상황 매트릭스(+대표님 원칙 대조) · §21 크립토 밖 컨텍스트(미 거시·지수)·Binance 규격 — **국장·미장 주식 매매는 3차 지시(D-9)로 범위 밖, 정본에서 제거** · §22 계약 규약 20건 · §23 근거 대장(외부 조사: 학술 77·크립토 실전 204행·미 거시/LLM 74(국장 조사는 aibrain 주식 폴더로 이관)). 계획 화면 5장은 단계 노드 모달 팝업+시각화로 재생성, 커맨더센터 `/plan` 세부 장 서빙 수리(control `c22a95b`). 측정 사다리 **M0 안**, M1 미도달.
- **가동**: `./ctl bot status` 09-16 02:2x KST 실측 — paper-shadow 봇 PID 19392 가동, kill_entries=0, 열린 포지션 4, manage 틱 2.6s 경고(slow manage tick). 브랜치 `feature/v2-rebuild`.
- **다음**: ① 외부 검수(GPT) 4묶음 반영 완료(D-8 플래그 계약·§18 상태 태그·§19 스키마 본체/봉투·§20 기본 행) → **대표님 최종 검수** → 확정 시 §0-3 개정 이력 기록 ② 확정 후 `PLAN.md` 개정(I-작업 재배치: 이벤트 파이프라인·LLM 분류기·D-8 다이얼) ③ 그 뒤 I01·I02 → I05 PB01 수직 경로 착수.
- **결정 대기**: `STRATEGY.md` §0-5 D-8~D-12(검수) · `PLAN.md` §3 OWN-A(스캘핑 2종 강등 시점) · OWN-B(폐기 6문서 이관) · X 쿠키 설정(`agent-reach configure twitter-cookies`, 조사 보강용).
