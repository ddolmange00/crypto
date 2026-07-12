"""S1-WFA: purged walk-forward acceptance gate 테스트 (weapon_weight in-sample snooping 차단).

설계 SSOT: flow/10_learn/structure.md §8 (Codex thread 019eed8e).
대상: engine/learn/ai_native/self_evolution.py `_walk_forward_gate` + run_evolution_from_trades 배선
      + weapon_weights_store.learned_as_of_ts stamp.

결정적 split 구성: OOS_FRAC=0.5 + train>oos + train 동일 early ts / oos 후행 ts → t_cut 이 train
블록(최소 close)에 떨어져 boundary leak 0 (clean fold). 신호는 강하고 fold 내 동질(±0.6/0.5).
"""
import json

import pytest

import trade.learn.feedback.self_evolution as se
import trade.learn.feedback.weapon_weights_store as ws
from trade.learn.position_reconstructor import CleanPosition, ReconResult

_TRAIN_O = "2026-01-01T00:00:00+00:00"
_TRAIN_C = "2026-01-01T00:30:00+00:00"   # 모든 train 동일 close → t_cut 이 여기 떨어짐
_OOS_O = "2026-06-01T00:00:00+00:00"     # train close 보다 훨씬 후 → open>t_cut (oos)
_OOS_C = "2026-06-01T00:30:00+00:00"


def _mk(signal: str, net_r: float, open_ts: str, close_ts: str) -> CleanPosition:
    net_pnl = 100.0 if net_r >= 0 else -100.0
    return CleanPosition(
        symbol="BTCUSDT", direction="LONG", signal=signal,
        open_ts=open_ts, close_ts=close_ts,
        avg_entry_price=100.0, total_qty=1.0, n_legs=1, has_addon=False,
        gross_pnl=net_pnl, total_fee=0.0, net_pnl=net_pnl,
        pnl_pct=net_r, outcome=("win" if net_pnl >= 0 else "loss"),
        r_multiple=net_r, r_multiple_net=net_r,
    )


@pytest.fixture
def wfa_env(monkeypatch):
    """결정적 게이트 환경: 절대중심화(예측가능 delta)·낮은 표본문턱·OOS_FRAC=0.5·embargo 0."""
    monkeypatch.setenv("CRYPTO_EVOLVE_RELATIVE", "0")              # 절대(pos_ref=0) → 엔진별 독립 delta
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "5")  # train eligibility 낮춤
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_OOS_FRAC", "0.5")
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_MIN_OOS", "3")
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_EMBARGO_HOURS", "0")
    # 학습 window/ dry-run 등 무관 env 격리
    monkeypatch.delenv("CRYPTO_EVOLVE_LOOKBACK_DAYS", raising=False)
    monkeypatch.delenv("CRYPTO_EVOLVE_MIN_TS", raising=False)
    return monkeypatch


def _patch_recon(monkeypatch, positions):
    """run_evolution_from_trades 의 reconstruct/fill-guard 를 합성 포지션으로 대체."""
    import trade.learn.position_reconstructor as pr
    monkeypatch.setattr(pr, "reconstruct_positions",
                        lambda *a, **k: ReconResult(positions=list(positions)))
    monkeypatch.setattr(pr, "apply_fill_artifact_guard", lambda x: x)


# ── 직접 게이트 테스트 ────────────────────────────────────────────────────────

def test_gate_keep_veto_matrix(wfa_env):
    """train 상향/하향 delta 를 OOS 가 검증: 지속=통과 / 모순=기각 (Codex S1 핵심)."""
    pos = []
    for _ in range(10):                       # train (Jan, 동일 ts)
        pos.append(_mk("UP_PERSIST", 0.6, _TRAIN_O, _TRAIN_C))
        pos.append(_mk("UP_FLIP", 0.6, _TRAIN_O, _TRAIN_C))
        pos.append(_mk("DN_PERSIST", -0.5, _TRAIN_O, _TRAIN_C))
        pos.append(_mk("DN_FLIP", -0.5, _TRAIN_O, _TRAIN_C))
    for _ in range(4):                        # oos (Jun)
        pos.append(_mk("UP_PERSIST", 0.6, _OOS_O, _OOS_C))   # 상향 → OOS 양수 지속 → keep
        pos.append(_mk("UP_FLIP", -0.6, _OOS_O, _OOS_C))     # 상향 → OOS 음수 모순 → veto
        pos.append(_mk("DN_PERSIST", -0.5, _OOS_O, _OOS_C))  # 하향 → OOS 여전히 음수 → keep
        pos.append(_mk("DN_FLIP", 0.5, _OOS_O, _OOS_C))      # 하향 → OOS 양수 모순 → veto

    surviving, learned_as_of, rationale = se._walk_forward_gate(pos, {})

    assert "UP_PERSIST" in surviving and surviving["UP_PERSIST"] > 0, rationale
    assert "UP_FLIP" not in surviving, rationale          # OOS 가 상향 반증
    assert "DN_PERSIST" in surviving and surviving["DN_PERSIST"] < 0, rationale
    assert "DN_FLIP" not in surviving, rationale          # OOS 가 하향 반증
    assert learned_as_of == _TRAIN_C                       # stamp = max(train close)
    assert "purged=0" in rationale                         # clean split (leak 0)


