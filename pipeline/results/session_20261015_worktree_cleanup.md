# 세션 결과 — worktree·미커밋 전부 정리 (2026-10-15)

## 목표

- 정민님 지시(10-15 00시대): "워크트리랑 미커밋 된 거 전부 커밋하거나 정리해. 너가 내용 파악해서 반영할 만한 것들 커밋하고 아니면 그냥 버리자. 필요한 거는 승인할게."
- 범위: 본 트리 미커밋(추적 수정 10 · 미추적 114항목), worktree 10개, 로컬 브랜치 35개. 판단 기준 = 내용을 열어 보고 ① 지금 계약과 맞는 작업 ② 문서·명세가 인용하는 기록·근거는 커밋, ③ 대체된 작업·재생성 가능한 산출물은 버림(되돌림용 백업은 남김).
- 하지 않은 것: 컴파일·빌드·시험·재생·봇/상주 조작(정민님 10-14 지시대로 stockbot 마무리 뒤). 푸시 없음.

## 결과

- 본 트리 `git status` = 비어 있음. `git worktree list` = 본 트리 + `C:/pt/wt_hier`(컴파일 끝까지 유지, 승인).
- 로컬 브랜치 35 → 3(`backtest-v2-5s-checkpoint` · `main` · `v3/v61-pipeline`). 원격(origin) 브랜치는 건드리지 않았다.
- 새 커밋 8개(`8efd9381`~`c111cf45`, 병합 1 포함) + 병합으로 들어온 `4ec3e04a`. 로컬 `main`·wt_hier도 같은 커밋으로 빨리 감기(푸시 안 함).
- C: 여유 공간 실측: 정리 전 46GB(df -h 반올림) → worktree·산출물 정리 뒤 53.4GB(56,017,152KB, 약 7.4GB) → .git 정리·Kraken 이동 뒤 71.1GB(74,575,516KB). 중간에 다른 세션 작업으로 약 13GB가 따로 늘어 있었으므로(53.4 → 67.0GB, gc 전 실측) 이번 정리 몫은 worktree·산출물 약 7.4GB + .git 약 4.1GB + Kraken 7.9GB(Drive 업로드 뒤 캐시 해제 시 확정)이다.

## 커밋한 것

