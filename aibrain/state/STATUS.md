# STATUS — crypto 커서

> 한 화면. 지금·다음만. 목표 정본 = [STRATEGY.md](../../STRATEGY.md)(v3.1 시나리오 우선) · 열린 작업 = [PLAN.md](../../PLAN.md) · 세부 = [plan/scenario_first_v3.md](../../plan/scenario_first_v3.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/cryptoplan.html](../../docs/cryptoplan.html).
> 갱신 2026-09-25 02:49 KST(`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: **진행률 0% — 10% 눈금 15/18 green**(남은 것 C10-13 회귀 · C10-16 레거시: LG2 `runtime.sqlite3`는 데스크가 파일을 잡고 있어 정지 창 필요, LG3·LG5 남음 · C10-18 정비 자동 실행) · **20% 눈금 C20-01~13 green**(H1 레이크 14 시리즈 · verify 2회 PASS seal 동일 · holdout · 봉·PIT · coverage · FX-0918-A · Kraken 교차검증 · 카탈로그 · Arm A 봉인 보관본 COLD 125개 sha256 일치) — 대표님 OK 대기. 결과 = `pipeline/results/session_20260925_v3_20pct_slice3.md`. 실시간 화면 = `http://127.0.0.1:5180/desk_v3_mockup.html`.
- **가동**: **봇 정지 — 섀도우 완전 구현 전까지 켜지 않는다**(대표님 2026-09-25). 2026-09-25 00:42 KST `./ctl bot status` 실측: 미가동 · kill 래치 ON epoch 103 · 열린 포지션 0 · 자동매매 의사 OFF(`data/auto_trade_runtime/autotrade_enabled` 없음 → 데스크·keepalive 자동 기동 불가) · 예약 작업은 `\crypto\crypto-v3-maintain-once` 1개(봇 기동 없음). Arm A 라이브는 영구 정지(D-36).
- **다음**: 30% 둘째 묶음 — `collect_members`(카드별 생산자·lookback) · GAPPED 봉 국소화 · C30-04 오라클(원본 1d·1w·1M 공개 GET 소량) · C30-05 Python parity · C30-06 revision 재생 · C30-07 perf · C30-08 밀도 · C30-09 FX-0918-A 03:00. 병행 대기: LG2 `runtime.sqlite3`(데스크 정지 창) · LG3 · LG5 · C10-18(예약 정비 05:07). 30% 첫 묶음 = C30-01~03·10·11 green(`pipeline/results/session_20260925_v3_30pct_slice1.md`).
- **결정 대기**: 없음 — 2026-09-24 대표님 "결정사항중에서 필요한거는 다 승인"으로 OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M·N 기록(`PLAN.md` §3). OWN-N = 다시 봉인할 수 없는 보관 job은 운영자 명령으로 종결 기록, 파일 삭제 없음.
