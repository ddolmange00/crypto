# 기본 모델 독립 검수

검수자: Ampere (`01a08e2e-e79c-73f0-b761-a54e83ecdfe6`), 기본 상속 모델. Sol/Terra 또는 모델 계열 독립 검수로 표시하지 않는다. 읽기 전용으로 신규 테스트와 실제 production 계약을 대조했고, 수정·테스트·리플레이·네트워크·운영 DB 조회는 수행하지 않았다.

초기 판정: 확정 소스 버그 없음. 직접 만든 통계 샘플 없이 실제 승인 → collector 성숙 → 공통 SQLite 재개방 → 실제 비용·최종 Risk → maker → 부분/전체 체결 경로를 사용한다. 독립 execution fixture·공통 측정 저장소·synthetic MODEL 범위에 모순 없음.

| 발견 | disposition | 반영 |
|---|---|---|
| 부모 보호수량/세대 키만 확인해 실제 STOP 가격·수량·NEW 및 이전 STOP CANCELED 검증이 약함 | accepted — assertion 보강 | 현재 STOP fact의 kind/quantity/승인 stop 가격, child NEW/동일 tick, 이전 child CANCELED/동일 tick 검증 추가 |
| 완료 revision 저장 전 cutoff만 조회해 저장 후 과거 조회의 미래정보 차단 검증이 약함 | accepted — assertion 보강 | 완료 저장을 deadline+1s로 늦추고, 저장 후 과거 deadline 조회에서 현재 root가 sample로 보이지 않고 missing 멤버로 남는지 확인 |

추가로 실제 maker liquidity_role와 두 delta fill의 합도 검사한다. 보강 후 `node02`는 1 passed이며 명령/JUnit/log/해시는 같은 이름의 파일에 보존했다. 관련 회귀와 검수 재확인 결과는 `results.md`가 소유한다.

재검수 완료: 기존 두 지적 모두 해소. 완료 commit 후 과거 cutoff 제외, 실제 maker 역할·건수·합계, 실제 STOP NEW/조건/동일 tick 및 이전 STOP CANCELED/동일 tick을 읽어 확인했다. 추가 확정 결함이나 중요한 assertion 공백 없음. 재검수도 별도 실행·수정 없이 수행했다.
