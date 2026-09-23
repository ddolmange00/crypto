# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-23 18:01 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **v3.1 설계 확정안 정본 반영 — 진행률 0%(설계 동결 시작점), 대표님 최종 OK 대기.** 검수 7렌즈 finding 147건(accepted 146·disputed 1, S0 0·S1 34) → 시나리오 3안 심사(contract 뼈대) → 비평 gap 21 → 부록 S-01~S-19 해소 → `STRATEGY.md`(§0·§3~§6·§8~§15·§20·§22·§23)·`ARCHITECTURE.md`(저장 계약표·자동 압축 보관·워터마크·86GB 감축 LG1~LG7)·`PLAN.md`(§1 진행률 10행)·`plan/scenario_first_v3.md`(체크포인트·ID 상세·§6 UI 기능명세서) 반영. 근거 = `docs/research/2026-09-23-scenario-first-v3/06~13`. 코드 착수 전.
- **가동**: **봇 정지**(2026-09-23 14:24:01 KST, `./ctl bot status` 미가동·자동매매 토글 OFF·kill 래치 ON epoch 103·포지션 0). 07:49·13:15 재가동 원인(데스크 자동기동이 `ctl bot start`로 토글을 ON으로 덮어씀)은 `b70d00fa`로 제거. Arm A 라이브는 영구 정지(D-36). 브랜치 `backtest-v2-5s-checkpoint`(미커밋 `storage/scenario_store.py`·`target_playbooks_v1/integration/timeframes.py` = 다른 세션, 손대지 않음).
- **다음**: 대표님 OK → 10% 체크포인트(I20 봉인·I20-b 저장 계약·I20-d 레거시 86GB 감축·I20-f 기간 경과 자동 압축 보관·I20-c 도구체인·I21-a holdout 잠금) → 20% 레이크·domain → … → 100% 인수.
- **결정 대기**: `PLAN.md` §3 — OWN-E(D08 OK) · OWN-G(COLD 보관 매체) · OWN-H(D08-b 생성기 수정) · OWN-I/J(레거시·C:/pt·.git 삭제·이동 단계별 승인) · OWN-F(설치·의존) · OWN-L(예약 작업) · OWN-M(LAB prereg v2).