| 커밋 | 내용 | 판단 근거 |
|---|---|---|
| `8efd9381` | `.gitignore`: `pipeline/scratch/` · `pipeline/results/**/*.stderr.txt` · research/lab 산출물(zip·target·cache·study/results·results/*) / `.gitattributes`: LAB 원장·동결 결과 `-text` | 09-23 `12_data_bloat_rootcause.md` ③ 재포획 방지안 그대로. 인용된 근거만 -f로 추적 |
| `364365b9` | 데스크 "관찰 차트 = 엔진 지도"(10-12~13 데스크 세션 미커밋 8파일) | 정민님 10-12 "데스크 = 엔진" 지시의 구현. 쓰는 readmodel 열(map.v1 27~35·orders·cardbook)이 본 트리 스키마에 모두 있음, `node --check` 5파일 통과. 시험·빌드는 안 함 |
| `6280c4dd` | 미커밋 세션 기록 72파일: 09-16 LAB·R0·Kraken 15건, 10-07~10-13 세션 문서·그림, `session_20261010_recovery_apply.md` 덧붙임분, `GPTfeedback/` 원문 2건, 추세 히스테리시스 측정 스크립트, 마스터 명세 §32 합침, `pipeline/scratch/20261008_framework_repair/` 근거 12개 | 기록은 남긴다. GPTfeedback는 STRATEGY.md:1355가 줄 번호로 인용, scratch 근거 12개는 `session_20261008_framework_recovery.md`가 경로로 인용 |
| `f603b9b6` · `897c6143` · `c111cf45` | LAB(09-16~18) 연구 코드·문서·알파 원장 2종, CE1 동결 결과 2건(소스 스냅샷·재현 스크립트), `compact_A_BTC_5Y_final`, data 패키지 모듈·C1 골든·동결 15분봉 입력 | v3가 쓰지 않는 연구지만 09-16 기록·v3 설계 05 문서·AGENTS §11(LAB C-E1)이 근거로 인용. 원장·동결 입력은 manifest sha256과 맞도록 바이트 보존. 전역 `data/` 무시 규칙에 가려 빠진 파일 2차례 보충 |
| `98405c14` | GPT 피드백 BT01 실험 명세 원문 | 05 문서 인용 |
| `85af5c84` | LAB Kraken 재표본 수정 `4ec3e04a` 병합(09-16, 본 트리에 없던 커밋) | LAB 코드를 남기기로 해 짝인 데이터 수정도 합침. Kraken 무결성 시험은 안 돌림(시험 단계) |

## 버린 것 (되돌림용 백업 = `data/backups/cleanup_20261015/`, README에 목록·복원법, 만료 2026-11-15, 12MB)

| 대상 | 내용 | 이유 |
|---|---|---|
| worktree `wt_i43f`·`wt_i43f2` | 10-05 I43 F 작업 중 사본 | `02ba37c1`로 본선에 들어감(대표 심볼·세션 문서 2건 확인) |
| worktree `wt_ladder`·`wt_m15` | 깨끗함 | 커밋 전부 본선 포함 |
| worktree `wt_live_ui_polish`·`wt_ui_current_polish`·`wt_ui_vnext` | 09-17~22 Codex 데스크·vnext 시안·스크린샷 | 데스크 v8로 대체. gpt/* 커밋은 origin에 있음 |
| `crypto-baseline-ab` | 09-21 Arm A replay A/B 수정 | v3로 대체 |
| `crypto-scenario-v1` | 09-22 GPT scenario-intelligence(관문형) 모듈·문서 + data/ 6.4GB 재생 산출물 | 09-23 시나리오 우선 v3 확정으로 기각된 방식. 산출물은 백업 안 함 |
| 로컬 브랜치 32개 | 본 트리에 포함된 27개(v3/* 5 · worktree-agent-* 15 · feature/* 4 · data/kraken-ingest · gpt/ui-vnext-motion · EVdesign) + 본 트리에 포함됐지만 origin과 달라 강제 삭제한 2개(feature/v2-rebuild · wip/b-breakout-role-contract, origin에 남음) + gpt/* 2(origin에 있음) + `claude/bold-hertz-b3d503`(bundle 백업) | 내용 손실 없음 |
| `timeframes.py` 09-29 수정 | LAB 집계 방식 변경, 목적 기록 없음 | 동결 LAB 결과와 어긋남(patch 백업) |
| `pipeline/scratch/` 무시 항목 203개(근거 12개 제외, 약 0.44GB) · `child_03.stderr.txt` 102MB | 시험 임시 폴더(10-05~10-12), 같은 예외 12만 회 반복 로그 | 작업 세션이 지우려다 자동 승인에 막혔던 임시물(세션 기록에 명시) |
| research/lab `cache/`·`study/results/`·벤치 결과·`universe_native/target`·`lab.zip` | 재생성 가능한 캐시·벤치(약 0.4GB) | 12_data_bloat 판정 CACHE. lab.zip은 백업 폴더로 옮김 |

## 손대지 않은 것

- 실행 중 프로세스: 데스크 `crypto-surface.exe`(debug) · `crypto_book_relay.py` 2개(2중 실행은 배포 때 정리, 프로세스 조작은 승인 사항).
- origin 원격 브랜치, `C:/pt/target_wt`(33GB, wt_hier 경로에 묶인 증분 빌드 캐시), `C:/pt`의 다른 임시 폴더(stockbot과 공유, 이번 범위 밖), `G:\내 드라이브\crypto_coldrchive`(09-25 기존 보관물).
- 승인 3건은 아래 「승인 결과와 처리」.

## 승인 결과와 처리 (정민님 10-15 00:5x 답)

1. **wt_hier = 컴파일 끝까지 유지**(권고안 승인). 본 트리와 같은 커밋(`b7a718f7` 이후 빨리 감기), 미커밋 0. `C:/pt/target_wt` 33GB 증분 빌드 캐시를 컴파일·시험·재생 단계에서 재사용하고, 그 단계가 끝나면 worktree와 캐시를 함께 지운다.
2. **Kraken_OHLCVT.zip = 클라우드 콜드 보관**(정민님 선택: `G:\내 드라이브\crypto_cold\`). 원본 SHA256 `e6ab4a3d…cabb758d` = 추적 manifest(`research/lab/strategy_campaign_bt/data/kraken/manifest.json` `archive_sha256`)와 일치 → 복사(19초) → 사본 SHA256 대조 일치 → 로컬 삭제. 옆에 `Kraken_OHLCVT.zip.README.txt`(해시·출처·복원법). Google Drive 업로드는 백그라운드로 진행되고, 끝날 때까지 Drive 캐시가 C:에 남는다. LAB Kraken 무결성 시험은 이 파일을 `research/lab/Kraken_OHLCVT.zip`으로 되돌려 놓아야 돈다.
3. **.git 정리 실행**(권고안 승인): Codex turn-diff 체크포인트 ref 1개 삭제 → `git gc --prune=now`(압축 스레드 1·창 메모리 128MB, 3초). `.git` 4.2GB → 54MB(pack 3.86GiB → 51.5MiB, 임시 객체 320MB 정리). `git fsck --connectivity-only` 이상 없음, 백업 bundle 검증 통과, wt_hier 정상.

## 실행한 확인

- `git status --short` 0줄, `git worktree list` 2개, 브랜치 3개.
- 데스크 변경 `node --check` 5파일 통과(시험·빌드 아님).
- 백업 bundle `git bundle verify` 통과. 동결 입력 sha256(BTCUSDT_15m.csv)이 manifest와 일치.
- 시험·빌드·재생 실행 없음.
