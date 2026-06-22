
### 2026-06-23 (Stage1 R8 — multi_tf shadow base_sig style 일관성)
- 조사: shadow_preset_runtime.select_shadow_signal 의 base_sig=max(contributing, key=analysis_score) →
  boosted 신호가 최고 score 기여신호 trade_style 결정론적 상속. §7 S3 "우연적 style"=실제 score-deterministic
  (순서무관)+shadow ledger-only → 갭 아님. 회귀-lock 테스트 추가(style 상속+순서무관). 코드 변경 0.
