# Session Result — 데이터 레이어 캠페인 D-2 + E 완료 (2026-06-28)

> 봇 OFF 전제. SSOT = `pipeline/board/superseded/DATA_LAYER_AUDIT_REDESIGN.md`. tar 백업 `~/CRYPTO_data_archive_d2_20260628_044020.tar.gz`(40M, pre-D-2 v1 entry_decisions 원본 포함=복구가능).

## 요약
"데이터가 제일 중요"(대표님) 캠페인의 마지막 두 단계 **D-2(폴더 재분류) + E(양식 슬림화)** 완료 → 캠페인 A~E 전부 종료. 매매 런타임 안전 불변(2-lens REFUTE S0/S1=0).

## D-2 폴더 재분류 (완전판, 대표님 택) — 5커밋
`0e1d4e3`·`62ea6a0`·`853c790`·`884cf79`·`533b6c2`
- data/ 평면 → `data/{ledger,learning,observe,state}` 기능별 재분류. dashboard/healthcheck=data/ 유지(외부 결합: STOCKBOT_V3 `dashboard/app.py:35` read·crontab write).
- **발견**: D-1b 기록보다 범위 큼 — settings 필드 없는 straggler 12종 추가(mistake_ledger·weapon_weights·engine_params 등).
- straggler 12 + deferred-set 소비자(data_rollup §6 `_src` 프로덕션=settings/테스트=flat 격리, critical_data_backup, scripts ~43) 수렴 + observe writer 3 + double-nest 교정 + 물리 mv 30파일 + 테스트 fixture 4.
- 2-lens REFUTE 적발: Commit2가 scripts 6개만 수렴 → C4로 ~43 보완(build_eligibility_map 생산자↔소비자 split-brain 해소).

## E entry_decisions 슬림화 (분석-무손실 키-단축) — 5커밋
`dbc953e`(codec)·`35b7923`(소비자 decode)·`b8fc31b`(writer 인코딩)·마이그레이션·`7426243`(하더닝)
- **측정**: 레코드 ~5.6KB의 89%=context(186피처), 그 중 키이름이 69%(값 31%). **<2KB는 무손실 불가**(피처 값 1.4KB 바닥). → 대표님 택 = **분석-무손실 40%**.
- `entry_decision_codec.py`: context 키→base36 코드(186 append-only 스냅샷), float 6sig, None drop, top-level/bases 무변경, cs=2 마커, v1 passthrough. encode/decode/iter_entry_decisions.
- writer(engine_profile.log_entry_decision) 인코딩 + 소비자 23 decode(엔진 dashboard 1; scripts 22; attribution/weekly/data_rollup=top-level만이라 무영향) + 기존 57541 마이그레이션(**336MB→193MB**, 라인수 일치, spot-decode 정확).
- 신규 레코드 ~435B~2.5KB(기존 5.6KB).

## 검수 (2-lens REFUTE, Codex 일몰 대체)
- D-2·E 각 researcher+safety 적대 2렌즈. **S0/S1=0** 전건: kill_switch(data/state 배선)·conftest 격리(.name 매칭)·broker dead-fallback·data_rollup 17필드·lookahead·context reader 누락·무결성 전부 clean.
- E S2 하더닝 반영: APPEND-ONLY 골든핀 테스트(prefix sha256 — 재정렬 silent 오독 차단)·decode 버전 decoupling(write 상수 분리)·"무손실"→"분석-무손실" 정직 정정.

## 검증
- pytest 5686 EXIT0(각 커밋). main.py --health ok:true(ledger 경로). codec end-to-end 무손실. 마이그레이션 라인수 일치·dashboard observe_panel 정상 decode(n=800).

## 잔여(추적, Stage-2/out-of-scope)
- price_divergence_events(매핑외 straggler)·session_report/viz/diagnostics(비매매 파일)·빈 data/cache·broker dead-fallback 리터럴.
- schema 버전 필드 확장·trade_journal→cycle_events 개명·동적 TP1/TP2 = Stage-2.
- (defer) raw-read 학습 소비자(attribution/weekly/data_rollup) future context 접근 방지 회귀가드.
