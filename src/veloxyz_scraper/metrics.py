# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""velo.xyz metric definitions and symbol-payload building.

The velo.xyz API selects the metric to fetch through a single ``symbol`` string whose
parts are separated by ``#``:

    {ticker}#{ex1}#{ex2}#...#{metric-tail}

The structure of the metric tail differs per metric (funding has 5 parts, volume delta 4,
...), so the tail is stored **verbatim** for each metric. Raw price candles are requested without
an exchange list, using just ``symbol={ticker}`` (``payload_tail=None``).

Metrics return rows of different widths (``client._rows_to_df`` detects this automatically):

* **scalar** → ``[timestamp, value]``            (funding_rate, premium, volume delta)
* **OHLC**   → ``[timestamp, open, high, low, close]``        (open_interest)
* **OHLCV**  → ``[timestamp, open, high, low, close, volume]`` (price)

All of them are verified against the real API.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# Default exchange set used for derivatives (futures) aggregation.
DEFAULT_EXCHANGES: list[str] = [
    "binance-futures",
    "bybit",
    "okex-swap",
    "deribit",
    "hyperliquid",
    "binance-coin-margin",
    "bybit-coin-margin",
    "okex-coin-margin",
]

# Exchange set for spot metrics (e.g. spot CVD).
SPOT_EXCHANGES: list[str] = [
    "binance",
    "coinbase",
    "bybit-spot",
    "okex",
]


@dataclass(frozen=True)
class MetricSpec:
    """A metric's symbol-payload tail, value-column name and exchange set."""

    name: str
    """Value-column name for scalar metrics (e.g. ``funding_rate``)."""

    payload_tail: str | None
    """The metric part of the symbol payload. ``None`` means raw price (symbol = ticker)."""

    exchanges: tuple[str, ...] | None = None
    """Exchange set specific to this metric; ``None`` uses :data:`DEFAULT_EXCHANGES`."""

    open_from_prev_close: bool = False
    """If True, on degenerate (``open == close``) OHLC rows ``open`` is derived from the
    previous row's ``close``. velo returns level metrics (e.g. aggregated open interest) as
    a single snapshot at low resolutions, setting ``open=close``; this flag reproduces the
    continuous candles shown on velo's chart (see ``client._fetch_range``)."""

    columns: tuple[str, ...] | None = None
    """Explicit value-column names (excluding timestamp/datetime). If ``None`` the columns
    are auto-detected from the row width (2 -> name, 5 -> OHLC, 6 -> OHLCV). Set it when the
    width alone is ambiguous, e.g. liquidations returns ``[timestamp, short, long]``."""

    endpoint: str = "range"
    """Path under :data:`~veloxyz_scraper.client.API_BASE` that serves this metric. Almost
    every metric comes from ``range``; the options indices (e.g. DVOL) live under
    ``options/range``."""

    exchange_param: str | None = None
    """Pins the ``exchange`` query parameter for metrics published by exactly one venue
    (e.g. DVOL is a Deribit index). When set it overrides the caller's ``exchange``, which
    would otherwise silently return no data."""

    coin_symbol: bool = False
    """If True the symbol is the bare coin (``BTC``) rather than a market ticker
    (``BTCUSDT``); :func:`to_coin_symbol` normalizes whatever the caller passed."""


class Metric(StrEnum):
    """Verified metrics (shortcut names for the CLI and ``get_metric``).

    ``coinbase_premium`` is not a single API metric but a **computed** one
    (coinbase - binance spot price); it is produced by
    :meth:`VeloScraper.get_coinbase_premium` and is not part of :data:`METRICS`.
    """

    price = "price"
    aggregated_funding_rate = "aggregated_funding_rate"
    aggregated_premium = "aggregated_premium"
    aggregated_open_interest = "aggregated_open_interest"
    aggregated_spot_volume_delta = "aggregated_spot_volume_delta"
    aggregated_volume_delta = "aggregated_volume_delta"
    aggregated_liquidations = "aggregated_liquidations"
    dvol = "dvol"
    coinbase_premium = "coinbase_premium"


