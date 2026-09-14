"""Deterministic volume-at-price profile facts from closed candles."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import List, Optional, Sequence, Tuple

from auto_trade.structure.config import LevelConfig
from auto_trade.market_data.models import CandleBar, validate_closed_candles


@dataclass(frozen=True)
class VolumeNode:
    price: float
    volume: float
    volume_share: float


@dataclass(frozen=True)
class ProfileShapeFacts:
    normalized_entropy: float
    volume_skew: float
    peak_count: int
    deepest_valley_share: float


@dataclass(frozen=True)
class VolumeProfile:
    """Volume-at-price facts for one window.

    ``structure_abstained`` (LV-1, 2026-07-26) is the C5' abstain raised to a FIRST-CLASS fact: the
    window is narrower than one round trip (:attr:`LevelConfig.min_structure_separation_fraction`),
    so it resolves NO structure and publishes no node. It is not the same statement as "no node
    happened to clear the threshold" — it is "this window cannot answer the structure question at
    all", and every consumer must be able to tell the two apart (a missing barrier means CLEAR only
    when the window could have seen one).

    ``poc``/``vah``/``val`` stay populated when ``structure_abstained`` is True: they are arithmetic
    facts of the histogram (argmax / value-area walk), not structure claims. Publishing them AS
    structure is exactly what the abstain forbids — see ``levels/book.py`` and ``levels/naked_poc.py``.
    """

    timeframe: str
    watermark: datetime
    poc: float
    vah: float
    val: float
    hvn: Tuple[VolumeNode, ...]
    lvn: Tuple[VolumeNode, ...]
    shape: ProfileShapeFacts
    price_min: float
    price_max: float
    bin_size: float
    histogram: Tuple[float, ...]
    allocation_method: str
    config_fingerprint: str
    structure_abstained: bool = False


#: 확정봉 히스토그램 메모의 크기 (S06). 한 틱의 작업 집합 = 심볼당 (구조 TF 6) + (naked POC 의
#: 완결 UTC 세션 ~11) ≈ 17 이므로, 라이브 6 심볼이면 ~102 다. 256 은 그 두 배 남짓 = **직전 틱의
#: 창까지 살아 있어 적중하고**, 그 이상은 붙들지 않는다. 포화 시 실측 비용 = **+8.5MB**
#: (2026-09-09, ETH 30일 5m 300틱: tracemalloc peak 67.4→75.9MB, 적중 4,523/5,117 = 88%).
#: 무한 캐시는 라이브에서 창이 미끄러질 때마다 죽은 창을 영구 보관한다.
_HISTOGRAM_CACHE_SIZE = 256


@lru_cache(maxsize=_HISTOGRAM_CACHE_SIZE)
def _range_overlap_histogram(
    candles: Tuple[CandleBar, ...], bins: int
) -> Optional[Tuple[Tuple[float, ...], float, float]]:
    """(히스토그램, price_min, bin_size) — **확정봉 창의 순수 함수**(S06 메모 대상).

    메모가 안전한 이유는 이 함수가 인자 밖의 어떤 상태도 읽지 않고 불변값만 돌려주기
    때문이다: 같은 봉 창·같은 bin 수 = 같은 결과. 키는 봉 튜플 **자체**(내용 동등성)이므로
    "같은 경계면 같은 내용일 것"이라는 가정이 없다 — 한 필드라도 다르면 다른 키다. 그래서
    라이브 경로의 결과도 정의상 byte-identical 이고, 바뀌는 것은 **재계산 여부**뿐이다.

    5m 스텝 리플레이에서 H1(269봉)·H4(155봉) 구조 창과 naked POC 의 완결 세션은 대부분의
    틱에서 그대로다 — 그 틱들이 지금까지 창 전체를 다시 배분해 왔다(2026-09-09 실측:
    5,117 호출 tottime 119.8s + builtin 자식 ~120s = 런의 약 29%).

    **계약 검사는 하나도 건너뛰지 않는다**: 유일한 호출자 :func:`build_volume_profile` 이
    ``validate_closed_candles`` 를 이 호출 **앞에서** 매번 돌린다(적중해도 미확정 봉은 여전히
    거절된다). 메모가 줄이는 것은 산술뿐이다. 리스트를 넘기면 조용히 통과하는 대신
    ``TypeError`` 로 크게 실패한다(해시 불가) — 새 호출자는 그 자리에서 드러난다.
    """
    price_min = min(candle.low for candle in candles)
    price_max = max(candle.high for candle in candles)
    if price_max <= price_min:
        return None
    bin_size = (price_max - price_min) / bins
    if not math.isfinite(bin_size) or bin_size <= 0:
        return None

    histogram = [0.0] * bins
    for candle in candles:
        if candle.volume <= 0:
            continue
        span = candle.high - candle.low
        if span == 0:
            index = min(bins - 1, max(0, int((candle.close - price_min) / bin_size)))
            histogram[index] += candle.volume
            continue
        low_index = min(bins - 1, max(0, int((candle.low - price_min) / bin_size)))
        high_index = min(bins - 1, max(0, int((candle.high - price_min) / bin_size)))
        assigned = 0.0
        allocations = []
        for index in range(low_index, high_index + 1):
            bin_low = price_min + index * bin_size
            bin_high = bin_low + bin_size
            overlap = max(0.0, min(candle.high, bin_high) - max(candle.low, bin_low))
            amount = candle.volume * overlap / span
            if amount > 0:
                allocations.append((index, amount))
                assigned += amount
        for index, amount in allocations:
            histogram[index] += amount
        if allocations:
            histogram[allocations[-1][0]] += candle.volume - assigned

    if sum(histogram) <= 0:
        return None
    return tuple(histogram), price_min, bin_size


def _smooth(histogram: Sequence[float], radius: int) -> List[float]:
    output = []
    for index in range(len(histogram)):
        low = max(0, index - radius)
        high = min(len(histogram), index + radius + 1)
        output.append(sum(histogram[low:high]) / (high - low))
    return output


def _structure_separation_bins(
    bin_count: int, price_min: float, bin_size: float, config: LevelConfig
) -> int:
    """구조 병합 거리를 격자 단위로 환산 (C5' 술어의 단일 정의 — 노드 생성과 abstain 판정의 SSOT).

    격자(bin 개수)는 건드리지 않는다 — 격자를 굵히면 레벨의 좌표 정밀도(``uncertainty = bin/2``,
    밴드 모서리 ``mid ∓ bin/2``, naked POC 터치 밴드)가 함께 굵어져 트레일 앵커가 내려가고 터치
    판정이 헐거워진다(포획률 목표와 정반대). 대신 "무엇을 하나의 구조로 볼 것인가"만 분리해 정의한다.

    병합 거리는 절대 가격 거리다: **왕복 수수료보다 가까운 두 봉우리는 같은 봉우리**다. 수수료가
    이미 지워버리는 간격을 두 개의 레벨로 발행하면, 그 사이 되돌림은 정보가 아니라 비용이다.
    실측(2026-07-26 levels/query.py 표): 3m 격자의 bin 은 0.0015% 라 수수료 0.10% = 약 67 bin —
    수수료보다 촘촘한 미세 피크가 여기서 구조적으로 소멸한다. H1 은 bin 0.0287% 라 약 4 bin 으로
    기존 거동(range 5% = 12 bin)이 그대로 지배한다.
    """
    reference_price = price_min + bin_count * bin_size / 2.0
    return math.ceil(config.min_structure_separation_fraction * reference_price / bin_size)


def structure_separation_distance(
    price_min: float, price_max: float, config: LevelConfig
) -> float:
    """"서로 다른 두 구조"의 최소 **절대 가격 거리** (C5' 술어의 거리 형태 SSOT).

    기준가는 윈도 중앙가다 — abstain 판정(:func:`structure_abstained`)과 **같은 기준**이어야 두
    술어가 같은 경계를 말한다. 이 함수를 쓰는 계보가 둘 이상이므로(VPVR 봉우리 병합 · SWING 피벗
    클러스터링) 거리를 각자 재계산하면 "한쪽만 병합하는" 이원화가 생긴다.
    """
    return config.min_structure_separation_fraction * ((price_min + price_max) / 2.0)


def structure_abstained(price_min: float, price_max: float, config: LevelConfig) -> bool:
    """윈도 range 가 왕복 수수료 거리 이하인가 (= 이 윈도는 구조 질문에 답할 수 없다).

    정직한 abstain: 병합 거리가 윈도 전체를 덮으면 그 안에는 구조가 없다 — 노드를 하나도 발행하지
    않는다. 발행했다면 "윈도 전체가 하나의 최대강도 레벨"이라는 가짜 구조가 만들어지고, 그것이 곧
    가짜 반등/거절 판정의 재료가 된다.

    비교는 **가격 직접**이지 격자 환산이 아니다(codex S3, 2026-07-26). 초판은 ``ceil`` 로 올림한
    병합 bin 수를 격자 길이와 견줬는데, 그 올림(예: 239.52 -> 240 bin)이 수수료보다 최대 1 bin 넓은
    윈도까지 abstain 시켰다 — abstain 의 근거는 "수수료가 이 폭을 지운다"는 **가격 사실**이므로
    양자화 오차가 그 경계를 밀면 안 된다. 병합 separation 계산은 격자 단위 그대로다(그쪽은 실제로
    bin 인덱스를 다루므로 올림이 옳다).

    이름이 공개(``_`` 없음)인 이유: 소비 계보가 둘이다 — 이 파일의 VPVR 노드 발행과
    ``levels/swing.py`` 의 SWING 피벗 클러스터. 두 계보는 같은 윈도를 보므로 **같은 술어로 함께
    침묵해야** 한다(한쪽만 발행하면 "구조 없음"과 "판정 못 함"의 구분이 계보별로 갈린다).
    """
    return (price_max - price_min) <= structure_separation_distance(
        price_min, price_max, config
    )


def peak_separation_bins(
    bin_count: int,
    price_min: float,
    bin_size: float,
    config: LevelConfig,
) -> int:
    """"서로 다른 두 구조"의 최소 bin 간격 — ``_nodes`` 병합·스냅·재병합이 공유하는 단일 술어.

    정직 표기(quant 렌즈 F3, 2026-07-28): 이 술어는 순수 "수수료 바닥"이 아니라
    ``max(legacy 5%-of-grid, 수수료 환산 bin)`` 이다 — 저TF(3m/5m/15m)에선 수수료 항이 지배
    (65/29 bins)하지만 **구조 소비의 유일 지평인 H1/H4 에선 legacy 5% 항(12 bins = 0.344%)이
    수수료 항(4 bins = 0.100%)을 지배**한다. ``peak_separation_fraction=0.05`` 의 근거는 미확인
    (0-A — 재유도 전까지 값 변경 금지, config 주석 참조). 테스트가 이 함수를 직접 import 해
    술어 식의 이원화(테스트 재계산 드리프트)를 막는다.
    """
    return max(
        1,
        int(config.peak_separation_fraction * bin_count),
        _structure_separation_bins(bin_count, price_min, bin_size, config),
    )


def _nodes(
    histogram: Sequence[float],
    price_min: float,
    bin_size: float,
    config: LevelConfig,
) -> Tuple[Tuple[VolumeNode, ...], Tuple[VolumeNode, ...]]:
    poc_volume = max(histogram)
    nonzero = [value for value in histogram if value > 0]
    if poc_volume <= 0 or not nonzero:
        return (), ()

    # ── 구조 유의성 술어 (C5', 2026-07-26) — 정의·근거는 ``_structure_separation_bins`` 참조 ──
    # abstain 판정은 ``structure_abstained`` 단일 정의를 그대로 쓴다(프로파일 플래그와 노드 발행이
    # 갈리면 "노드는 없는데 abstain 은 아니다" 같은 불가능한 상태가 생긴다).
    if structure_abstained(price_min, price_min + len(histogram) * bin_size, config):
        return (), ()
    separation = peak_separation_bins(len(histogram), price_min, bin_size, config)
    smooth = _smooth(histogram, separation)
    smooth_nonzero = [value for value in smooth if value > 0]
    threshold = config.hvn_mean_factor * sum(smooth_nonzero) / len(smooth_nonzero)
    candidates = []
    for index, value in enumerate(smooth):
        if value < threshold or value <= 0:
            continue
        low = max(0, index - separation)
        high = min(len(smooth), index + separation + 1)
        if value >= max(smooth[low:high]):
            candidates.append(index)

    merged: List[int] = []
    for index in candidates:
        if merged and index - merged[-1] <= separation:
            if smooth[index] > smooth[merged[-1]]:
                merged[-1] = index
        else:
            merged.append(index)

    snapped = []
    for index in merged:
        low = max(0, index - separation)
        high = min(len(histogram), index + separation + 1)
        snapped.append(max(range(low, high), key=lambda item: histogram[item]))
    # 스냅 후 재병합 (B6 이월, 2026-07-28 실측 봉합): 이웃 피크의 스냅 창은 겹칠 수 있어(간격
    # ≤ 2·separation), 병합 술어를 통과한 두 구조가 스냅 후 separation 안쪽 쌍으로 발행되는
    # 우회가 실재했다. 합성 DGP 실측(생산 빈도 아님 — §3-N): 수수료-지배 레짐(3m/5m급 창)에서
    # 멀티피크 히스토그램의 2.6%, legacy-지배 레짐(H1급)에선 0.05%. 위 candidates 병합과 같은
    # greedy·같은 술어를 raw volume 비교로 한 번 더 적용한다 — 더 굵은 쪽이 이기고, greedy 의
    # kept 인덱스는 오른쪽으로만 움직이므로 한 패스로 전 쌍 > separation 이 보장된다(quant 렌즈
    # 증명 확인). 체인 붕괴(≥3 피크 연쇄 병합)의 이론 소거 스팬은 (k-1)·separation 이나 실측
    # 최대는 1·separation(6000 히스토그램 ×3 레짐). 손실 방향은 대칭·순수 차감(살아남는 앵커는
    # 마크에서 멀어지는 쪽으로만 이동 — 트레일/무효화 보수화, 피라미드 room 은 관대화: 렌즈
    # 기록). property lock =
    # tests/auto_trade/structure/test_structure_separation.py::test_snapped_peaks_never_violate_...
    remerged: List[int] = []
    for index in sorted(set(snapped)):
        if remerged and index - remerged[-1] <= separation:
            if histogram[index] > histogram[remerged[-1]]:
                remerged[-1] = index
        else:
            remerged.append(index)
    peaks = remerged

    hvn = tuple(
        VolumeNode(
            price=price_min + (index + 0.5) * bin_size,
            volume=histogram[index],
            volume_share=histogram[index] / poc_volume,
        )
        for index in peaks
    )
    valleys = []
    for left, right in zip(peaks, peaks[1:]):
        if right - left < 2:
            continue
        index = min(range(left + 1, right), key=lambda item: histogram[item])
        valleys.append(
            VolumeNode(
                price=price_min + (index + 0.5) * bin_size,
                volume=histogram[index],
                volume_share=histogram[index] / poc_volume,
            )
        )
    return hvn, tuple(valleys)


def _value_area(
    histogram: Sequence[float], poc_index: int, target_fraction: float
) -> Tuple[int, int]:
    target = sum(histogram) * target_fraction
    accumulated = histogram[poc_index]
    low = high = poc_index
    while accumulated < target and (low > 0 or high < len(histogram) - 1):
        below = histogram[low - 1] if low > 0 else -1.0
        above = histogram[high + 1] if high < len(histogram) - 1 else -1.0
        if below >= above and low > 0:
            low -= 1
            accumulated += histogram[low]
        elif high < len(histogram) - 1:
            high += 1
            accumulated += histogram[high]
        else:
            break
    return low, high


def _shape_facts(
    histogram: Sequence[float],
    hvn: Sequence[VolumeNode],
    lvn: Sequence[VolumeNode],
) -> ProfileShapeFacts:
    total = sum(histogram)
    probabilities = [value / total for value in histogram if value > 0]
    entropy = -sum(probability * math.log(probability) for probability in probabilities)
    entropy_scale = math.log(len(histogram)) if len(histogram) > 1 else 1.0
    normalized_entropy = entropy / entropy_scale if entropy_scale > 0 else 0.0

    center = (len(histogram) - 1) / 2
    denominator = total * max(center, 1.0)
    volume_skew = sum((index - center) * value for index, value in enumerate(histogram)) / denominator
    valley_share = min((node.volume_share for node in lvn), default=1.0)
    return ProfileShapeFacts(
        normalized_entropy=max(0.0, min(1.0, normalized_entropy)),
        volume_skew=max(-1.0, min(1.0, volume_skew)),
        peak_count=len(hvn),
        deepest_valley_share=max(0.0, min(1.0, valley_share)),
    )


def build_volume_profile(
    candles: Sequence[CandleBar],
    *,
    timeframe: str,
    watermark: datetime,
    config: LevelConfig,
) -> Optional[VolumeProfile]:
    series = tuple(candles)
    if not timeframe.strip():
        raise ValueError("timeframe must be non-empty")
    if len(series) < config.minimum_candles:
        return None
    validate_closed_candles(series, watermark=watermark)

    result = _range_overlap_histogram(series, config.profile_bins)
    if result is None:
        return None
    histogram, price_min, bin_size = result
    price_max = price_min + len(histogram) * bin_size
    poc_index = max(range(len(histogram)), key=lambda index: histogram[index])
    low_index, high_index = _value_area(
        histogram, poc_index, config.value_area_fraction
    )
    hvn, lvn = _nodes(histogram, price_min, bin_size, config)
    shape = _shape_facts(histogram, hvn, lvn)
    return VolumeProfile(
        timeframe=timeframe.strip(),
        watermark=watermark,
        poc=price_min + (poc_index + 0.5) * bin_size,
        vah=price_min + (high_index + 1) * bin_size,
        val=price_min + low_index * bin_size,
        hvn=hvn,
        lvn=lvn,
        shape=shape,
        price_min=price_min,
        price_max=price_max,
        bin_size=bin_size,
        histogram=histogram,
        allocation_method="range_overlap_uniform",
        config_fingerprint=config.fingerprint,
        structure_abstained=structure_abstained(price_min, price_max, config),
    )


__all__ = [
    "ProfileShapeFacts",
    "VolumeNode",
    "VolumeProfile",
    "build_volume_profile",
    "structure_abstained",
    "structure_separation_distance",
]
