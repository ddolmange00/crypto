# 2026-10-12 데스크 종합 패널 — 예측력 조사 반영 · 엔진 추세 사실 readmodel 투영 (crypto-9f)

정민님 지시(같은 날 2차): "조사결과도 반영시켜 그리고 스키마 러스트쪽 변경까지 진행". 앞 작업 = `session_20261012_desk_chart_panes.md`(차트 칸 분리·패널 1차 정리). 조사 원문 = `session_20261012_signal_predictiveness.md`(§3·§4·§7), 추세 로직 점검 = `session_20261012_trend_logic_review.md`.
**작업 트리 반영만.** 커밋·`ui/desk/dist` 빌드·surface/runtime 재기동은 하지 않았다 — 정민님 승인 대기(절차 §5). cargo는 crypto-8c가 열어 준 창에서만 돌렸다.

## 1. 조사 결과 반영(데스크 화면) — §7 권고 그대로
| 권고(§7) | 반영 |
|---|---|
| 종합 롱/숏 우세 라벨: 단일 평균 점수 중단 → ① 엔진 추세 사실 그대로 ② '포지셔닝(역발상, 미검증)' 칸 ③ 합산 라벨 없음 | 단기·중기·장기 점수·게이지·라벨·세 몫 표시 삭제(`composite()` 제거). 종합 = **엔진 추세 사실 · 포지셔닝 · 맥락** 세 칸. 브리핑 국면 칩도 엔진 추세·지도 편향·롱숏비로 바꿈 |
| 롱숏비 역발상 유지(0.6), 상위>개인 +0.5 보너스 제거 | 포지셔닝 칸, 보너스 없음, 판정 −2~+2를 "숏/롱 쪽 우위 가능"으로만 표시(미검증 명시). 사후 탐색 변형(임계 없는 롱숏비)은 조사 문서가 채택 근거 아님이라 하여 넣지 않음 |
| 펀딩: 표시 유지, 예측 가중 0, 단기·중기 이중 계산 제거 | 포지셔닝 칸에 한 번만 표시 |
| 4시간 모멘텀 삭제(표시하려면 "4h 급변 뒤 되돌림 경향(약함, 비용 이하)", 부호 뒤집어 쓰지 않음) | 맥락 칸 "4시간 변화": \|변화\| 1.5%↑면 "급등/급락 — 되돌림 경향(약함, 비용 이하)", 아니면 "급변 아님". 롱/숏 판정 없음 |
| 4H EMA20·50 가중 0(추세 상태 표시만), 일봉 EMA50·200 가중 0(장기 국면 표시만) | 맥락 칸 상태만 |
| 상대강도·공포탐욕·스테이블·달러·VIX 가중 0(맥락 표시만) | 맥락 칸 |
| 테이커 15분·가격×OI·강한 구간 삭제 | 종합에서 뺌(원값은 파생 칸·브리핑 사분면·차트에 그대로). 호가 잔량 불균형(측정 불가·원래 미연결)도 뺌 |
| 측정 불가(청산 군집·옵션 스큐/풋콜) | 맥락 칸에 값만, 해석 규칙에 "측정 불가" |
| health·maturity 예측 가중 안 함(상태 설명용) | 엔진 칸 캡션 "설명용 · 예측 가중 없음" + §4 실측(1H 방향 4h −0.027, 지도 편향 1d −0.042·3d −0.072 이 창/앞 구간 +, 건강도·성숙도 미검출) |

해석 규칙 대화상자 = 신호별 쓰임(포지셔닝/맥락/제외) · 표시 규칙 · 근거(문헌·관행) · **10-12 실측 IC**(§3·§4 수치 그대로) · 확인 사항. 행을 누르면 지금 값과 근거.

## 2. 엔진 추세 사실 readmodel 투영(Rust · 스키마)
엔진은 이미 레인(H1·H4)마다 마감 때 `TrendObservation`(방향·위치·건강도·성숙도·전환 위험·지도 편향·flow + available_at/valid_until)을 들고 있었고(`replay/driver/step.rs`), readmodel 투영에서만 빠져 있었다.