class Resolution(StrEnum):
    """Candle timeframes as ccxt-style lowercase tokens — the only accepted resolutions.

    These are the exact strings ``get_metric`` and the CLI accept (case-sensitive: ``"1d"``
    is valid, ``"1D"`` is not). Each token maps to a minute count (used for request chunking)
    and to the string velo.xyz's API expects; see :func:`resolve_resolution`.
    """

    m1 = "1m"
    m5 = "5m"
    m15 = "15m"
    m30 = "30m"
    h1 = "1h"
    h2 = "2h"
    h4 = "4h"
    h12 = "12h"
    d1 = "1d"
    w1 = "1w"


# Each resolution token -> (minutes, velo API ``resolution`` param). The minute count drives
# request chunking; the API param is what the endpoint expects (digits for intraday, and the
# uppercase "1D"/"1W" for daily/weekly).
_RESOLUTIONS: dict[str, tuple[int, str]] = {
    "1m": (1, "1"),
    "5m": (5, "5"),
    "15m": (15, "15"),
    "30m": (30, "30"),
    "1h": (60, "60"),
    "2h": (120, "120"),
    "4h": (240, "240"),
    "12h": (720, "720"),
    "1d": (1440, "1D"),
    "1w": (10080, "1W"),
}


def resolve_resolution(resolution: str | Resolution) -> tuple[int, str]:
    """Resolve a resolution token to ``(minutes, velo API param)``.

    Only the lowercase ccxt-style tokens in :class:`Resolution` are valid (case-sensitive).
    Anything else — an ``int``, an uppercase ``"1D"``, or an unknown string — raises
    ``ValueError``.
    """
    if not isinstance(resolution, str):
        valid = ", ".join(_RESOLUTIONS)
        raise ValueError(f"Invalid resolution: {resolution!r}. Use a timeframe string ({valid}).")
    try:
        return _RESOLUTIONS[resolution]
    except KeyError as exc:
        valid = ", ".join(_RESOLUTIONS)
        raise ValueError(
            f"Invalid resolution: {resolution!r}. Valid resolutions: {valid}."
        ) from exc


# Presets verified against the real API.
METRICS: dict[Metric, MetricSpec] = {
    # Raw price candles: the symbol is just the ticker; the exchange is chosen by the
    # `exchange` query param.
    Metric.price: MetricSpec("price", None),
    # NOTE: the metric name inside payload_tail (funding_rate, premium, ...) is the string
    # the velo API expects and MUST NOT change; only our metric/column name (name) carries
    # the "aggregated_" prefix as shown on the website.
    Metric.aggregated_funding_rate: MetricSpec(
        "aggregated_funding_rate",
        "funding_rate#aggregated#Rate (%)#Open Interest Weighted#Average",
    ),
    # "aggregated Premium": OI-weighted, cross-exchange. The tail matches velo.xyz's
    # canonical request exactly (field order: weighting#unit).
    Metric.aggregated_premium: MetricSpec(
        "aggregated_premium",
        "premium#aggregated#Open Interest Weighted#(%)#Average",
    ),
    Metric.aggregated_open_interest: MetricSpec(
        "aggregated_open_interest",
        "open_interest#aggregated#Coins#Candles",
        open_from_prev_close=True,
    ),
    Metric.aggregated_spot_volume_delta: MetricSpec(
        "aggregated_spot_volume_delta",
        "spotvol#aggregated#Coins#Delta",
        exchanges=tuple(SPOT_EXCHANGES),
    ),
    # Per-bar volume delta (buy - sell). "Delta" and "Cumulative Delta" return the same data
    # from the API — the running (cumulative) sum is a UI-only view.
    Metric.aggregated_volume_delta: MetricSpec(
        "aggregated_volume_delta",
        "volume#aggregated#Coins#Delta",
    ),
    # Two values per row: [timestamp, short (green), long (red)].
    Metric.aggregated_liquidations: MetricSpec(
        "aggregated_liquidations",
        "liquidations#aggregated#Coins#Standard",
        columns=("short_liquidations", "long_liquidations"),
    ),
    # Deribit's implied-volatility index, served by a different endpoint (`options/range`)
    # and keyed by the bare coin (`BTC`, `ETH` -- the only two Deribit publishes). Real OHLC,
    # so no degenerate-open fix. History starts 2021-03-31, later than DATA_START_MS.
    Metric.dvol: MetricSpec(
        "dvol",
        None,
        endpoint="options/range",
        exchange_param="deribit",
        coin_symbol=True,
    ),
}

