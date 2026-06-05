# IMP-023 — analysis_score 엔진 간 경쟁 공정화

> Phase: 3 | 임팩트: 🟠 High | 상태: 💡 대기

---

## 문제

현재 구조: 같은 봉에서 복수 신호 → `analysis_score` 최고값 1개만 진입.
TrendPullback이 대부분 높은 점수를 가져가서 Elliott를 억압한 사례 확인.

TRIPLE_CROWN 프리셋에서는 TrendPullback이 제거돼서 당장은 문제 없음.
그러나 향후 새 엔진 추가 시 동일 문제 재발 가능성 있음.

---

## 방향 A: 엔진별 점수 정규화

각 엔진 내에서 점수를 0~100으로 정규화.
엔진 간 절대값 비교가 아닌 "각 엔진 내 최고 신호" 기준으로 경쟁.

```python
# 현재: raw score 비교
scores = [(engine, signal.analysis_score) for engine, signal in candidates]

# 변경: 엔진별 정규화
normalized = [(engine, signal.analysis_score / engine.max_possible_score)
              for engine, signal in candidates]
```

---

## 방향 B: 동점 시 랜덤 선택 (다양성 확보)

점수 차이가 5점 이하면 랜덤 선택.
특정 엔진의 독점 방지.

---

## 방향 C: 멀티 신호 발화 허용 (가장 근본적)

봉당 1개 제한 제거 → 복수 엔진 동시 발화.
단, 리스크 게이트에서 max_open_positions로 최종 제어.

구현 복잡도: 높음 (포지션 관리 로직 전면 수정 필요)

---

## 권장 방향

Phase 3에서 방향 A 먼저 시도.
백테스트로 기준선 대비 PF 변화 측정 후 C 검토.

---

## 선행 작업

- Phase 2 전체 완료 후 → 현재 점수 체계 분석
- 각 엔진의 `analysis_score` 분포 히스토그램 확인