| 파일 | 변경 |
|---|---|
| `rust/crypto-domain/src/readmodel.rs` | `MAP` 열 끝에 15개 추가(순서 고정, append-only): `kind`(VIEW/TREND) · `direction` · `health` · `maturity` · `hazard` · `map_bias` · `map_bias_source` · `flow` · `near_major` · `room_up_atr_e8` · `room_down_atr_e8` · `available_at_us` · `valid_until_us` · `status` · `reason` |
| `rust/crypto-domain/schemas/readmodel/map.v1.json` | 같은 15개 속성(nullable). `$id`는 v1 유지 — 8→11열 추가 때의 선례와 같음 |
| `rust/crypto-surface/src/readmodel_reader.rs` | legacy prefix `("map", 11)` 추가 → 지금 :9113이 읽는 11열 세대와 새 26열 세대를 모두 읽는다(없는 속성 = null) |
| `rust/crypto-runtime/src/kernel/projection/trend.rs`(신규) | 레인마다 `TREND` 행 1개(key `{SYM}:{TF}:TREND`). 상태: 관측 없음 = MISSING(`NO_LANE_CLOSE_SINCE_START`), 마감했지만 맥락 없음(공백·거절·지도/가격 없음) = UNAVAILABLE, 있으면 READY, 다음 마감(valid_until)이 지나면 STALE(`LANE_CLOSE_OVERDUE`) — 지난 사실을 새것처럼 빌려주지 않는다. 값 = 엔진 enum 그대로(Debug: `Up`·`Weakening`… 기존 map 행 `phase`·`grade`와 같은 표기), 여유 = ATR 단위 e8 문자열(`stat_to_hash_e8`). 레인 TF 불일치·미래 관측은 투영 거부(기존 context 투영의 미래 출처 거부와 같은 원칙) |
| `rust/crypto-runtime/src/kernel/projection.rs` | 지도 없는 레인도 포함해 모든 레인의 TREND 행을 붙이고, 기존 view 행에 `kind:"VIEW"` |
| `rust/crypto-runtime/tests/kernel_projection.rs` | 실제 커널(레인 마감 전)에서 H1·H4 TREND 행 = MISSING |
| `rust/crypto-runtime/tests/kernel_core5_capital/whole_history.rs` | "모든 심볼에 실제 view" 검사가 TREND 행으로 거저 통과하지 않게 VIEW 행만 셈(시험은 무거워 실행 안 함) |
| `rust/crypto-surface/tests/readmodel.rs` | 11열 세대 → 새 속성 null로 읽힘, 12열 부분 업그레이드 거부 |
| `ui/desk/src/lib/readmodel.generated.ts` | 스키마에서 재생성(`generate-readmodel-types.mjs`) |
| `ui/desk/src/lib/data.js` | `engineTrend()`(TREND 행 → 화면 객체), `engineLevels()`는 VIEW만(kind 없는 옛 행 = VIEW) |
| `ui/desk/src/lib/desk.js` · `desk.css` · `shell.js` | §1 화면, 엔진 칸(1시간·4시간·지도 편향 D1→W1, 마감 시각·상태), 브리핑 칩, 해석 규칙 |
| `tests/v3/desk_projection.mjs` | TREND 행이 레벨에 섞이지 않고 필드·시각·상태가 그대로 오는지 |
| `ui/desk/SCREENS.md` | 10-12 절의 종합 패널·해석 규칙 설명을 최종 구조로 바꿈 |

결정 경로 영향 없음: 투영은 읽기 전용이고 `replay/kernel_identity.rs`는 projection을 참조하지 않는다 → 결정 해시·체크포인트·genesis 변화 없음. 레인 추세 관측은 체크포인트에 이미 들어 있다(`replay/driver/book_snapshot.rs` TrendSnapshot).