# Quote suffixes stripped when a metric is keyed by the bare coin (BTCUSDT -> BTC).
_QUOTE_SUFFIXES = ("USDT", "USDC", "USD", "PERP")

# Unit tokens that appear in a metric tail and can be toggled via ``unit=``.
_UNIT_TOKENS = ("Coins", "Dollars")


def to_coin_symbol(ticker: str) -> str:
    """Reduce a market ticker to the bare coin symbol (``BTCUSDT`` / ``BTC-USD`` -> ``BTC``).

    Used by metrics with ``coin_symbol=True`` (e.g. DVOL), whose endpoint keys data by coin.
    A ticker that is already a bare coin passes through unchanged.
    """
    upper = ticker.strip().upper()
    upper = upper.split("-", 1)[0]  # Coinbase-style product: BTC-USD -> BTC
    for quote in _QUOTE_SUFFIXES:
        if upper.endswith(quote) and len(upper) > len(quote):
            return upper[: -len(quote)]
    return upper


def apply_unit(payload_tail: str, unit: str) -> str:
    """Swap the Coins/Dollars token in a metric tail to the requested unit.

    Raises ``ValueError`` if ``unit`` is invalid or the metric has no such token
    (e.g. funding_rate / premium are rates and support no coins/dollars unit).
    """
    normalized = unit.strip().capitalize()
    if normalized not in _UNIT_TOKENS:
        raise ValueError(f"Unknown unit: {unit!r}. Use 'coins' or 'dollars'.")
    parts = payload_tail.split("#")
    if not any(part in _UNIT_TOKENS for part in parts):
        raise ValueError(
            f"This metric does not support a coins/dollars unit (tail: {payload_tail!r})."
        )
    return "#".join(normalized if part in _UNIT_TOKENS else part for part in parts)


def resolve_metric(metric: str | Metric | MetricSpec) -> MetricSpec:
    """Resolve a ``str`` / :class:`Metric` / :class:`MetricSpec` input to a ``MetricSpec``."""
    if isinstance(metric, MetricSpec):
        return metric

    # Plain string -> Metric (Metric is already a str, so handle that case first).
    if isinstance(metric, str) and not isinstance(metric, Metric):
        try:
            metric = Metric(metric)
        except ValueError as exc:
            valid = ", ".join(m.value for m in Metric)
            raise ValueError(
                f"Unknown metric: {metric!r}. Valid metrics: {valid}. "
                "For a custom metric, pass a MetricSpec."
            ) from exc

    if isinstance(metric, Metric):
        try:
            return METRICS[metric]
        except KeyError as exc:
            raise ValueError(
                f"{metric.value!r} is not a single API metric (it is a computed metric). "
                "Use the corresponding method instead (e.g. VeloScraper.get_coinbase_premium())."
            ) from exc

    raise TypeError(f"Unsupported metric type: {type(metric)!r}")


def build_symbol_payload(
    ticker: str,
    metric: str | Metric | MetricSpec,
    exchanges: list[str] | None = None,
    unit: str | None = None,
) -> str:
    """Build the full symbol payload from ticker + exchanges + metric tail.

    Exchange precedence: explicitly passed ``exchanges`` > the metric's own ``exchanges`` >
    :data:`DEFAULT_EXCHANGES`. When ``payload_tail is None`` (raw price, DVOL) no exchanges
    are used and the symbol is just the ticker -- reduced to the bare coin first if the spec
    sets ``coin_symbol``. ``unit`` (``"coins"`` / ``"dollars"``) toggles the tail's unit token
    for metrics that have one (open_interest, volume delta, liquidations).
    """
    spec = resolve_metric(metric)
    if spec.payload_tail is None:
        if unit is not None:
            raise ValueError(f"The {spec.name!r} metric has no coins/dollars unit.")
        return to_coin_symbol(ticker) if spec.coin_symbol else ticker
    tail = spec.payload_tail if unit is None else apply_unit(spec.payload_tail, unit)
    resolved = exchanges or (list(spec.exchanges) if spec.exchanges else DEFAULT_EXCHANGES)
    return f"{ticker}#" + "#".join(resolved) + "#" + tail
