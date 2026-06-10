# 세션 결과 — R2 D3 rvol_tod enforce 평가 + (가) 관리액션 관측 (2026-06-11)

## (나) R2 1순위 — D3 rvol_tod enforce 평가

### 구조 (실코드 확인)
- `rvol_tod_provider.gate_volume_baseline`: observe=avg20 baseline 유지+불일치 로깅, enforce=tod baseline로 전환. 소비자=3개 브레이크아웃 신호(DonchianVolumeBreakout·SessionRangeBreakout·VolatilityContraction)의 거래량 게이트 분모.
- env: `CRYPTO_RVOL_TOD_ENABLED=1`(observe 가동), `CRYPTO_RVOL_TOD_ENFORCE`(주석, 미설정).

### 관측 데이터 특성화 (신규 `scripts/analyze_rvol_tod_observe.py`, 6개 로그 12,769 이벤트)
- **tod baseline 성숙**: 표본<30 = 0건(전부 ≥30, 신뢰가능).
- tod/avg20 평균비 ≈0.99(총량 유사, **타이밍 이동**이 본질).
- 불일치 방향: **tod STRICTER 38%**(avg20이 통과시킨 약한 돌파 차단) / **tod LOOSER 61%**(avg20이 막은 진짜 돌파 허용).
- **시각 패턴이 AB-0027 4.6x 시즌성 thesis 정확히 확증**:
  - h13(US장 개장): stricter 1175 vs looser 41 / h14: 588 vs 0 — 고볼륨 시간대 문턱 상향(한산대-보정 avg20의 가짜돌파 통과 차단).
  - h16=looser 758, h17=965, h20=741, h21=642 — post-US/아시아저녁 한산대에 avg20이 막은 정상 돌파 허용.

### enforce 판정: **구조적으로 강하나 outcome 검증 불가 → 단독 flip 보류**
- ✅ 구조 근거: AB-0027 실측 4.6x 시즌성 + 위 특성화(불일치가 정확히 예측 시간대에 집중) = avg20은 측정상 편향된 baseline, tod가 정합.
- ❌ outcome 근거 부재: 3개 게이트 엔진의 **paper 체결 희박**(trade_log: Donchian 25·SessionRange 8, 대부분 binance_virtual 오염; VolatilityContraction 0). paper-clean net-R cohort n≥30 도달 불가 → ACTIVATION 게이트("would-block이 실제 −EV") 미충족.
- ⚠️ gate 변경 = codex_quant 필요(§3), **Codex 다운(9:26 reset)**.

**권고**: D3 enforce 는 (1) Codex 복구 후 `/codex-quant` 1회 + (2) 주인님이 "구조적-정합 교정(avg20 편향 수정)"으로 outcome-data 없이 승인, 둘 다 충족 시 flip. flip 시 효과=3엔진 거래량 게이트 타이밍 보정(net 빈도 ≈동일, US장 엄격·한산대 완화). 부수효과: 체결↑로 broader enforce 데이터 병목 일부 완화. 리스크 bounded(1개 게이트, SL/TP 불변). 단독 강행은 게이트 규율 위반이라 미실행.

## (가) 병렬 관측 — 7b 전환 후 관리액션 품질

- **missing_new_sl 해소 확인**: post-merge(≥06-10 13:38) 관리액션 14 nonHOLD 중 **missing_new_sl=0** (이전 audit 183/200). 병합된 compact 키계약 수정(3d0709c) 효과. 최근 TIGHTEN_SL 23:52·00:42 exec=True(reject 없음).
- 7b(00:58 전환) 이후 **새 관리액션 0**(현재 paper 포지션 0). 7b 관리 품질 최종확인=다음 포지션 대기. 단 missing_new_sl 구조결함은 merge로 이미 해소돼 7b는 그 위에서 동작.

## 산출물
- `scripts/analyze_rvol_tod_observe.py` (재현 가능 분석, read-only, `--json` 지원). 향후 데이터 누적 시 재실행으로 enforce 결정 갱신.

## 다음
- Codex 복구 후: D3 `/codex-quant` + 주인님 승인 → enforce flip 후보 1순위.
- (가): 포지션 열리면 7b TIGHTEN_SL/관리 exec 품질·new_sl 유효성 관측.
- 대안 R2: 표본 풍부한 exit-gate(전 청산 적용, paper 156) cohort 재점검 — 단 cohort×engine n≥30 여부 `analyze_mfe_path.py`로 확인 필요.