## 3. 시험·확인
cargo = crypto-8c 승인 창(test profile, `CARGO_BUILD_JOBS=2`, BelowNormal, 한 번에 하나, 매번 다른 cargo 확인, 여유 메모리 8.4~9.1GB). 라이브 :9113 surface가 `rust/target/debug/crypto-surface.exe`를 실행 중이라 메인 target에서 `-p crypto-surface` 시험 빌드는 Windows 파일 잠금으로 실패했다(라이브 무영향) → 이후는 별도 target `C:/pt/target_9f`.
- `-p crypto-domain`: 시험 바이너리 11개 모두 통과
- `-p crypto-surface --test readmodel`: 6/6
- `-p crypto-runtime --lib kernel::projection::trend`: 3/3(READY 필드·시각, STALE·UNAVAILABLE·MISSING, TF 불일치·미래 거부, 도메인 계약 `validate` 통과)
- `-p crypto-runtime --test kernel_projection`: 7/7
- clippy `-D warnings`: crypto-domain·crypto-surface 깨끗, surface `--test readmodel` 깨끗. **crypto-runtime은 이 작업과 무관한 기존 dead_code 15건으로 실패** — `kernel/position_resume.rs`·`maintain/disk_usage.rs`·`projection/activation.rs`·`recipe_cli.rs`·`recovery/full_state.rs`·`replay/context/original.rs`·`original/axes.rs`(모두 HEAD 그대로, 최근 `5f0b72bc` 등). 바꾼 파일에서 나온 lint 0
- 데스크: `node --test tests/v3/desk_projection.mjs` 8/8 · `generate-readmodel-types.mjs --check` 통과 · `vite build --outDir C:/pt/…` 통과 · CDP 화면(vite dev 5180 → :9113): 실제(추세 행 없음 → "readmodel에 추세 행이 없습니다 — … 런타임 재기동 전") · 합성 추세 행(페이지 메모리만) BTC READY·STALE + 지도 편향, ETH UNAVAILABLE·MISSING(1280px), 브리핑 칩, 해석 규칙·행 대화상자 · 메뉴 7개 · 콘솔 오류 0. 증거 = `session_20261012_desk_trend_readmodel_assets/`
- 안 돌린 것: `whole_history` 등 레이크 전 구간 시험(무거움), surface/runtime 실제 재기동 뒤 화면(승인 필요)

## 4. 남은 문제
1. **실제 엔진 추세는 재기동 뒤에만 보인다.** 지금 데스크는 "추세 행 없음"으로 정직하게 표시한다.
2. crypto-runtime clippy `-D warnings` 기존 실패(위 15건) — 이 작업 범위 밖, 따로 정리 필요.
3. 조사 한계(§9): 창 하나(2.7년, 대체로 상승 국면) · '미검출' ≠ 효과 없음 · 롱숏비 역발상도 미검증 → 섀도우 검증 1순위. 엔진 정렬 태그의 사이즈·러너 차등은 조사 권고대로 손대지 않음(카드 조건부 검증 항목).
4. 추세 로직 자체(STATE-01 히스테리시스·ER 건강도 기준·결손 1분이 150봉 UNKNOWN을 만드는 문제 — `trend_logic_review`)는 이 작업 범위 밖이다. 화면은 엔진이 내는 값을 그대로 보여 줄 뿐이다(RANGE가 많고 HEALTHY가 적게 보일 것).
5. W1 방향은 EMA 준비에 150주가 필요해 상주에서 아직 거의 나오지 않는다(`trend_logic_review` §1-6) → 지도 편향 출처는 대부분 일봉 또는 "판정 없음 → 중립"으로 보일 것.
6. **계약 위반은 일부러 크게 드러난다**: 레인 관측의 TF가 레인과 다르거나, `valid_until ≤ available_at`이거나, 관측이 투영 시각보다 미래면 `build_trend_row`가 거부해 그 컷의 readmodel 게시 전체가 실패한다(데스크는 마지막 세대에 머물고 health에 투영 오류). 기존 context 투영의 미래 출처 거부와 같은 원칙이며 매매 경로에는 영향이 없다.
7. 데스크가 조회에 실패하면 엔진 칸은 "엔진 조회 실패"(행이 남아 있으면 "마지막 확인 결과")로 표시한다 — "재기동 전"과 구분.

## 5. 반영 절차(정민님 승인 뒤) — **커밋 먼저, 그다음 surface, runtime은 마지막**
지금 surface는 26열 map 세대를 `SCHEMA_UNSUPPORTED`로 거부한다. 새 surface는 옛 11열·새 26열을 모두 읽는다. 상주 실행 파일이 어떤 커밋과도 맞지 않는 일이 없게, 빌드는 커밋한 트리에서 한다.
1. 커밋: §2 표의 파일 + 앞 작업(`session_20261012_desk_chart_panes.md`)의 파일.
2. surface: `python scripts/ops/crypto_surface.py --teardown` → `cargo build --manifest-path rust/Cargo.toml --locked -p crypto-surface`(스크립트가 쓰는 debug 실행 파일; release 실행 파일은 없음) → `--ensure`. 커맨더센터 keepalive가 중간에 옛 실행 파일을 다시 띄우지 않게 맞춘다.
3. runtime: 봇 정지 → `cargo build --manifest-path rust/Cargo.toml --locked --release -p crypto-runtime`(실행 중엔 Windows가 실행 파일을 잠근다) → 봇 시작(`./ctl`). 레인 추세 관측은 체크포인트에서 복원 → 첫 1분은 READY 또는 STALE(다음 H1 마감까지), 복원 관측이 없으면 MISSING → 첫 레인 마감 뒤 READY.
4. 데스크: `ui/desk`에서 `npm run build`(:9113이 요청마다 dist를 읽어 바로 반영). 새 데스크는 옛 세대(추세 행 없음)도 처리하므로 2 뒤 아무 때나 가능.

