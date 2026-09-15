# STATUS — crypto 커서

> 한 화면. 지금·다음만. 열린 작업 = [PLAN.md](../../PLAN.md) · 완료 = [CHANGELOG.md](../../CHANGELOG.md) · 화면 = [docs/plan.html](../../docs/plan.html).
> 갱신 2026-09-15 11:35 KST (`date` 실측). **봇·데스크 상태는 이 문서가 아니라 `./ctl bot status` 실측으로 확인한다.**

- **현재**: 09-14 세대(RF0/RF1 코드 지도·도메인 재배치, S1′~S3 시나리오 정합 관리, I1~I4 라이브 레인 성능, D1~D3 데스크 무계산화, T1 트레이더 진단, U12b/U13/U15 구조 스탑·관리 수리) 착륙 후 **문서 공백 상태**였고, 2026-09-15 이 계획 3파일로 그 공백을 메웠다. 측정 사다리는 **M0(측정 신뢰) 안**이고 M1 미도달이다.
- **가동**: paper-shadow 봇 가동 중 — `logs/v3_runtime.log` 2026-09-15T02:12:16Z `scan[scan:254] symbols=5 health=[BTCUSDT=healthy …] opinions(cand=4 abstain=186) materialized=0`, 런타임 WAL mtime 11:12 KST. 섀도우 계좌 read-only 실측(09-15 02:13:23Z): seed 10,000 → equity **8,884.82 = −11.15%**, 수수료 729.49(실현 가격손실의 1.88배). 브랜치 `feature/v2-rebuild` 가 `main` 보다 **250 커밋 앞**. ⚠️ 라이브에서 `SourceWriteQueueTimeout … this receipt has no second copy` 재발(02:12 에 1초 7회) — PERF-1.
- **다음**: ① 대표님 OK → OWN-1(목표 수치 SSOT 확정) ② PERF-1(I5) 우선순위 판정 ③ PIPE-4(S12 historical A/B 경제 판정) → PIPE-5(S13 관리)·PIPE-7(S15 사이징) ④ EVID-1~4 로 M0 닫기 → PIPE-6(S14 승격 증거) → PIPE-8(S18 M2~M4).
- **결정 대기**: `PLAN.md` §7 — OWN-1(목표 수치 SSOT: 일 +20%/월 +50% 지시 vs M3 = 일 기하평균 하한 10% vs 구 문서 "일 +10%"·"일일 +50%") · OWN-2(폐기 6문서 약 420KB 의 `docs/research/` 이관 여부) · OWN-3(PERF-1 을 09-14 우선순위 ①보다 먼저 볼지).