def test_gate_relative_downweight_persists_kept(wfa_env):
    """⭐Codex S1 회귀: relative mode(production default)에서 LCB 양수지만 cohort median 아래
    엔진의 *정당한 상대 하향* 을, OOS 도 같은 상대 하향이면 KEEP. 구 'delta<0 ⟺ OOS avg<=0'
    로직은 OOS avg(+0.2)>0 이라 오veto 했다 → 방향일치(동일 산식 재적용)로 교정."""
    wfa_env.setenv("CRYPTO_EVOLVE_RELATIVE", "1")   # production default — 상대중심화 ON
    pos = []
    for _ in range(8):                       # train: STRONG(+0.8) 상향 / WEAK(+0.2) 상대 하향
        pos.append(_mk("STRONG", 0.8, _TRAIN_O, _TRAIN_C))
        pos.append(_mk("WEAK", 0.2, _TRAIN_O, _TRAIN_C))
    for _ in range(5):                       # oos: 같은 구조 → WEAK 여전히 상대 약(하향 지속)
        pos.append(_mk("STRONG", 0.8, _OOS_O, _OOS_C))
        pos.append(_mk("WEAK", 0.2, _OOS_O, _OOS_C))

    surviving, _ts, rationale = se._walk_forward_gate(pos, {})
    assert surviving.get("STRONG", 0.0) > 0, rationale     # 상향 지속 → keep
    assert surviving.get("WEAK", 0.0) < 0, rationale        # ⭐양수지만 상대 하향이 OOS 지속 → keep(하향)


def test_gate_inverted_interval_dropped(wfa_env):
    """Codex S0: open>close(손상 interval)는 train·oos 양쪽서 제외(이중소속 차단)."""
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", 0.6, _OOS_O, _OOS_C) for _ in range(4)]
    # inverted: open(Aug) > close(Jan) — 손상. dropped 로 분류돼야(train/oos 모두 아님).
    pos.append(_mk("E", 0.6, "2026-08-01T00:00:00+00:00", "2026-01-01T00:30:00+00:00"))
    _surviving, _ts, rationale = se._walk_forward_gate(pos, {})
    assert "dropped=1" in rationale, rationale


def test_gate_event_interval_purge(wfa_env):
    """boundary-crossing(open<=cut<close) = train/oos 양쪽서 제외(overlap 누수 차단)."""
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", 0.6, _OOS_O, _OOS_C) for _ in range(4)]
    # straddler: train 시점 open, OOS cut 훨씬 후 close → 어느 fold 도 아님(purge)
    pos.append(_mk("E", 0.6, _TRAIN_O, "2026-08-01T00:00:00+00:00"))

    _surviving, _ts, rationale = se._walk_forward_gate(pos, {})
    assert "purged=1" in rationale, rationale


def test_gate_oos_frac_zero_disables(wfa_env):
    """OOS_FRAC=0 → OOS fold 없음 → 무mutation(안전 비활성, 구식 snooping 복귀 아님)."""
    wfa_env.setenv("CRYPTO_EVOLVE_WFA_OOS_FRAC", "0")
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", 0.6, _OOS_O, _OOS_C) for _ in range(4)]
    surviving, ts, rationale = se._walk_forward_gate(pos, {})
    assert surviving == {} and ts is None and "no-split" in rationale


def test_gate_empty_oos_fold_fail_closed(wfa_env):
    """OOS fold 비어있음(전부 train 시점) → fail-closed 무mutation."""
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    surviving, ts, rationale = se._walk_forward_gate(pos, {})
    assert surviving == {} and "empty-fold" in rationale


def test_gate_insufficient_oos_samples_veto(wfa_env):
    """OOS per-engine N < MIN_OOS → 보수적 기각(증거부족)."""
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", 0.6, _OOS_O, _OOS_C) for _ in range(2)]   # oos n=2 < MIN_OOS=3
    surviving, _ts, rationale = se._walk_forward_gate(pos, {})
    assert "E" not in surviving, rationale


# ── run_evolution_from_trades 배선 테스트 ─────────────────────────────────────

def test_run_evolution_gate_pass_persists_and_stamps(wfa_env, monkeypatch, tmp_path):
    """게이트 통과 → persisted=True, weapon_weights.json + learned_as_of_ts stamp."""
    wpath = tmp_path / "weapon_weights.json"
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(wpath))
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "0")
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", 0.6, _OOS_O, _OOS_C) for _ in range(4)]
    _patch_recon(monkeypatch, pos)

    upd = se.run_evolution_from_trades(trades=[{"id": "x"}], dry_run=False)

    assert upd.persisted is True, upd.rationale
    assert wpath.exists()
    payload = json.loads(wpath.read_text(encoding="utf-8"))
    assert payload.get("learned_as_of_ts") == _TRAIN_C
    assert "E" in payload["weapon_weights"]
    assert "wfa" in upd.rationale and "persisted=True" in upd.rationale