## 6. 정리
- vite dev 서버(5180) PID 확인 뒤 종료 → 포트 해제 확인, headless Chrome 남은 프로세스 0.
- 삭제: `C:/pt/target_9f` 4.28 GB, `C:/pt/desk_build_check2`, scratch 스크린샷·임시 블록 0.13 GB → 약 4.4 GB 확보(C: 여유 165.5 GB).
- 라이브 실행 파일·화면 그대로(수정 시각): `rust/target/debug/crypto-surface.exe` 10-08 13:38(:9113이 실행 중), `rust/target/release/crypto-runtime.exe` 10-11 06:07(상주), `ui/desk/dist` 최신 파일 10-08 14:07.
- 메인 `rust/target/debug`에는 첫 `-p crypto-domain` 시험 때 작업 트리 소스로 다시 만든 crypto-domain·crypto-store·crypto-surface rlib이 남아 있다(실행 파일 아님, 다음 빌드가 소스 기준으로 다시 판단).

## 7. 3차(정민님 "전부 승인" + "남은 문제 전부 파악해서 해결 · 요약 문장 정밀하게")
### 7-1. 남은 문제 처리
| 남은 문제 | 처리 |
|---|---|
| crypto-runtime clippy `-D warnings` 실패 | **원인 = 기능 분리.** 상주·복구·WAL 코드는 `live` 기능 뒤에 있고(`lib.rs` `#[cfg(feature = "live")] pub mod live`, 기본 기능 없음), 그 코드만 쓰는 항목이 기본 빌드에서 "미사용"으로 보였다. 처음 본 15건은 출력이 30줄에서 잘린 것이고 전체는 **72건**. `--features live`로 검사하면 0건 — 진짜 죽은 코드는 없다. 09-27까지는 live 포함/미포함 둘 다 통과했고 10-07~10 복구 커밋(`02ba37c1`·`a8f91581`·`fcf22aed`)에서 비상주 빌드만 깨졌다. 처리 = 항목마다 상주 쪽 소비처를 확인하고 `#[cfg_attr(not(feature = "live"), expect(dead_code))] // <소비처>` 17곳(모듈 1·구조체 5·함수/메서드 11, 기존 `full_state.rs:140`과 같은 방식, `expect`라 나중에 비상주에서 쓰이면 경고로 드러남). 소비처: `live/recorder/checkpoint/recovery/wal.rs`(WAL 채택) · `live/recorder/resident/aux_seed.rs`(보조 시드: 레시피 목록·레지스트리 설정·원본 맥락 캡처) · `live/recorder/resident/services/activation.rs`(활성화 서비스) · `live/recorder/resident/command/checkpoint_*.rs`·`services/retention.rs`(체크포인트 보존) · `resident/command*.rs`(복구 필드). 삭제한 코드 없음. live 빌드에 남은 lint 1건(`position_run.rs` `try_resume_positions` 인자 9개, `fcf22aed`)은 코드베이스 관례대로 `#[allow(clippy::too_many_arguments)]`. 결과: `clippy -p crypto-runtime -- -D warnings` · `--features live -- -D warnings` 둘 다 exit 0 |
| 실제 엔진 추세는 재기동 뒤에만 | 배포(§7-3)로 해결 |
| 칸 경계 끌기 꺼 둠 | 다시 켬: 이름표는 ResizeObserver로 칸을 따라가고, 끌어서 바꾼 비율은 1분 갱신·심볼·봉 전환 뒤에도 유지(칸 수가 같을 때). 실측: 가격 칸 경계를 60px 끌어 454→514 / 거래량 칸 100→40, 이름표 459→519px, 봉 버튼으로 재생성 뒤에도 그대로 |
| 등락률이 형성 중인 1시간봉 끝값을 'N시간 전'으로 씀(조사 §8-4) | 마감한 봉 기준으로 바꿈: t초 전 가격 = 그때까지 마감한 1분봉 종가(1분봉 밖이면 1시간봉), 이진 탐색. 5분·15분 칩·24시간 거래대금도 같은 기준 |
| 데스크 EMA = 첫 값 시드·진행 중 봉 포함(점검 A-2·A-3) | 판정용 EMA를 엔진과 같은 정의(`compute_warmed_ema`: 마감 봉의 마지막 3×기간, 첫 기간 단순평균에서 시작)로. 차트 EMA 선은 단순평균 시작(그 앞은 빈 값) |
| 피드 거래량·OI 1e8 축소 | crypto-8c 수정이 반영된 것을 확인(1년 매물대 14:53 재계산, 4시간봉 거래량 0인 봉 0/547, OI 첫 값 109,971). 그 파일은 crypto-8c 소관이라 이 커밋에 넣지 않음 |
| 패널 높이 | 세 칸 구조로 바뀌어 1차의 두 줄 행 문제는 없어짐 |
| 추세 판정 로직(STATE-01 히스테리시스·ER 건강도 기준·1분 결손 → 150봉 UNKNOWN·주봉 150주 준비) | **이 작업에서 고치지 않음.** 엔진 결정 정책을 바꾸는 일이라 정민님 결정이 필요한 항목(`session_20261012_trend_logic_review.md` §0·§4)이고, crypto-8c가 v59 엔진 묶음(`C:/pt/wt_hier`)에서 한 번에 올리기로 정함 |
| 조사 한계(창 하나·미검출 ≠ 효과 없음) | 코드로 풀 수 없음 — 섀도우 누적으로만 검증(롱숏비 역발상 1순위) |

