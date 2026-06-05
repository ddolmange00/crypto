# Google Colab 매트릭스 백테스트 셋업 가이드

노트북 발열 없이 **무료**로 매트릭스를 돌립니다. Google 계정만 있으면 됩니다 (결제 정보 불필요).

---

## 1️⃣ Google Drive에 프로젝트 업로드 (첫 1회만)

### 방법 A: Drive 데스크탑 앱 (가장 편함)
1. [Google Drive 데스크탑](https://www.google.com/drive/download/) 설치
2. 설치 후 Mac 메뉴바 Drive 아이콘 → "Google Drive" 폴더가 Finder에 생김
3. **`CRYPTO_PROJECT` 폴더를 그대로 Drive 폴더 안으로 드래그**
4. 자동 sync 시작 (50~100MB, 5분 이내)
5. 폴더 sync 끝나면 [drive.google.com](https://drive.google.com) → MyDrive/CRYPTO_PROJECT 확인

### 방법 B: 웹 업로드
1. [drive.google.com](https://drive.google.com) 열기
2. "내 드라이브" 우클릭 → 폴더 업로드
3. `CRYPTO_PROJECT` 선택 → 업로드 시작
4. 시간 좀 걸림 (50~100MB)

---

## 2️⃣ Colab 노트북 열기

### Drive에서 직접
1. Drive → `CRYPTO_PROJECT/colab/CRYPTOBOT_matrix.ipynb` 더블클릭
2. "Google Colaboratory" 선택 (없으면 "연결할 앱 검색" → Colab 설치)
3. 노트북이 Colab에서 열림

### 직접 URL 입력
- [colab.research.google.com](https://colab.research.google.com) → "파일 → 노트북 열기" → Google Drive 탭 → `CRYPTOBOT_matrix.ipynb` 선택

---

## 3️⃣ 셀 순서대로 실행 (▶ 클릭)

노트북 안의 셀 1~5번을 순서대로 ▶ 클릭:

| # | 셀 | 시간 |
|---|---|---|
| 1 | Drive 마운트 (인증 팝업 한 번) | 30초 |
| 2 | 의존성 설치 + 경로 설정 | 30초 |
| 3 | pytest (선택, 무결성 확인) | 30초 |
| 4 | **매트릭스 백테스트** | 15분~3시간 (옵션별) |
| 5 | 결과 확인 + 다운로드 | 즉시 |

---

## 4️⃣ 매트릭스 옵션 선택

노트북 4번 셀에 3가지 권장 옵션 주석으로 있음:

| 옵션 | TF | 시간 | 추천 |
|---|---|---|---|
| 🥇 권장 1 | 1h/4h/1d | ~15분 | **첫 시도** |
| 🥈 권장 2 | 15m~1d | 30분~1시간 | 단타 포함 검증 |
| 🥉 풀 매트릭스 | 5m~1w | 약 3시간 | 완전 검증 |

원하는 옵션의 `!python3 ...` 줄 앞 `#`을 제거하고, 안 쓸 옵션은 `#` 추가.

---

## 5️⃣ 결과 확인

매트릭스가 끝나면:

```
=== TF별 단타 챔피언 ===
  15m → TREND_HUNTER (P&L +XX% / Sharpe XX)
   1h → TREND_HUNTER (P&L +93% / Sharpe 2.05)
   ...

=== TF별 스윙 챔피언 ===
   4h → ...
   1d → ...
   1w → ...
```

JSON 파일은 자동으로 Drive `CRYPTO_PROJECT/reports/matrix_BTCUSDT_<날짜>.json`에 저장됨.

**노트북에서도 즉시 확인 가능** (Drive 데스크탑 앱 sync 덕분).

---

## ⚠️ 주의

- **Colab 무료 세션 12시간 한도** — 풀 매트릭스도 3시간이라 충분
- **유휴 90분 타임아웃** — 매트릭스 돌리는 동안 Colab 탭 열어두기
- **인터넷 끊겨도 OK** — Colab 서버에서 돌아가므로 노트북 잠시 꺼도 매트릭스 계속됨
- **결과는 Drive에 자동 저장** — 세션 끊겨도 결과 보존

---

## 🔧 트러블슈팅

**Q. `ModuleNotFoundError: No module named 'engine'`**
A. 2번 셀(경로 설정) 다시 실행.

**Q. `FileNotFoundError: data/backtest_cache/...`**
A. 첫 실행이면 Binance에서 자동 다운로드. 1m/5m 큰 데이터는 rate limit 가능 → 본인 노트북에서 먼저 받아 Drive sync 권장.

**Q. Drive 마운트 실패**
A. 1번 셀 다시 실행. 인증 팝업에서 본인 Google 계정 선택.

**Q. "Cannot allocate memory" 에러**
A. Colab Free는 RAM 12GB. 5m 5년 매트릭스가 가장 무거움 → 15m 이상만 돌리거나 Colab Pro 검토.

**Q. 결과가 노트북에서 안 보임**
A. Drive 데스크탑 앱 sync 대기 (보통 1~2분). 또는 Colab 5번 셀의 `files.download()`로 직접 받기.

---

## 🚀 장기 워크플로우

매트릭스를 자주 돌릴 거라면:

1. 봇 코드 수정은 본인 노트북에서
2. 수정 후 Drive 폴더 자동 sync (데스크탑 앱 덕분)
3. Colab 탭에서 4번 셀 재실행
4. 결과 다시 확인

**한 번 셋업해두면 영구히 노트북 발열 없이 매트릭스 검증 가능합니다.**