def test_run_evolution_gate_veto_no_persist(wfa_env, monkeypatch, tmp_path):
    """게이트 전량 veto(OOS 모순) → persisted=False, 파일 미생성, watermark 미오염(Codex S2)."""
    wpath = tmp_path / "weapon_weights.json"
    monkeypatch.setenv("CRYPTO_WEAPON_WEIGHTS_PATH", str(wpath))
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "0")
    pos = [_mk("E", 0.6, _TRAIN_O, _TRAIN_C) for _ in range(10)]
    pos += [_mk("E", -0.6, _OOS_O, _OOS_C) for _ in range(4)]   # 상향인데 OOS 음수 → veto
    _patch_recon(monkeypatch, pos)

    upd = se.run_evolution_from_trades(trades=[{"id": "x"}], dry_run=False)

    assert upd.persisted is False, upd.rationale
    assert not wpath.exists()                          # 영속 없음 → watermark digest 미저장
    assert "wfa" in upd.rationale


# ── store stamp roundtrip ─────────────────────────────────────────────────────

def test_learned_as_of_ts_roundtrip(tmp_path):
    """learned_as_of_ts 영속/로드 + None 시 기존 보존(digest 패턴과 동일)."""
    p = tmp_path / "w.json"
    ws.save_weapon_weights({"E": 1.05}, evidence_digest="d0",
                           learned_as_of_ts=_TRAIN_C, path=p)
    assert ws.load_learned_as_of_ts(p) == _TRAIN_C
    # learned_as_of_ts 미지정 save → 기존 stamp 보존
    ws.save_weapon_weights({"E": 1.1}, path=p)
    assert ws.load_learned_as_of_ts(p) == _TRAIN_C
    assert ws.load_learned_as_of_ts(tmp_path / "absent.json") is None


# ── W4 배치C 회귀 잠금 (quant-reviewer REFUTE 권고 2건, 2026-07-12) ──────────────────

def test_embargo_band_open_is_purged(wfa_env, monkeypatch):
    """embargo>0: (t_cut, t_cut+embargo] 대역에서 open 하는 포지션은 train 도 OOS 도 아니고
    purged 로 집계 — 현행 코드는 정합이나 embargo>0 케이스 테스트 0 이라, oos_start 연산자/
    적용측 리팩터가 침묵 통과하던 회귀 창을 잠근다(lookahead=S0 프로젝트의 방어 잠금)."""
    monkeypatch.setenv("CRYPTO_EVOLVE_WFA_EMBARGO_HOURS", "24")
    pos = []
    for _ in range(10):
        pos.append(_mk("ENG", 0.6, _TRAIN_O, _TRAIN_C))            # train (close=t_cut)
    # embargo 대역 내 open (t_cut=01-01T00:30 → +24h 이내인 01-01T12:00 open)
    band_o, band_c = "2026-01-01T12:00:00+00:00", "2026-01-01T13:00:00+00:00"
    pos.append(_mk("ENG", 0.6, band_o, band_c))
    for _ in range(4):
        pos.append(_mk("ENG", 0.6, _OOS_O, _OOS_C))                # 순수 OOS (Jun ≫ embargo)

    surviving, learned_as_of, rationale = se._walk_forward_gate(pos, {})
    assert "purged=1" in rationale, rationale                      # 대역 open = 어느 fold 도 아님
    assert "ENG" in surviving and surviving["ENG"] > 0, rationale  # 순수 OOS 만으로 지속 판정
    assert learned_as_of == _TRAIN_C                               # stamp 는 train close 불변


def test_mixed_tz_split_ordering_preserved(wfa_env):
    """혼합 tz(+09:00 train / +00:00 OOS): 라이브 원장이 95% KST·5% UTC offset 혼재 —
    양 파서가 offset-aware → astimezone(UTC) 정규화로 절대시각 순서가 보존됨을 잠근다.
    (naive ts 가 미래 writer 로 유입되면 assume-UTC 로 9h 오배치될 수 있는 invariant 의 현행 잠금.)"""
    # KST 표기 train: +09:00 로 같은 절대시각(UTC 00:30 = KST 09:30)
    train_o_kst = "2026-01-01T09:00:00+09:00"   # == _TRAIN_O 절대시각
    train_c_kst = "2026-01-01T09:30:00+09:00"   # == _TRAIN_C 절대시각
    pos = []
    for _ in range(10):
        pos.append(_mk("ENG", 0.6, train_o_kst, train_c_kst))
    for _ in range(4):
        pos.append(_mk("ENG", 0.6, _OOS_O, _OOS_C))               # UTC 표기 OOS

    surviving, learned_as_of, rationale = se._walk_forward_gate(pos, {})
    assert "purged=0" in rationale, rationale                     # tz 혼재가 경계를 안 흔듦
    assert "ENG" in surviving and surviving["ENG"] > 0, rationale
    assert learned_as_of == train_c_kst                           # stamp = max(train close) 원문 보존