### 7-2. 요약 문장 정밀화(관찰·브리핑 공통)
- 첫 줄: 현재가 · 1시간/24시간 변화 + "데스크 제안" 구간까지 거리(%와 1시간 ATR(14, 마감 봉) 배수), 구간 안이면 아래 끝에서 몇 % 지점.
- 단기: 최근 4시간 고·저점이 단기 레벨에 닿았는지(닿음/잠깐 넘음·깸), **몇 분 전**인지, 그 뒤 움직임, 그 레벨·다음 레벨까지 거리. 숫자 뒤 조사(을/를·이/가)는 마지막 숫자 읽기로 고름.
- 엔진: 1H·4H 방향(건강·성숙)·지연 표시·지도 편향(출처). 조회 실패면 "마지막 확인"/"조회 실패".
- 카드: 진입가가 가까운 2개의 진입가·현재가 대비·비용 반영 여유 R, 없으면 엔진 상태 문구(브리핑의 "생성 거절 사유 미제공"이 관찰 화면과 다르던 것 통일).
- 옵션(BTC): 감마 노출, 감마 반전까지 거리, 내재 vs 30일 실현.

### 7-3. 배포(정민님 승인) — 커밋 → surface → runtime → 데스크
- **커밋**(브랜치 `backtest-v2-5s-checkpoint`): `dd2f45aa`(데스크·readmodel·live 전용 표시) · `cce821d7`(crypto-8c의 피드 단위 수정, crypto-8c 요청으로 같은 커밋 흐름에 포함 — 메인 트리 커밋을 한 세션이 맡기로 조율) · `24b31dd1`(값 없는 등락률 중립 색) · `e7b74b8d`(실데이터를 보고 고친 지도 편향 출처·여유 표시).
- **surface** 16:10:04~06: `crypto_surface.py --teardown` → 새 debug 실행 파일 복사(첫 복사는 종료 중인 프로세스 잠금으로 막혀 한 번 더 teardown 뒤 성공) → `--ensure`(pid 18772, 호가 중계 함께). 옛 11열 세대를 26열(새 열 null)로 읽는 것 확인. 백업 `rust/target/debug/crypto-surface.exe.bak-20261012`.
- **runtime**: `dd2f45aa`에서 `cargo build --release -p crypto-runtime --features live --target-dir C:/pt/target_rel`(19분 19초, 48,133,632 B, sha256 `EA3899FD…`; **`resident` 명령은 `--features live`에만 있다** — 옛 문서 한 곳의 명령에는 빠져 있음). 16:26:52 백업(`crypto-runtime.exe.bak-20261012`) → `./ctl bot stop --backend native`(16:26:54 정상 종료) → 실행 파일 교체(해시 일치) → `./ctl bot start --backend native` 16:27:09 PID 4040. 재개 단계: 설정 1.7s · 원본 입력 인증 2.1s · 원장·저장소 연결 30.5s · 체크포인트·Tape 인증 22.8s · recorder 복구 61.6s · basis 색인 0.9s · write-ahead 63.3s · 발행 이력 10.8s · 시장 대사 29.7s → 공개 시장 루프. **첫 TREND 세대 132348 = 16:31:02**, 이어 체크포인트 커밋. 킬 상태 그대로(Arm A KILL_FLATTEN, epoch 103). 마커 이후 error/panic/failed 줄 0.
- **데스크** 16:33:20 `npm run build`(`e7b74b8d`, `index-D4QbKSVt.js`) → :9113에서 메뉴 7개·대화상자·차트 확인, 콘솔 오류 0. 실제 엔진 추세: BTC 1시간 상승(약화·후기·주요 구역 안) · 4시간 하락(깨짐·중기·전환 위험 높아지는 중) · 지도 편향 중립(일봉·주봉 전환·미확인) / ETH 1시간 상승(건강·중기) · 4시간 박스(깨짐·소진) · 지도 편향 상승(일봉·주봉 중 하나가 전환 중) / BNB H1·H4 UNAVAILABLE(지도 이력 없음). 데스크 자체 4시간 EMA 맥락은 같은 시각 "50선 위" — 엔진 판정과 다를 수 있다는 표시가 실제로 필요한 경우가 바로 보인다.
- **실데이터로 고친 표시**(`e7b74b8d`): 지도 편향 출처 `Transition`은 일봉·주봉 중 하나라도 전환이면 붙는 표시(편향이 상승이어도) → "판정 없음"이 아니라 "전환 중"; 위·아래 여유 둘 다 0 = 주요 구역 안(엔진 `location.rs`); `near_major` = 진행 방향 앞 주요 구역 가까움.
- **되돌리기**: surface = teardown → `.bak-20261012` 복사 → ensure · runtime = `./ctl bot stop` → `.bak-20261012` 복사 → `./ctl bot start` · 데스크 = 해당 커밋 `git revert` 뒤 `npm run build`. 새 surface는 옛 세대도 읽으므로 runtime만 되돌려도 화면은 동작한다(추세 행만 사라짐).
- **전체 이력 시험**(`kernel_core5_capital::whole_history`, crypto-8c 지정대로 릴리스 빌드 뒤 한 번, BelowNormal): **실패 — 이번 변경 전부터 실패하던 시험.** 194.5초 뒤 "no original normal-history QUEUE partial"(대기열 부분 체결이 재생에 없음, 체결 2·비상 청산 캠페인 1). crypto-8c의 `C:/pt/hier_ab/v58_known_red_tests.txt:52`·`known_red.txt:52`에 이미 올라 있고 v59에서도 실패(`failed_v59_r2.txt:6`). 실패 지점이 이 작업이 고친 지도 view 검사보다 앞이라 그 수정은 이 실행에서 검증되지 않았다. 시험 동안 봇 readmodel 세대는 계속 올랐고(132433→132709) 준비 안 된 축 0, 재기동 뒤 error 줄 0.

### 7-4. 정리(3차)
- vite dev(5180) 종료·포트 해제, 남은 headless Chrome 0, `C:/pt/target_rel` 5.88 GB 삭제, scratch 205 MB 삭제(C: 여유 158.6 GB — 같은 시각 다른 세션 빌드 진행 중).
- 되돌리기용 백업은 남김: `rust/target/debug/crypto-surface.exe.bak-20261012`(10,002,432 B), `rust/target/release/crypto-runtime.exe.bak-20261012`(48,105,984 B). v59 새 genesis 배포 뒤 필요 없으면 지워도 된다.
- 남은 일(이 작업 밖): ① v59 엔진 묶음(D-45 + 관리 목표 수정, crypto-8c) 위에 추세 판정 로직 결정(STATE-01 히스테리시스·ER 건강도 기준·1분 결손 파급·주봉 준비 — `trend_logic_review` §4, 정민님 결정) ② `whole_history` 기존 실패(v58·v59 공통, v59 트랙) ③ 롱숏비 역발상 섀도우 검증 ④ `disk_usage.rs`·`bootstrap.rs` 기존 rustfmt 차이(남의 코드, 손대지 않음).
