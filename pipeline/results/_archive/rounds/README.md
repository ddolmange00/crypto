# pipeline/rounds/ — 라운드별 작업 기록

각 라운드(R1, R2, ...)별로 서브폴더를 생성합니다.

## 폴더 구조 (라운드당)
```
RN/
├── brief.md          ← 코더에게 전달한 브리핑 원문
├── coder.json        ← 코더 완료 보고
├── qa.json           ← QA 검증 결과
├── backtester.json   ← 백테스터 결과 (해당 시)
└── baseline.md       ← 백테스트 기준선 보고서 (해당 시)
```

## 현황
| 라운드 | 내용 | 상태 |
|---|---|---|
| R1 | C-01 PnL + C-02 DST + C-04 prune + H-04 Wyckoff | ✅ 완료 |
| R2 | C-03 ADX None + IR-P0-2 confluence + IR-P0-3 SHORT state + H-01 + H-05 | ⏳ 대기 |
