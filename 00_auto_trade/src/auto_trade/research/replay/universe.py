"""ReplayUniverse — 여러 데이터셋(심볼)을 **하나의 재생 대상**으로 묶는다 (S04).

리플레이 v1 은 "one dataset = one symbol" 이었다: 드라이버가 데이터셋 하나를 로드하고 그
심볼만 도는 config 를 만들었으므로, RS 선별·동시 후보·포트폴리오 heat·자본 경합처럼 **여러
심볼이 같은 순간에 하나의 계좌를 다투는** 경로는 백테스트에서 한 번도 채점되지 않았다.

이 모듈은 그 묶음의 좌표계만 소유한다 — 판정은 어디에도 없다:

* **provider 라우팅**: `HistoricalTransport` 는 이미 심볼-불가지다(`SeriesKey` 로 라우팅하고
  mapping 또는 **callable provider** 를 받는다, ``transport.py`` ``_as_provider``). 그래서
  transport 를 한 줄도 고치지 않고 :meth:`ReplayUniverse.provider` 하나를 주면 된다.
* **공통 시간축**: 심볼별 봉 close_time 의 **교집합**. 윈도는 자동으로 ``max(start)`` ~
  ``min(end)`` 가 되고(BTC 2021-08 · ETH/SOL/XRP 2021-12 처럼 시작일이 다르다), 한 심볼에만
  있는 봉으로는 전진하지 않는다. **결손을 다른 심볼로 채우지 않는다** — 없는 것은 없는 것이다.
* **이벤트축**: 봉 경계만으로 전진하면 봉 *사이*의 펀딩 정산과 KST 자정이 관측 없이 지나간다
  (스텝이 그 경계와 어긋나는 순간 — 예: 4h 스텝은 15:00 UTC = KST 자정을 넘겨버린다). 그래서
  전진 좌표에 **데이터셋이 실제로 기록한 fundingTime** 과 KST 자정을 합집합으로 얹는다(8h 를
  상수로 지어내지 않는다 — 정산 시각은 아카이브가 말한다).
* **정체(identity)**: 유니버스는 (dataset_id, digest) 정렬 목록의 digest 를 갖고, 규칙 스냅샷
  (exchangeInfo)은 **한 데이터셋의 바이트를 그대로** 고른다(합성 금지 — 아래 선택 규칙).

좌표 규약: 이 모듈이 돌려주는 정수는 전부 드라이버의 **경계 좌표(ms)** 다 — 실제 틱 시각은
``좌표 + 1ms``(``driver._instant``). 봉은 close_time 이 그대로 좌표이고, 시각 ``T`` 의 이벤트는
좌표 ``T - 1`` 이므로 **관측 순간은 정확히 T** 다: 그 틱의 transport 는 ``T`` 이하의 정산을
노출하므로 정산은 *반영된 뒤* 읽힌다(lookahead 아님 — ``T-1ms`` 에 관측한다는 뜻이 아니다).
그래서 8h 정산·KST 자정이 봉 경계와 **정확히 겹칠 때 중복 틱이 생기지 않는다**(5m/15m 스텝에서
정산이 격자 위에 정확히 앉으면 이벤트축이 no-op 이 된다 — 실측은 ms 단위로 흔들린다).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple

from auto_trade.research.replay.dataset import DatasetManifest
from auto_trade.research.replay.loader import LoadedDataset, load_dataset
from auto_trade.research.replay.transport import (
    FUNDING_RATE_SERIES,
    HistoricalDatasetGap,
    SeriesKey,
    # 와이어 ms 타임스탬프 파서는 transport 소유(SSOT): 아카이브의 ``fundingTime`` 은 int 뿐
    # 아니라 문자열·실수 표기로도 실재한다고 transport 가 선언하고 그 규칙으로 시리즈를
    # 정렬한다(``_funding_series``). 유니버스가 같은 파싱을 두 번째로 구현하면 두 좌표계가
    # 갈라진다 — 사설 이름을 그대로 쓰는 이유는 ``transport.py`` 가 이 슬라이스의 무수정
    # 경계라 공개 별칭을 새로 만들지 않기 때문이다.
    _wire_int,
)

logger = logging.getLogger(__name__)

#: KST = UTC+9. 리스크 하루의 경계(``risk/portfolio_reducer`` 의 일 리셋·``infra/kill`` 의
#: 일손실 래치 해제)가 이 자정에 걸린다 — 그래서 전진 좌표가 그 순간을 반드시 밟는다.
_KST = timezone(timedelta(hours=9))


class UniverseRefused(ValueError):
    """유니버스를 구성할 수 없다 — 조용한 부분 구성 대신 큰 실패."""


@dataclass(frozen=True)
class DatasetRef:
    """리포트·run identity 가 인용하는 데이터셋 1건의 정체."""

    dataset_id: str
    digest: str
    symbol: str
    #: 이름(``dataset_id``)을 뺀 **내용** digest — 홀드아웃 봉인의 데이터 축
    #: (``dataset.DatasetManifest.content_digest``). 이름을 바꾼 사본은 이 값이 같다.
    content_digest: str = ""

    def as_document(self) -> Dict[str, str]:
        return {"id": self.dataset_id, "digest": self.digest, "symbol": self.symbol}


def universe_identity(refs: Sequence[DatasetRef]) -> Tuple[str, str]:
    """(universe_id, universe_digest) — 데이터셋 정체만으로 결정된다(벽시계 0).

    배치(``replay/batch.py``)는 데이터셋을 로드하지 않고 manifest 문서만 읽으므로, 같은
    좌표를 두 곳에서 따로 계산하면 배치 파일명과 런 identity 가 갈라진다. 그래서 두 소비자가
    **이 함수 하나**를 부른다(SSOT).

    단일 데이터셋 유니버스의 ``universe_id`` 는 그 ``dataset_id`` 그대로다 — 기존 배치 산출
    경로·데스크 라벨이 그대로 유지된다(호환).
    """
    if not refs:
        raise UniverseRefused("a universe needs at least one dataset")
    ordered = sorted(refs, key=lambda ref: (ref.symbol, ref.dataset_id))
    payload = json.dumps(
        [[ref.dataset_id, ref.digest] for ref in ordered],
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if len(ordered) == 1:
        return ordered[0].dataset_id, digest
    symbols = "+".join(ref.symbol for ref in ordered)
    return f"{symbols}_{digest[:12]}", digest


def universe_data_identity(refs: Sequence[DatasetRef]) -> str:
    """이 유니버스가 여는 **데이터 그 자체**의 정체 — 이름·별칭·경로·캠페인과 무관.

    :func:`universe_identity` 와 왜 다른가: 그쪽은 **run identity** 축이라 데이터셋 이름을
    포함한다(성적표·배치 파일명이 그 이름으로 불린다). 홀드아웃 봉인은 다른 질문을 묻는다 —
    "이 바이트를 이미 열어 봤나". 이름이 열람 권한을 만들면 안 되므로(2026-09-08 검수 S1 #4:
    캠페인 rename·holdout rename·dataset_id 변경 세 경로가 전부 결속 키를 바꿨다) 이 좌표는
    **내용 digest 집합**만으로 선다. 심볼도 넣지 않는다: 심볼은 내용 digest 안에 이미 있다.
    """
    if not refs:
        raise UniverseRefused("a universe needs at least one dataset")
    missing = sorted(ref.dataset_id for ref in refs if not ref.content_digest)
    if missing:
        raise UniverseRefused(
            f"dataset refs carry no content digest: {missing} — the holdout seal key cannot be "
            "built from a name"
        )
    payload = json.dumps(
        sorted(ref.content_digest for ref in refs), separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EventAxis:
    """봉 사이의 전진 좌표를 **종류별로** 나눠 든 것 (드라이버가 합집합으로 얹는다)."""

    #: 데이터셋이 기록한 실제 ``fundingTime`` 에서 온 좌표(8h 상수 격자 아님).
    funding: Tuple[int, ...] = ()
    #: KST 자정 — 리스크 하루의 경계(일 리셋·일손실 래치 해제)가 걸리는 순간.
    midnight: Tuple[int, ...] = ()

    @property
    def coordinates(self) -> Tuple[int, ...]:
        return tuple(sorted(set(self.funding) | set(self.midnight)))


@dataclass(frozen=True)
class ReplayUniverse:
    """한 가상시계 위에서 함께 재생되는 데이터셋들 — 좌표만 소유하고 판정은 없다."""

    datasets: Tuple[LoadedDataset, ...]
    #: exchangeInfo 바이트를 공급한 데이터셋의 id (스냅샷을 실은 데이터셋이 없으면 빈 문자열).
    exchange_info_source: str = ""
    #: 선택된 스냅샷이 규칙을 싣지 않은 유니버스 심볼(있으면 그 심볼만 폴백 표로 내려간다).
    exchange_info_uncovered_symbols: Tuple[str, ...] = ()
    _by_symbol: Dict[str, LoadedDataset] = field(
        default_factory=dict, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if not self.datasets:
            raise UniverseRefused("a universe needs at least one dataset")
        for loaded in self.datasets:
            symbol = loaded.manifest.symbol
            if symbol in self._by_symbol:
                raise UniverseRefused(
                    f"universe carries two datasets for {symbol} "
                    f"({self._by_symbol[symbol].manifest.dataset_id} and "
                    f"{loaded.manifest.dataset_id}) — one symbol is served by one dataset"
                )
            self._by_symbol[symbol] = loaded

    # -- identity ------------------------------------------------------------

    @property
    def refs(self) -> Tuple[DatasetRef, ...]:
        return tuple(
            DatasetRef(
                dataset_id=loaded.manifest.dataset_id,
                digest=loaded.manifest.digest,
                symbol=loaded.manifest.symbol,
                content_digest=loaded.manifest.content_digest,
            )
            for loaded in self.datasets
        )

    @property
    def universe_id(self) -> str:
        return universe_identity(self.refs)[0]

    @property
    def universe_digest(self) -> str:
        return universe_identity(self.refs)[1]

    @property
    def symbols(self) -> Tuple[str, ...]:
        """정렬된 심볼 열 — 입력 순서가 결과를 바꾸지 않게 하는 첫 좌표."""
        return tuple(sorted(self._by_symbol))

    @property
    def intervals(self) -> Tuple[str, ...]:
        """전 데이터셋이 **공통으로** 싣는 kline interval (한 심볼만 가진 것은 스텝이 될 수 없다)."""
        common: Optional[set] = None
        for loaded in self.datasets:
            owned = set(loaded.manifest.intervals)
            common = owned if common is None else (common & owned)
        return tuple(sorted(common or set()))

    @property
    def exchange_info(self) -> Optional[str]:
        """유니버스가 서빙할 거래소 규칙 스냅샷의 와이어 텍스트(없으면 ``None``)."""
        if not self.exchange_info_source:
            return None
        for loaded in self.datasets:
            if loaded.manifest.dataset_id == self.exchange_info_source:
                return loaded.exchange_info
        return None

    @property
    def unloaded_series(self) -> Tuple[str, ...]:
        """어느 데이터셋에서든 로더가 싣지 않은 시리즈 이름(리포트 인용)."""
        names: set = set()
        for loaded in self.datasets:
            names.update(loaded.unloaded_series)
        return tuple(sorted(names))

    # -- serving -------------------------------------------------------------

    def provider(self, key: SeriesKey) -> Sequence[object]:
        """``HistoricalTransport`` provider 계약 — 심볼로 데이터셋을 고르고 그대로 위임한다."""
        loaded = self._by_symbol.get(key.symbol)
        if loaded is None:
            raise HistoricalDatasetGap(
                f"universe carries no dataset for {key.symbol} "
                f"(symbols: {', '.join(self.symbols)})"
            )
        return loaded.provider(key)

    # -- time axis -----------------------------------------------------------

    def bar_close_times(self, interval: str) -> Tuple[int, ...]:
        """전 심볼이 **함께 가진** 봉 close_time(ms) 오름차순 = 공통 전진 좌표.

        교집합이므로 창은 자동으로 ``max(start)`` ~ ``min(end)`` 가 되고, 한 심볼에만 있는 봉은
        전진 좌표가 되지 않는다(그 순간의 타 심볼 프레임을 지어내야 하기 때문). 교집합이 어느
        데이터셋의 자체 축보다 짧아지면 **몇 개가 왜 빠졌는지 로그로 말한다**(조용한 축소 금지).
        """
        common: Optional[set] = None
        owned_counts: Dict[str, int] = {}
        for loaded in self.datasets:
            closes = set(loaded.bar_close_times(interval))
            owned_counts[loaded.manifest.symbol] = len(closes)
            common = closes if common is None else (common & closes)
        shared = tuple(sorted(common or set()))
        for symbol, count in sorted(owned_counts.items()):
            if count != len(shared):
                logger.info(
                    "replay universe: %s carries %d %s bars but the shared axis has %d "
                    "(bars outside the common window or absent for a peer are NOT replayed "
                    "and are NOT filled from another symbol)",
                    symbol,
                    count,
                    interval,
                    len(shared),
                )
        return shared

    def event_boundaries(self, *, start_ms: int, end_ms: int) -> "EventAxis":
        """봉 사이에 숨는 순간들의 전진 좌표 — 펀딩 정산 ∪ KST 자정 (``[start_ms, end_ms]`` 안).

        좌표 규약은 모듈 docstring 그대로다(시각 ``T`` → 좌표 ``T-1``, 그래서 실제 틱 시각은
        정확히 ``T`` = **정산이 노출된 뒤** — lookahead 가 아니다). 봉 경계와 겹치는 이벤트는
        드라이버의 합집합에서 그대로 흡수되므로 중복 틱이 생기지 않는다.

        종류를 갈라서 돌려주는 이유: 리포트가 "이 런의 축에 정산 좌표가 몇 개 실렸나"를 말해야
        한다(채택 수를 세지 않으면 파서가 한 행도 못 읽어도 성적표는 똑같이 조용하다).
        """
        if end_ms < start_ms:
            raise UniverseRefused("event window end precedes its start")
        funding = sorted(
            {
                instant_ms - 1
                for instant_ms in self._funding_times()
                if start_ms <= instant_ms - 1 <= end_ms
            }
        )
        midnight = _kst_midnight_coordinates(start_ms, end_ms)
        return EventAxis(funding=tuple(funding), midnight=tuple(midnight))

    def _funding_times(self) -> Tuple[int, ...]:
        """데이터셋이 실제로 기록한 정산 시각(ms) 전량 — 주기를 상수로 지어내지 않는다.

        파싱은 transport 와 같은 규칙(``_wire_int``)이고, 못 읽는 행은 **크게 실패**한다: 구판은
        ``isinstance(stamp, int)`` 만 채택해서 아카이브가 실제로 싣는 문자열/실수 표기를 조용히
        버렸다 — 그러면 정산 좌표가 0개인 런이 "정산이 봉 경계와 겹쳤다"와 구분되지 않는다
        (조용한 축소 = 거짓 정상).
        """
        stamps: set = set()
        for loaded in self.datasets:
            key = SeriesKey(FUNDING_RATE_SERIES, loaded.manifest.symbol)
            for index, row in enumerate(loaded.provider(key)):
                try:
                    stamps.add(_wire_int(row["fundingTime"]))  # type: ignore[index]
                except (KeyError, TypeError, ValueError) as error:
                    raise UniverseRefused(
                        f"{loaded.manifest.dataset_id} fundingRate row {index} carries an "
                        f"unreadable fundingTime ({row!r}) — the settlement axis cannot be "
                        f"built from a row the transport itself would parse: {error}"
                    ) from error
        return tuple(sorted(stamps))


def _kst_midnight_coordinates(start_ms: int, end_ms: int) -> Tuple[int, ...]:
    """``[start_ms, end_ms]`` 안의 KST 자정 전진 좌표(자정 시각 − 1ms)."""
    day = datetime.fromtimestamp(start_ms / 1000.0, tz=timezone.utc).astimezone(_KST).date()
    coordinates = []
    while True:
        midnight = datetime(day.year, day.month, day.day, tzinfo=_KST)
        coordinate = int(midnight.timestamp() * 1000) - 1
        if coordinate > end_ms:
            break
        if coordinate >= start_ms:
            coordinates.append(coordinate)
        day = day + timedelta(days=1)
    return tuple(coordinates)


# ── 로드 ──────────────────────────────────────────────────────────────────────────
def dataset_directories(
    dataset_dirs: str | Path | Iterable[str | Path],
) -> Tuple[Path, ...]:
    """호출자가 준 것을 디렉터리 열로 정규화한다 — 디렉터리 하나 = 길이 1 유니버스.

    드라이버와 배치가 같은 어휘를 쓰도록 여기에 둔다(두 진입점이 다른 규칙을 갖는 이원화 금지).
    """
    if isinstance(dataset_dirs, (str, Path)):
        return (Path(dataset_dirs),)
    directories = tuple(Path(item) for item in dataset_dirs)
    if not directories:
        raise UniverseRefused("a universe needs at least one dataset directory")
    duplicates = sorted({str(item) for item in directories if directories.count(item) > 1})
    if duplicates:
        raise UniverseRefused(f"the same dataset directory was listed twice: {duplicates}")
    return directories


def manifest_refs(
    dataset_dirs: str | Path | Iterable[str | Path],
) -> Tuple[DatasetRef, ...]:
    """데이터셋 **정체만** 읽는다 — 시리즈 바이트는 열지 않는다 (정렬 = 유니버스와 동일 규칙).

    두 소비자가 이 함수 하나를 쓴다: 배치는 애초에 데이터셋을 로드하지 않고, 드라이버의 연구
    계보 게이트(``_bind_trial_lineage``)는 **로드 전에** 유니버스 digest 를 알아야 한다("홀드아웃
    1회"는 열람 자체를 막는 규율이라 로드 후 거절은 이미 늦다). 문서의 ``digest`` 는 manifest 가
    스스로 계산해 적은 값이고 로더가 읽는 값과 같다(2026-09-08 실측 대조).

    문서를 그대로 믿지 않는다: :meth:`DatasetManifest.from_document` 로 세워 기록된 ``digest``
    를 **재계산과 대조**하고(불일치면 ``DatasetIntegrityError``), 봉인 키가 쓰는 내용 digest 도
    거기서 다시 계산한다 — manifest 의 자기보고 값이 결속 키를 바꿀 수 없다(검수 S3 #13).
    """
    directories = dataset_directories(dataset_dirs)
    manifests = [
        DatasetManifest.from_document(
            json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        )
        for directory in directories
    ]
    return tuple(
        sorted(
            (
                DatasetRef(
                    dataset_id=manifest.dataset_id,
                    digest=manifest.digest,
                    symbol=manifest.symbol,
                    content_digest=manifest.content_digest,
                )
                for manifest in manifests
            ),
            key=lambda ref: (ref.symbol, ref.dataset_id),
        )
    )


def load_universe(dataset_dirs: str | Path | Iterable[str | Path]) -> ReplayUniverse:
    """데이터셋 디렉터리들을 읽어 하나의 유니버스로 묶는다 (체크섬 재대조는 로더가 한다)."""
    directories = list(dataset_directories(dataset_dirs))
    loaded = [load_dataset(directory) for directory in directories]
    loaded.sort(key=lambda item: (item.manifest.symbol, item.manifest.dataset_id))
    source, uncovered = _resolve_exchange_info(loaded)
    universe = ReplayUniverse(
        datasets=tuple(loaded),
        exchange_info_source=source,
        exchange_info_uncovered_symbols=uncovered,
    )
    logger.info(
        "replay universe: %s (%d dataset(s), exchange_info=%s)",
        universe.universe_id,
        len(universe.datasets),
        source or "absent",
    )
    return universe


def _resolve_exchange_info(
    datasets: Sequence[LoadedDataset],
) -> Tuple[str, Tuple[str, ...]]:
    """규칙 스냅샷 선택 규칙 — **가장 이른 ``serverTime``** 의 데이터셋 하나(합성 금지).

    왜 병합이 아니라 선택인가: transport 는 스냅샷 바이트를 ``/fapi/v1/exchangeInfo`` 응답
    몸통으로 **그대로** 되돌려준다(재직렬화 0). 데이터셋별 심볼 필터를 병합하면 거래소가 한
    번도 낸 적 없는 합성 문서가 되어 fidelity 등급(``SNAPSHOT_AT_DOWNLOAD`` = "빌드 시점의
    실제 응답")이 거짓말이 된다. 실측(2026-09-08): BTC·ETH 5년 데이터셋의 스냅샷은 둘 다
    **전 거래소 865 심볼**을 싣고 sha 만 다르다(취득 시각 4시간 차) — 병합이 얻는 것은 0 이고
    잃는 것은 등급의 진실성이다.

    왜 '가장 이른' 쪽인가: 등급 note 가 인용하는 한계는 "창이 끝난 뒤 N일에 찍힌 규칙"이므로,
    **재생 창에 가장 가까운** 스냅샷이 그 한계를 가장 작게 만든다. 단 그 '가장 가깝다'는 후보
    스냅샷이 전부 재생 창 **뒤**에 찍혔을 때만 참이다(2026-09-08 검수 지적) — 창 안·창 앞에
    찍힌 스냅샷이 섞이면 이 규칙은 여전히 결정론적이지만 '가장 가까운'이라는 주장은 성립하지
    않는다. 그래서 리포트는 등급이 아니라 **실제 일수**(``snapshot_gap_days``)를 싣고, 그 일수는
    manifest 종료일이 아니라 **이 런이 실제로 재생한 창의 끝**으로 잰다(``driver._fidelity``).
    ``serverTime`` 이 없는 스냅샷은 정렬 꼬리로 밀고 dataset_id 로 결정론을 유지한다.

    선택된 스냅샷이 어떤 유니버스 심볼의 규칙을 싣지 않으면 그 심볼만 조립이 실측 폴백(최소치
    상향 편향)으로 내려가므로, 그 사실을 돌려주어 리포트가 말하게 한다(조용한 폴백 금지).
    """
    candidates = []
    for loaded in datasets:
        if not loaded.exchange_info:
            continue
        # FAIL-CLOSED (2렌즈 검수 S2): 구판은 파싱 실패를 ``symbols=set()`` 로 삼켰다 — 그러면
        # 손상 스냅샷이 "심볼을 하나도 안 싣는 정상 스냅샷"으로 승격돼 (a) 선택 후보가 되고
        # (b) 전 심볼이 미커버로 내려가 조용히 폴백 편향 사이징이 된다. 스냅샷은 로더가
        # 체크섬까지 대조한 바이트이므로, 읽히지 않는다는 것은 데이터셋이 깨졌다는 뜻이다.
        try:
            document = json.loads(loaded.exchange_info)
            server_time = document.get("serverTime")
            symbols = {
                str(entry.get("symbol"))
                for entry in document.get("symbols") or ()
                if isinstance(entry, Mapping)
            }
        except (ValueError, AttributeError, TypeError) as error:
            raise UniverseRefused(
                f"{loaded.manifest.dataset_id} carries an exchangeInfo snapshot that cannot be "
                f"read as the venue's own response ({type(error).__name__}: {error}) — a corrupt "
                f"snapshot must not degrade into a silent MEASURED_FALLBACK_BIASED run"
            ) from error
        candidates.append(
            (
                0 if isinstance(server_time, int) else 1,
                server_time if isinstance(server_time, int) else 0,
                loaded.manifest.dataset_id,
                symbols,
            )
        )
    if not candidates:
        return "", ()
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _, _, dataset_id, covered = candidates[0]
    uncovered = tuple(
        sorted(
            loaded.manifest.symbol
            for loaded in datasets
            if loaded.manifest.symbol not in covered
        )
    )
    if uncovered:
        logger.warning(
            "replay universe: the exchangeInfo snapshot from %s carries no rules for %s — "
            "those symbols fall back to the measured table with UPWARD-BIASED minimums "
            "(app/venue_bracket.py)",
            dataset_id,
            ", ".join(uncovered),
        )
    return dataset_id, uncovered


__all__ = [
    "DatasetRef",
    "EventAxis",
    "ReplayUniverse",
    "UniverseRefused",
    "dataset_directories",
    "load_universe",
    "manifest_refs",
    "universe_identity",
]
