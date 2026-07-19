"""entry_decisions.jsonl 무손실 슬림 코덱 (DATA_LAYER §E, 2026-06-28).

목적: entry_decisions 레코드(~5.6KB)의 89%가 ``context``(186 피처)인데, 측정 결과 그
context 바이트의 **69%가 긴 키 이름**(예 ``zstr_sup_family_confluence``)이고 값은 31%뿐이다.
키 이름은 IC 분석에 정보가치 0(피처 식별자) → **버전드 키-단축으로 슬림**한다:
전 186 피처를 보존(키 100% 복원 = IC 능력 불변)하면서 디스크 ~40% 절감.
**정직 표기: "분석-무손실"** — 키는 비트-무손실 복원이나, 값은 float 6 유효숫자 반올림 +
``None`` 값 drop(.get 소비자엔 무영향). IC/분석엔 무손실이나 원 float 비트는 비복원.

설계:
- ``context`` 키만 단축(top-level 16키·``bases`` 는 무변경 = byte-identical, top만 읽는 소비자 무영향).
- 코드 = ``_CONTEXT_KEYS`` 인덱스의 base36(1~2자). **APPEND-ONLY**: 새 피처는 끝에 추가만,
  절대 재정렬·삭제 금지(기존 코드가 시프트되면 과거 레코드 오독). 스냅샷에 없는 키는 full-name passthrough.
- 값: float 6 유효숫자 반올림(분석-무손실 — IC 에 6sig 충분), ``None`` 값 drop(.get 소비자 무영향).
  0/False/""/list/dict 는 보존(정보).
- 레코드에 ``"cs": SCHEMA_VERSION`` 마커. decode 는 마커로 v1(full-key)·v2(coded) 판별 → v1 passthrough.

소비자는 raw ``json.loads`` 대신 ``iter_entry_decisions``/``decode_record`` 를 거친다(full-key context 반환).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger("crypto.entry_decision_codec")

SCHEMA_VERSION = 2          # writer 가 부여하는 현재 인코딩 버전
_CS_KEY = "cs"              # context-schema 마커 (top-level). v1 레코드엔 없음.
_DECODABLE_VERSIONS = frozenset({2})  # decode 가 아는 버전(write 상수와 분리 — 상수 bump 가 v2 복원을 끄지 않게).

# ⚠️ APPEND-ONLY 스냅샷 (2026-06-28, 전 57541 레코드 union). 절대 재정렬/삭제 금지.
# 새 context 피처 추가 시 이 튜플 *끝* 에만 추가(코드=인덱스라 시프트=과거 레코드 오독).
_CONTEXT_KEYS: tuple = (
    'adx_1h', 'amihud_illiq', 'appr_approaching', 'appr_character', 'appr_predicts',
    'appr_rsi_14', 'appr_speed_pct', 'appr_thesis_aligned', 'appr_vol_ratio', 'atr_pct_15m',
    'btc_htf_align_score', 'btc_thesis_aligned', 'btc_trend_1d', 'btc_trend_1h', 'btc_trend_4h',
    'btc_trend_confidence', 'capitulation_1h', 'eqr_fee_r', 'eqr_p_hit_driftless', 'eqr_room_fav_r',
    'eqr_room_sufficient', 'eqs_components_complete', 'eqs_grade', 'eqs_rr', 'fear_greed',
    'funding_rate', 'htf_trend_align_score', 'hurst_1h', 'liq_magnet_dn_dist', 'liq_magnet_dn_w',
    'liq_magnet_up_dist', 'liq_magnet_up_w', 'liq_trap_cluster_count', 'liq_trap_distance_pct',
    'liq_trap_in_path', 'long_short_ratio', 'long_short_ratio_pct', 'market_br_eff',
    'market_conviction', 'market_coverage', 'market_group_scores', 'market_n_active',
    'market_rho_bar', 'market_state_score', 'mss_aligned', 'mss_flip_15m', 'mss_flip_1h', 'news',
    'of_cvd_confirms', 'of_extended', 'of_high_volume', 'of_state', 'of_state_confidence',
    'oi_change_pct', 'over_ext_action', 'over_ext_flow_confirm', 'over_ext_flow_strong',
    'over_ext_hardcap', 'over_ext_score', 'pattern_tier', 'regime', 'regime_block_reasons',
    'regime_label', 'regime_verdict', 'rs_1d', 'rs_1d_outperforms', 'rs_1h', 'rs_1h_outperforms',
    'rs_4h', 'rs_4h_outperforms', 'rs_outperforms_btc', 'rs_percentile', 'rs_vs_btc_pct',
    'rvol_15m', 'scenario_dominant', 'scenario_p_break', 'scenario_p_hold', 'scenario_sweep',
    'scn_pa_abnormal_vol', 'scn_pa_class', 'scn_pa_confidence', 'scn_pa_followthrough',
    'scn_pa_penetration_pct', 'scn_pa_reclaimed', 'scn_pa_route_agrees', 'scn_pa_route_type',
    'sector', 'sector_percentile', 'short_term_trend_align_score', 'sq_breadth', 'sq_groups',
    'sq_level', 'sq_n_active', 'sq_n_eff', 'sq_score', 'sq_thesis', 'sq_vetoes', 'sq_would_reject',
    'sr_15m_res', 'sr_15m_res_hi', 'sr_15m_res_lo', 'sr_15m_sig_res', 'sr_15m_sig_sup',
    'sr_15m_sup', 'sr_15m_sup_hi', 'sr_15m_sup_lo', 'sr_1h_res', 'sr_1h_sig_res', 'sr_1h_sig_sup',
    'sr_1h_sup', 'sr_4h_res', 'sr_4h_sig_res', 'sr_4h_sig_sup', 'sr_4h_sup', 'tier', 'tp1_r',
    'tp_room_ratio', 'tp_vs_structure', 'trend_15m', 'trend_1d', 'trend_1h', 'trend_1m',
    'trend_1mo', 'trend_1w', 'trend_30m', 'trend_3m', 'trend_4h', 'trend_5m', 'trend_range',
    # ── [Wave1 S4 2026-07-11] 아래 zf_* 22키 + zstr_* 중 *_strength 2키 제외 12키는 writer(engine_profile)
    # 가 emit 중단(H-8 프룬) — 신규 레코드엔 미출현. 단 APPEND-ONLY 라 **삭제 금지**(삭제=인덱스 시프트=
    # 과거 v2 레코드 오독→학습오염). 인덱스 예약으로 유지. zs_*(zone scenario 좌표)·zstr_sup_strength·
    # zstr_res_strength 는 현행 emit(라이브). ──
    'zf_res_ema_proximity', 'zf_res_family_diversity', 'zf_res_hvn_score', 'zf_res_liq_proximity',
    'zf_res_pivot_prominence', 'zf_res_recency', 'zf_res_retest', 'zf_res_volume_at_level',
    'zf_res_vp_proximity', 'zf_res_vwap_proximity', 'zf_res_width_precision', 'zf_sup_ema_proximity',
    'zf_sup_family_diversity', 'zf_sup_hvn_score', 'zf_sup_liq_proximity', 'zf_sup_pivot_prominence',
    'zf_sup_recency', 'zf_sup_retest', 'zf_sup_volume_at_level', 'zf_sup_vp_proximity',
    'zf_sup_vwap_proximity', 'zf_sup_width_precision', 'zone_major_resistance', 'zone_major_support',
    'zone_n', 'zone_position_in_range', 'zone_resist_density', 'zone_resist_dist_atr',
    'zone_resist_families', 'zone_resist_price', 'zone_support_density', 'zone_support_dist_atr',
    'zone_support_families', 'zone_support_price', 'zs_born_past_enter1_r', 'zs_enter1', 'zs_enter2',
    'zs_room_fav_r', 'zs_room_sufficient', 'zs_structural_sl', 'zs_tp', 'zstr_res_approach_mod',
    'zstr_res_coverage', 'zstr_res_family_confluence', 'zstr_res_floor_ok', 'zstr_res_mtf_mult',
    'zstr_res_q_base', 'zstr_res_s_conf', 'zstr_res_strength', 'zstr_sup_approach_mod',
    'zstr_sup_coverage', 'zstr_sup_family_confluence', 'zstr_sup_floor_ok', 'zstr_sup_mtf_mult',
    'zstr_sup_q_base', 'zstr_sup_s_conf', 'zstr_sup_strength',
    # ── APPEND 2026-07-14: 시나리오 도면 브리핑(1차/2차·leg·TP2·family) 대시보드/학습 노출 ──
    'zs_entry_mode', 'zs_exit_archetype', 'zs_leg_policy', 'zs_observe_family',
    'zs_scenario_type', 'zs_target_hi', 'zs_target_lo', 'zs_tp2',
    # ── APPEND 2026-07-14 C-ZS1: zone_scenario observe 실패 사유·성공 플래그(측정 전용) ──
    'zs_block_reason', 'zs_ok',
    # ── APPEND 2026-07-15 OWNER lifecycle E2: band·무효·시나리오 귀속 ────────────────
    'zs_entry_band1_best', 'zs_entry_band1_worst', 'zs_entry_band2_best', 'zs_entry_band2_worst',
    'zs_force_at_edge', 'zs_plan_rr_worst', 'zs_invalidation_kind', 'zs_scenario_id',
    'zs_strategy_id',
)

_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"

# 미등록 키가 등록 코드(base36 ≤2자)와 문자열 충돌할 때의 이스케이프 접두.
# ':' 는 피처 식별자(snake_case [a-z0-9_])·base36 코드 어디에도 출현하지 않으므로 충돌 불가.
# 정상 피처(≥3자)는 이 경로에 오지 않아 인코딩 byte-identical 유지(구 데이터 무영향).
_RAW_PREFIX = "raw:"


def _to_b36(n: int) -> str:
    if n == 0:
        return "0"
    s = ""
    while n:
        n, r = divmod(n, 36)
        s = _B36[r] + s
    return s


_KEY_TO_CODE: Dict[str, str] = {k: _to_b36(i) for i, k in enumerate(_CONTEXT_KEYS)}
_CODE_TO_KEY: Dict[str, str] = {c: k for k, c in _KEY_TO_CODE.items()}

assert len(_KEY_TO_CODE) == len(_CONTEXT_KEYS) == len(_CODE_TO_KEY), "codec map 무결성"
# 코드(1~2자 base36)는 어떤 full 피처명(전부 ≥4자)과도 충돌하지 않음 → passthrough 안전.


def _round_floats(v: Any) -> Any:
    """float 6 유효숫자 반올림(NaN/Inf 보존). list/dict 재귀. 그 외 타입 보존."""
    if isinstance(v, bool):
        return v
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return v
        return float(f"{v:.6g}")
    if isinstance(v, list):
        return [_round_floats(x) for x in v]
    if isinstance(v, dict):
        return {k: _round_floats(x) for k, x in v.items()}
    return v


def encode_context(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """full-key context → coded context(키 단축 + float 6sig + None drop). 무손실(키 복원 가능)."""
    out: Dict[str, Any] = {}
    for k, v in ctx.items():
        if v is None:  # null drop(.get 소비자 무영향 — 부재=None)
            continue
        code = _KEY_TO_CODE.get(k)
        if code is None:  # 미등록 신규 피처
            # 가드: 미등록 키가 기존 코드(≤2자)와 문자열 충돌하면 그대로 passthrough 시 decode 가
            # 엉뚱한 등록 피처로 오복원 → full 보존 불가. 이스케이프 접두로 충돌 불가능하게 인코딩
            # (decode 가 접두 제거해 원 키 복원). 정상 피처(≥3자)는 불충돌 → passthrough(byte-identical).
            if isinstance(k, str) and k in _CODE_TO_KEY:
                logger.warning(
                    "entry_decision_codec: 미등록 키 %r 가 코드와 충돌 — raw-escape 인코딩 "
                    "(_CONTEXT_KEYS 등록 권장)", k,
                )
                code = _RAW_PREFIX + k
            else:
                code = k
        out[code] = _round_floats(v)
    return out


def decode_context(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """coded context → full-key context(코드→피처명 복원, 미등록 passthrough, raw-escape 복원)."""
    out: Dict[str, Any] = {}
    for k, v in ctx.items():
        full = _CODE_TO_KEY.get(k)
        if full is not None:                                  # 등록 코드 → 피처명
            out[full] = v
        elif isinstance(k, str) and k.startswith(_RAW_PREFIX):  # 충돌-이스케이프된 미등록 키
            out[k[len(_RAW_PREFIX):]] = v
        else:                                                  # 비충돌 미등록 키 = passthrough
            out[k] = v
    return out


def encode_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """레코드 직렬화 직전 인코딩. context 만 단축(top-level/bases 무변경). cs 마커 부여."""
    c = rec.get("context")
    if not isinstance(c, dict):
        return rec
    out = dict(rec)
    out["context"] = encode_context(c)
    out[_CS_KEY] = SCHEMA_VERSION
    return out


def decode_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """레코드 역직렬화 직후 디코딩. v1(cs 없음)=passthrough, 알려진 coded 버전=context 복원.

    cs 값(레코드 자신의 버전)으로 분기 — SCHEMA_VERSION(write 상수)과 분리해, 상수를 v3 로
    bump 해도 기존 v2 레코드가 silent 미복원되지 않게 한다. 미지 버전은 warn(non-silent) 후 passthrough.
    """
    if not isinstance(rec, dict):
        return rec  # 비-dict(list/scalar) 손상 입력 = 방어적 passthrough(직접 호출자 크래시 차단)
    cs = rec.get(_CS_KEY)
    if cs is None:
        return rec  # v1 = full-key 그대로
    if cs not in _DECODABLE_VERSIONS:
        logger.warning("entry_decision_codec: 미지 codec 버전 cs=%r — context 미복원(디코더 추가 필요)", cs)
        return rec
    out = dict(rec)
    out.pop(_CS_KEY, None)
    c = out.get("context")
    if isinstance(c, dict):
        out["context"] = decode_context(c)  # cs==2 단축맵 복원(추후 버전 추가 시 분기)
    return out


def iter_entry_decisions(path: Optional[Path] = None) -> Iterator[Dict[str, Any]]:
    """entry_decisions.jsonl 라인별 decode 레코드 yield(full-key context). 부재/손상 라인 skip."""
    from config.settings import Settings  # 지연 import(순환 회피)
    p = Path(path) if path is not None else Settings.entry_decisions_path
    if not p.exists():
        return
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, json.JSONDecodeError):
                continue
            if not isinstance(rec, dict):
                # 유효 JSON 이나 비-dict(array/scalar) 손상 라인 → per-line skip(iter 전체 크래시 격리).
                logger.warning("entry_decision_codec: 비-dict 라인 skip (%r...)", line[:60])
                continue
            yield decode_record(rec)


def load_entry_decisions(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """entry_decisions 전체를 decode 리스트로(소비자 편의)."""
    return list(iter_entry_decisions(path))


__all__ = [
    "SCHEMA_VERSION", "encode_context", "decode_context",
    "encode_record", "decode_record", "iter_entry_decisions", "load_entry_decisions",
]
