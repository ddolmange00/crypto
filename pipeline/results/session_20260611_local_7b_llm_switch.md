# 세션 결과 — LLM 레이어 로컬 7B 전환 (2026-06-11, 주인님 결정 B)

## 문제 진단 (검증됨 — 추측 아님)

봇 재기동마다 `gemini 429(quota) → 키 회전 → 전 키 소진 → ollama fallback(qwen2.5:3b)` 반복.
- **키 직접 호출 검증**(curl generateContent): 키 **정상**(ephemeral-토큰 가설은 틀림 — 찔러보고 폐기).
- 실제 에러 = **429 `GenerateRequestsPerDayPerProjectPerModel-FreeTier`, quotaValue=`20`**.
- 즉 **무료티어 = 모델·프로젝트당 하루 20요청**. 키 5개 ≈ 100/일 ≪ 봇 수요(scenario 48/일 + 관리 per-tick + realtime per-candidate = 수백/일) → 구조적 초과.
- 주인님 직관("무료티어 한계") 정확. 403은 단발(부차).

## 결정: 로컬 7B 전환 (AskUserQuestion B)

근거: (1) 무료티어 캡은 키 추가로 못 넘음(유료 전까지). (2) 16GB RAM에 capable 7B 모델 유휴(폴백은 약한 3b=audit malformed 원인). (3) 봇의 ollama 경로는 `format=json` 강제(llm_client.py:281)라 구조 보장. (4) 결정론 코어(시그널·게이트·리스크·청산=S등급)는 LLM 무관 가동.

### 모델 실측 (추정 금지)
- `qwen2.5-coder:7b`: 관리 프롬프트 JSON 유효, latency 7.6s(단독).
- `qwen2.5:7b`: scenario 실런타임 valid(`TREND_DOWN conf=0.70`), latency 20.4s(콜드스타트 포함, 30분 주기·async라 무방).

### 적용 (.env, gitignore라 로컬만)
과거 IMP-371/372가 "로컬 3b 포화"로 gemini 오프로딩했던 점 고려 → **빈도별 분리 배치**:
| 역할 | 빈도 | provider/model |
|---|---|---|
| SCENARIO | 30분(저) | ollama **qwen2.5:7b** |
| POSITION_MANAGER | per-position async(저) | ollama **qwen2.5:7b** |
| REALTIME_A(진입확신) | 후보·스캔마다(고) | ollama **qwen2.5:3b**(유지 — 7b 느려 포화 위험, 결정론 폴백 커버) |
| REALTIME_B / UNIVERSE | — | qwen2.5:3b |

2모델 상주(7b 4.7GB + 3b 1.9GB ≈ 7GB) → 16GB 적합. gemini 키 5개 유지(유료 전환 대비).

## 검증 (라이브)
- 새 봇 PID 79936(00:58:18 기동, `load_dotenv override=True`로 새 .env 반영).
- 기동 후 **gemini 호출 0건**(이전엔 매 사이클 429 폭주).
- scenario `model=qwen2.5:7b` 유효 출력, qwen2.5:7b GPU 100% 상주(keep_alive 30m).
- 결정론 코어·sanitize·risk·kill 파이프라인 불변.

## 의미
- AI Native 관리 레이어가 **무료·무쿼터로 functional 복구** → R5(학습 폐회로)·decision-feedback 효과를 실제 관측 가능(그동안 LLM ~100% 다운으로 dormant).
- 유료 Gemini는 이제 **선결조건이 아니라 향후 업그레이드 옵션**(R5 안정화 후 provider=gemini 복귀).

## 롤백
.env provider 줄 gemini 로, 7b→3b, 봇 재시작. gemini 키는 그대로라 즉시 복귀 가능.

## 후속(관측)
- 7b scenario latency(20s 콜드 → warm 시 단축) 모니터. 과하면 num_predict 축소 or scenario만 더 가벼운 모델.
- POSITION_MANAGER 7b는 포지션 열릴 때 첫 관측(현재 0 포지션). missing-key 재발 여부 확인(병합된 compact 키계약 수정 + 7b 결합 효과).
