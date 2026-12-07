# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""velo.xyz scraper client.

Features:
* Shared Session + timeout + retry/backoff (via ``_http``).
* begin/end validation and sensible defaults.
* Incremental checkpoint writing + resume (an interrupted fetch continues where it stopped).
* Generic ``get_metric`` (aggregated_funding_rate, aggregated_premium, ...) with variable
  column-width support (scalar and OHLC metrics).
* Optional tqdm progress bar.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import requests
from tqdm import tqdm

from veloxyz_scraper._http import (
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_TIMEOUT,
    get_json,
    make_session,
)
from veloxyz_scraper.metrics import (
    Metric,
    MetricSpec,
    Resolution,
    build_symbol_payload,
    resolve_metric,
    resolve_resolution,
)

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
# Base of the free velo.xyz chart API (range + discovery endpoints live here).
API_BASE = "https://velo.xyz/api/m/"
# Max candles the endpoint returns per request. This is a HARD server-side limit: requesting
# more than 450 returns HTTP 400 (verified), so chunks cannot be enlarged to speed up.
MAX_BARS_PER_REQUEST = 450
# Default pause between consecutive requests, to stay under rate limits (seconds).
DEFAULT_REQUEST_PAUSE = 0.15
# Default exchange for raw price candles (used by metrics whose symbol has no exchange list).
DEFAULT_EXCHANGE_PARAM = "binance-futures"
# Path under API_BASE that serves most metrics; MetricSpec.endpoint can point elsewhere.
DEFAULT_ENDPOINT = "range"
# The degenerate-OHLC (open==close) open fix is applied only BELOW this resolution.
# At 120+ velo returns real OHLC; we leave it alone to avoid corrupting a coincidental
# open==close.
RECONSTRUCT_OPEN_MAX_MINUTES = 120
# velo.xyz data starts at 2021-01-01 00:00:00 UTC; earlier begins are clamped to this.
DATA_START_MS = 1_609_459_200_000
# velo only serves roughly this many candles of history PER RESOLUTION; anything older is
# refused with HTTP 400. Measured 2026-12 at ~2006 hourly bars, so this is an approximate
# floor used to explain the rejection, not to pre-reject requests. Because it counts bars,
# a coarser resolution reaches much further back: ~83 days at '1h', ~5 years at '1d'.
MAX_LOOKBACK_BARS = 2000

DateLike = int | str | datetime
# A resolution accepted by the public API: a Resolution enum member or its str value.
ResolutionLike = Resolution | str
# A velo API "arr" row: [timestamp, value, ...] (timestamp in seconds; treated as float).
Row = list[float]


class VeloScraper:
    """Client that fetches data from the velo.xyz time-series API."""

    def __init__(
        self,
        *,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        request_pause: float = DEFAULT_REQUEST_PAUSE,
        api_base: str = API_BASE,
    ) -> None:
        self.api_base = api_base
        self.base_url = api_base + "range"
        self.headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "application/json",
        }
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.request_pause = request_pause
        # requests.Session is not thread-safe; give each thread its own (created lazily).
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        """A per-thread ``requests.Session`` (one VeloScraper is safe across threads)."""
        session = getattr(self._local, "session", None)
        if session is None:
            session = make_session(self.headers)
            self._local.session = session
        return session

    # ------------------------------------------------------------------ #
    # Time helpers
    # ------------------------------------------------------------------ #
    def _convert_to_timestamp_ms(self, date_val: DateLike) -> int:
        """Convert an int (epoch s/ms), date string, or datetime to epoch ms.

        Naive inputs are interpreted as **UTC** (both the string branch via pandas and the
        datetime branch below), so the same wall-clock input yields the same result on any
        machine regardless of its local timezone.
        """
        if isinstance(date_val, bool):  # bool is a subclass of int; don't let it pass
            raise ValueError("Unsupported date format!")
        if isinstance(date_val, int):
            # Heuristic: values above ~10^10 are already ms, otherwise seconds. (Given the
            # 2021-01-01 data-start clamp, the sub-1970 ambiguity never matters in practice.)
            return date_val if date_val > 10_000_000_000 else date_val * 1000
        elif isinstance(date_val, str):
            dt = pd.to_datetime(date_val)  # naive strings are treated as UTC by pandas
            return int(dt.timestamp() * 1000)
        elif isinstance(date_val, datetime):
            # A naive datetime would otherwise be read as local time; pin it to UTC.
            if date_val.tzinfo is None:
                date_val = date_val.replace(tzinfo=UTC)
            return int(date_val.timestamp() * 1000)
        else:
            raise ValueError("Unsupported date format!")

    def _resolve_range(
        self,
        begin: DateLike | None,
        end: DateLike | None,
        last: int | None = None,
        resolution_minutes: int | None = None,
    ) -> tuple[int, int]:
        """Convert begin/end to ms; apply sensible defaults for None/last.

        Returns ``(begin_ms, end_ms)`` where both are **bar opens on the resolution grid**:
        ``begin_ms`` is the open of the first bar to include and ``end_ms`` the open of the
        **last** bar to include (an inclusive, closed window). Both are obtained by flooring,
        so the bars *containing* the requested begin/end are included and re-resolving an
        already-resolved pair is a no-op (``get_coinbase_premium`` relies on that).

        If ``last`` is given, the window is the N most recent bars ending at the bar that
        contains ``end``. It cannot be combined with ``begin``; turning a candle count into a
        duration needs ``resolution_minutes``. However begin is resolved, it is clamped to the
        data start (2021-01-01 UTC, :data:`DATA_START_MS`).
        """
        if end is None:
            end_ms = int(pd.Timestamp.now(tz="UTC").timestamp() * 1000)
        else:
            end_ms = self._convert_to_timestamp_ms(end)

        if last is not None:
            if begin is not None:
                raise ValueError("'begin' and 'last' cannot be used together.")
            last_bars = int(last)
            if last_bars <= 0:
                raise ValueError(f"'last' must be a positive candle count: {last!r}")
            if resolution_minutes is None:  # internal guard; public paths always pass it
                raise ValueError("resolution is required when using 'last'.")
            step_ms = resolution_minutes * 60 * 1000
            # The last candle is the bar that CONTAINS `end` — its open on the grid (the
            # current, in-progress bar when `end` defaults to now). `last` counts back
            # inclusive of that bar, so N candles start (N-1) steps before its open.
            last_open = end_ms - (end_ms % step_ms)
            begin_ms = last_open - (last_bars - 1) * step_ms
            end_ms = last_open
        elif begin is None:
            begin_ms = end_ms - 30 * 24 * 60 * 60 * 1000  # default: last 30 days
        else:
            begin_ms = self._convert_to_timestamp_ms(begin)

        # Snap both ends down to the resolution grid, so each becomes the open of the bar that
        # contains it and the window is closed on both sides. (velo's endpoint itself is
        # half-open -- begin <= open < end -- which `_fetch_range` accounts for when fetching.)
        if resolution_minutes is not None:
            step_ms = resolution_minutes * 60 * 1000
            begin_ms -= begin_ms % step_ms
            end_ms -= end_ms % step_ms

        # velo data starts at 2021-01-01; clamp earlier requests to it.
        if begin_ms < DATA_START_MS:
            logger.info("begin was clamped to the start of velo data (2021-01-01 UTC).")
            begin_ms = DATA_START_MS

        # begin == end is a valid single-bar window (e.g. last=1).
        if begin_ms > end_ms:
            raise ValueError(
                f"begin ({pd.to_datetime(begin_ms, unit='ms')}) "
                f"must not be after end ({pd.to_datetime(end_ms, unit='ms')})."
            )
        return begin_ms, end_ms

    @staticmethod
    def _resolution_param(resolution: ResolutionLike) -> str:
        """Return the string form the API expects ('1h' -> '60', '1d' -> '1D')."""
        return resolve_resolution(resolution)[1]

    @staticmethod
    def _resolution_minutes(resolution: ResolutionLike) -> int:
        """Return the resolution in minutes (used for chunk math)."""
        return resolve_resolution(resolution)[0]

    # ------------------------------------------------------------------ #
    # HTTP + DataFrame helpers
    # ------------------------------------------------------------------ #
    def _fetch_chunk(
        self,
        symbol_payload: str,
        resolution: ResolutionLike,
        begin: int,
        end: int,
        exchange: str = DEFAULT_EXCHANGE_PARAM,
        endpoint: str = DEFAULT_ENDPOINT,
    ) -> list[Row]:
        """Make an API request for a single time range (with retry/backoff)."""
        params = {
            "exchange": exchange,
            "symbol": symbol_payload,
            "resolution": self._resolution_param(resolution),
            "begin": begin,
            "end": end,
        }
        try:
            data = get_json(
                self.session,
                self.api_base + endpoint,
                params,
                timeout=self.timeout,
                max_attempts=self.max_attempts,
            )
        except requests.HTTPError as exc:
            self._explain_lookback_rejection(exc, resolution, begin)
            raise
        if not isinstance(data, dict) or "arr" not in data:
            # An error payload ({"error": ...}) or unexpected shape — don't mask it as
            # "no data".
            logger.warning("Unexpected response shape (no 'arr'): %.200s", data)
            return []
        return data["arr"]

    @classmethod
    def _explain_lookback_rejection(
        cls, exc: requests.HTTPError, resolution: ResolutionLike, begin_ms: int
    ) -> None:
        """Re-raise a deep-history HTTP 400 as a ValueError that says what went wrong.

        velo caps history at roughly :data:`MAX_LOOKBACK_BARS` candles per resolution. The
        raw rejection is a bare 400 with no body, so without this the caller just sees an
        ``HTTPError`` and a very long URL. Any other 400 is left alone for the caller to see.
        """
        response = exc.response
        if response is None or response.status_code != 400:
            return
        step_ms = cls._resolution_minutes(resolution) * 60 * 1000
        horizon_ms = int(time.time() * 1000) - MAX_LOOKBACK_BARS * step_ms
        if begin_ms >= horizon_ms:
            return  # a 400 from something else; don't mislabel it
        days = MAX_LOOKBACK_BARS * step_ms / 86_400_000
        raise ValueError(
            f"velo serves only about the last {MAX_LOOKBACK_BARS} candles per resolution. "
            f"At {str(resolution)!r} that reaches back roughly {days:.0f} day(s), to "
            f"{pd.to_datetime(horizon_ms, unit='ms'):%Y-%m-%d}, but this request starts at "
            f"{pd.to_datetime(begin_ms, unit='ms'):%Y-%m-%d} and was refused (HTTP 400). "
            "Use a coarser resolution to reach further back, or a later begin."
        ) from exc

    @staticmethod
    def _rows_to_df(
        rows: list[Row], value_column: str, value_columns: list[str] | None = None
    ) -> pd.DataFrame:
        """Convert API rows into a normalized DataFrame.

        ``value_columns`` gives explicit names for the value columns (excluding timestamp)
        and overrides width detection — used when the width alone is ambiguous (e.g.
        liquidations = ``[timestamp, short, long]``). Otherwise the width is auto-detected:
        * 2 cols → ``[timestamp, <value_column>]`` (scalar metric)
        * 5 cols → ``[timestamp, open, high, low, close]`` (OHLC metric)
        * 6 cols → ``[timestamp, open, high, low, close, volume]`` (OHLCV / price)
        * other  → ``[timestamp, <value_column>_1, ...]`` (unknown width)
        """
        if not rows:
            cols = value_columns if value_columns is not None else [value_column]
            return pd.DataFrame(columns=["datetime", "timestamp", *cols])

        width = len(rows[0])
        if value_columns is not None:
            if len(value_columns) != width - 1:
                raise ValueError(
                    f"Expected {len(value_columns)} value column(s) {value_columns} "
                    f"but the API returned {width - 1}."
                )
            value_cols = list(value_columns)
        elif width == 2:
            value_cols = [value_column]
        elif width == 5:
            value_cols = ["open", "high", "low", "close"]
        elif width == 6:
            value_cols = ["open", "high", "low", "close", "volume"]
        else:
            value_cols = [f"{value_column}_{i}" for i in range(1, width)]

        df = pd.DataFrame(rows, columns=["timestamp", *value_cols])
        # Insert datetime at position 0 -> column order [datetime, timestamp, *value_cols].
        df.insert(0, "datetime", pd.to_datetime(df["timestamp"], unit="s"))
        return df

    @staticmethod
    def _append_checkpoint(
        path: Path, rows: list[Row], value_column: str, value_columns: list[str] | None = None
    ) -> None:
        """Append the received chunk to the checkpoint file (crash safety)."""
        df = VeloScraper._rows_to_df(rows, value_column, value_columns)
        if df.empty:
            return
        header = not path.exists()
        df.to_csv(path, mode="a", header=header, index=False)

    @staticmethod
    def _atomic_write_csv(df: pd.DataFrame, path: Path) -> None:
        """Write a CSV atomically (temp file + os.replace) so a crash mid-write cannot
        destroy the checkpoint that resume depends on."""
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        df.to_csv(tmp, index=False)
        os.replace(tmp, path)

    # ------------------------------------------------------------------ #
    # Checkpoint identity (a sidecar meta file guards against reusing a
    # checkpoint written for a different metric / resolution / exchange)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _checkpoint_meta_path(checkpoint_path: Path) -> Path:
        return checkpoint_path.with_name(checkpoint_path.name + ".meta.json")

    def _checkpoint_identity(
        self,
        symbol_payload: str,
        resolution: ResolutionLike,
        exchange: str,
        endpoint: str = DEFAULT_ENDPOINT,
    ) -> dict[str, str]:
        return {
            "symbol": symbol_payload,
            "resolution": self._resolution_param(resolution),
            "exchange": exchange,
            "endpoint": endpoint,
        }

    def _write_checkpoint_meta(
        self,
        checkpoint_path: Path,
        symbol_payload: str,
        resolution: ResolutionLike,
        exchange: str,
        endpoint: str = DEFAULT_ENDPOINT,
    ) -> None:
        identity = self._checkpoint_identity(symbol_payload, resolution, exchange, endpoint)
        self._checkpoint_meta_path(checkpoint_path).write_text(
            json.dumps(identity, indent=2), encoding="utf-8"
        )

    def _validate_checkpoint_meta(
        self,
        checkpoint_path: Path,
        symbol_payload: str,
        resolution: ResolutionLike,
        exchange: str,
        endpoint: str = DEFAULT_ENDPOINT,
    ) -> None:
        """Fail loudly if an existing checkpoint was written for a different request."""
        meta_path = self._checkpoint_meta_path(checkpoint_path)
        if not meta_path.exists():
            logger.warning(
                "Checkpoint %s has no metadata; cannot verify it matches this request.",
                checkpoint_path,
            )
            return
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("Could not read checkpoint metadata %s; skipping validation.", meta_path)
            return
        expected = self._checkpoint_identity(symbol_payload, resolution, exchange, endpoint)
        # Files written before options metrics existed carry no "endpoint" key; treat them as
        # the default endpoint so they keep validating instead of looking like a mismatch.
        legacy_defaults = {"endpoint": DEFAULT_ENDPOINT}
        mismatched = {
            k: {"file": meta.get(k, legacy_defaults.get(k)), "requested": v}
            for k, v in expected.items()
            if meta.get(k, legacy_defaults.get(k)) != v
        }
        if mismatched:
            raise ValueError(
                f"Checkpoint {checkpoint_path} was written for a different request "
                f"({mismatched}). Use a different checkpoint path or delete the existing file."
            )

    # ------------------------------------------------------------------ #
    # Core fetch loop
    # ------------------------------------------------------------------ #
    def _fetch_range(
        self,
        symbol_payload: str,
        resolution: ResolutionLike,
        begin_ms: int,
        end_ms: int,
        *,
        value_column: str,
        value_columns: list[str] | None = None,
        exchange: str = DEFAULT_EXCHANGE_PARAM,
        endpoint: str = DEFAULT_ENDPOINT,
        checkpoint: str | Path | None = None,
        progress: bool = False,
        open_from_prev_close: bool = False,
    ) -> pd.DataFrame:
        """Fetch the requested [begin, end] window and return it complete.

        The returned frame is always exactly the requested window. When ``checkpoint`` is
        given it acts as an accumulating cache: only the missing head (before the cached
        range) and/or tail (from the cached last bar onward, re-fetching that possibly-partial
        bar) are fetched, and the file keeps the union of everything fetched. A sidecar
        ``.meta.json`` guards against reusing a checkpoint written for a different request.
        ``progress=True`` shows a tqdm bar; ``open_from_prev_close=True`` reconstructs
        degenerate OHLC opens.
        """
        resolution_minutes = self._resolution_minutes(resolution)
        step_ms = resolution_minutes * 60 * 1000
        chunk_size_ms = MAX_BARS_PER_REQUEST * step_ms
        # The endpoint is half-open (returns bars with begin <= open < end) while `end_ms` is
        # the open of the last bar we want, so fetching must run one step past it.
        fetch_end_ms = end_ms + step_ms

        checkpoint_path = Path(checkpoint) if checkpoint is not None else None
        existing: pd.DataFrame | None = None

        # By default fetch the whole window; with a checkpoint, fetch only what's missing.
        ranges: list[tuple[int, int]] = [(begin_ms, fetch_end_ms)]
        if checkpoint_path is not None and checkpoint_path.exists():
            self._validate_checkpoint_meta(
                checkpoint_path, symbol_payload, resolution, exchange, endpoint
            )
            existing = pd.read_csv(checkpoint_path)
            if not existing.empty and "timestamp" in existing.columns:
                cached = existing["timestamp"].to_numpy()
                e_first, e_last = int(cached.min()) * 1000, int(cached.max()) * 1000
                ranges = []
                if begin_ms < e_first:
                    # Backfill the missing head; e_first is already cached, so it is the
                    # half-open upper bound here (no need to re-fetch it).
                    ranges.append((begin_ms, e_first))
                if end_ms > e_last:
                    ranges.append((e_last, fetch_end_ms))  # forward tail (re-fetch the last bar)
                logger.info(
                    "Found checkpoint (%d rows, %s..%s); %d range(s) to fetch.",
                    len(existing),
                    pd.to_datetime(e_first, unit="ms"),
                    pd.to_datetime(e_last, unit="ms"),
                    len(ranges),
                )

        # Expand the ranges into chunks of at most MAX_BARS_PER_REQUEST candles.
        chunks: list[tuple[int, int]] = []
        for range_begin, range_end in ranges:
            cursor = range_begin
            while cursor < range_end:
                chunk_end = min(cursor + chunk_size_ms, range_end)
                chunks.append((cursor, chunk_end))
                cursor = chunk_end

        all_rows: list[Row] = []
        logger.info("Fetching the time range in %d chunk(s)...", len(chunks))
        iterator = tqdm(chunks, disable=not progress, unit="chunk", desc="velo")
        for i, (chunk_begin, chunk_end) in enumerate(iterator):
            # Pause BETWEEN requests for rate limiting (no needless wait on the first one).
            if i > 0:
                time.sleep(self.request_pause)

            chunk_data = self._fetch_chunk(
                symbol_payload, resolution, chunk_begin, chunk_end, exchange, endpoint
            )
            if chunk_data:
                all_rows.extend(chunk_data)
                if checkpoint_path is not None:
                    self._append_checkpoint(
                        checkpoint_path, chunk_data, value_column, value_columns
                    )

        df_new = self._rows_to_df(all_rows, value_column, value_columns)
        if existing is not None and not existing.empty:
            df = pd.concat([existing, df_new], ignore_index=True)
        else:
            df = df_new

        if df.empty:
            logger.warning("No data found in the requested range.")
            return df

        # Remove overlaps at chunk boundaries. keep="last" so a re-fetched (fresh) bar wins
        # over a stale partial copy carried over from a previous checkpoint.
        df = (
            df.drop_duplicates(subset=["timestamp"], keep="last")
            .sort_values("timestamp")
            .reset_index(drop=True)
        )
        # Concatenating CSV-read rows with fresh ones can make `datetime` an object column;
        # recompute it from `timestamp` so the dtype is always datetime64.
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s")

        # Degenerate-OHLC fix: velo returns level metrics (e.g. aggregated open interest)
        # as a single snapshot at low resolutions, setting open=close. To match velo's own
        # chart we derive open from the previous close, but only on DEGENERATE rows
        # (open==close). Only res<120: at 120+ the data is already real OHLC and we do not
        # want to corrupt a coincidental open==close. The first row has no previous value,
        # so it keeps the API value.
        if (
            open_from_prev_close
            and resolution_minutes < RECONSTRUCT_OPEN_MAX_MINUTES
            and {"open", "close"}.issubset(df.columns)
        ):
            prev_close = df["close"].shift(1)
            degenerate = (df["open"] == df["close"]) & prev_close.notna()
            df.loc[degenerate, "open"] = prev_close[degenerate]

        # The checkpoint file is the accumulated cache (a superset); persist the full frame
        # atomically plus its identity metadata.
        if checkpoint_path is not None:
            self._atomic_write_csv(df, checkpoint_path)
            self._write_checkpoint_meta(
                checkpoint_path, symbol_payload, resolution, exchange, endpoint
            )

        # Return exactly the requested window (the checkpoint may hold more).
        ts_ms = df["timestamp"] * 1000
        out_of_window = (ts_ms < begin_ms) | (ts_ms > end_ms)
        return df.drop(index=df.index[out_of_window.to_numpy()]).reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def get_metric(
        self,
        ticker: str,
        metric: str | Metric | MetricSpec,
        resolution: ResolutionLike = Resolution.h1,
        begin: DateLike | None = None,
        end: DateLike | None = None,
        *,
        last: int | None = None,
        exchanges: list[str] | None = None,
        exchange: str = DEFAULT_EXCHANGE_PARAM,
        unit: str | None = None,
        checkpoint: str | Path | None = None,
        progress: bool = True,
    ) -> pd.DataFrame:
        """Fetch a metric from velo.xyz as a cross-exchange aggregate.

        Args:
            ticker: Symbol, e.g. ``"BTCUSDT"`` (required).
            metric: Metric (required) — a name (``"price"``, ``"aggregated_funding_rate"``,
                ``"aggregated_premium"``, ``"aggregated_open_interest"``,
                ``"aggregated_spot_volume_delta"``, ``"aggregated_volume_delta"``,
                ``"aggregated_liquidations"``, ``"coinbase_premium"``), a
                :class:`~veloxyz_scraper.metrics.Metric`, or a custom
                :class:`~veloxyz_scraper.metrics.MetricSpec`.
            resolution: Candle timeframe as a ccxt-style token (case-sensitive):
                ``"1m"``, ``"5m"``, ``"15m"``, ``"30m"``, ``"1h"``, ``"2h"``, ``"4h"``,
                ``"12h"``, ``"1d"``, ``"1w"`` (see :class:`~veloxyz_scraper.metrics.Resolution`).
            begin/end: ``int`` (epoch s/ms), a date ``str``, or ``datetime``. **Every candle
                whose interval intersects [begin, end] is returned**: both ends snap down to
                the resolution grid, so the bars containing them are included. For grid-aligned
                inputs this is the closed range pandas and the Binance/Coinbase kline endpoints
                use. (velo's own endpoint is half-open; this is translated internally.)
                If ``None``, end=now and begin=end-30 days. begin cannot be earlier than the
                data start (2021-01-01 UTC); it is clamped there automatically.
            last: number of **last N candles** (int). Returns exactly N candles ending at the
                bar that contains ``end`` (the current, in-progress bar when ``end`` defaults
                to now) — e.g. resolution="1h" + last=1000 → the last 1000 hourly candles.
                Cannot be combined with ``begin``.
            exchanges: exchanges to include in the aggregate; ``None`` uses the metric's
                default set. Only meaningful for aggregate metrics (aggregated_funding_rate,
                ...).
            exchange: the API ``exchange`` query param. **Only meaningful for the raw
                ``price`` metric**, selecting which exchange's candles to fetch (e.g.
                ``"binance-futures"``, ``"bybit"``, ``"binance"``). For aggregate metrics the
                source is defined in the ``symbol`` payload, so this value is ignored.
            unit: ``"coins"`` or ``"dollars"`` — denomination for metrics that support it
                (``open_interest``, ``spot_volume_delta``, ``volume_delta``,
                ``liquidations``). ``None`` keeps the metric's default (coins). Rates
                (funding/premium) and ``price`` have no unit.
            checkpoint: CSV path; if given, data is written incrementally and resume works.
            progress: whether to show a tqdm progress bar.

        Returns:
            A DataFrame with ``datetime``, ``timestamp`` and the metric's value column(s):
            a single column for scalar metrics, open/high/low/close for OHLC, plus
            ``volume`` for ``price``.
        """
        if not ticker or not ticker.strip():
            raise ValueError("ticker must be a non-empty string.")

        # Computed metrics do not go through the single-request path and don't accept the
        # aggregate/price-only knobs — reject them rather than ignoring them silently.
        if metric == Metric.coinbase_premium:
            unsupported = [
                name
                for name, given in (
                    ("exchanges", exchanges is not None),
                    ("exchange", exchange != DEFAULT_EXCHANGE_PARAM),
                    ("unit", unit is not None),
                )
                if given
            ]
            if unsupported:
                raise ValueError(f"coinbase_premium does not support: {', '.join(unsupported)}.")
            return self.get_coinbase_premium(
                ticker,
                resolution,
                begin,
                end,
                last=last,
                checkpoint=checkpoint,
                progress=progress,
            )

        spec = resolve_metric(metric)
        symbol_payload = build_symbol_payload(ticker, spec, exchanges, unit)
        # A single-venue metric (e.g. DVOL on deribit) pins its own exchange; honouring the
        # caller's value there would just return an empty frame.
        if spec.exchange_param is not None:
            exchange = spec.exchange_param
        begin_ms, end_ms = self._resolve_range(
            begin, end, last, self._resolution_minutes(resolution)
        )
        df = self._fetch_range(
            symbol_payload,
            resolution,
            begin_ms,
            end_ms,
            value_column=spec.name,
            value_columns=list(spec.columns) if spec.columns else None,
            exchange=exchange,
            endpoint=spec.endpoint,
            checkpoint=checkpoint,
            progress=progress,
            open_from_prev_close=spec.open_from_prev_close,
        )

        # These metrics key off the symbol alone, so the API answers 200 with an empty arr for
        # an unsupported symbol/exchange. Give a concrete hint instead of a silent empty frame.
        if df.empty and spec.payload_tail is None:
            if spec.coin_symbol:
                logger.warning(
                    "No data returned for '%s' %s; %r may not be covered (symbol sent: %r).",
                    ticker,
                    spec.name,
                    ticker,
                    symbol_payload,
                )
            else:
                logger.warning(
                    "No data returned for '%s' %s; exchange=%r may be an invalid exchange.",
                    ticker,
                    spec.name,
                    exchange,
                )
        return df

    @staticmethod
    def _coinbase_symbol(ticker: str) -> str:
        """Convert a USDT/USDC/USD ticker to Coinbase product format (BTCUSDT -> BTC-USD).

        Only those quote suffixes are recognized; anything else (e.g. ``ETHBTC``) passes
        through unchanged, which would produce an empty Coinbase leg.
        """
        if "-" in ticker:
            return ticker  # already Coinbase product format (e.g. BTC-USD)
        upper = ticker.upper()
        for quote in ("USDT", "USDC", "USD"):
            if upper.endswith(quote):
                return f"{upper[: -len(quote)]}-USD"
        return ticker

    def get_coinbase_premium(
        self,
        ticker: str = "BTCUSDT",
        resolution: ResolutionLike = Resolution.h1,
        begin: DateLike | None = None,
        end: DateLike | None = None,
        *,
        last: int | None = None,
        checkpoint: str | Path | None = None,
        progress: bool = True,
    ) -> pd.DataFrame:
        """Compute the Coinbase premium: coinbase (BTC-USD) - binance (BTCUSDT) spot price.

        This is not a single API metric; two raw price series are fetched, aligned on
        timestamp and subtracted. The ticker is auto-converted to product format for the
        Coinbase side (``BTCUSDT`` -> ``BTC-USD``). If ``checkpoint`` is given, each price
        leg is cached in its own sidecar file (``<checkpoint>.binance.csv`` /
        ``<checkpoint>.coinbase.csv``) so both **resume** independently and stay crash-safe;
        the premium is then recomputed from the two legs and written to ``checkpoint``.

        Returns:
            A DataFrame with ``datetime``, ``timestamp``, ``binance_close``,
            ``coinbase_close``, ``premium`` (absolute, USD) and ``premium_pct`` (%).
        """
        if not ticker or not ticker.strip():
            raise ValueError("ticker must be a non-empty string.")
        coinbase_ticker = self._coinbase_symbol(ticker)
        # Resolve the range once so both price series use the exact same begin/end
        # (otherwise end=now could differ between the two calls and break alignment).
        begin_ms, end_ms = self._resolve_range(
            begin, end, last, self._resolution_minutes(resolution)
        )

        # Cache each price leg in its own sidecar checkpoint so both resume independently
        # (reusing the normal checkpoint machinery); the premium is recomputed from them.
        binance_cp: Path | None = None
        coinbase_cp: Path | None = None
        if checkpoint is not None:
            cp = Path(checkpoint)
            binance_cp = cp.with_name(f"{cp.stem}.binance{cp.suffix}")
            coinbase_cp = cp.with_name(f"{cp.stem}.coinbase{cp.suffix}")

        binance = self.get_metric(
            ticker,
            Metric.price,
            resolution,
            begin_ms,
            end_ms,
            exchange="binance",
            checkpoint=binance_cp,
            progress=progress,
        )
        coinbase = self.get_metric(
            coinbase_ticker,
            Metric.price,
            resolution,
            begin_ms,
            end_ms,
            exchange="coinbase",
            checkpoint=coinbase_cp,
            progress=progress,
        )

        columns = [
            "datetime",
            "timestamp",
            "binance_close",
            "coinbase_close",
            "premium",
            "premium_pct",
        ]
        if binance.empty or coinbase.empty:
            logger.warning(
                "coinbase premium: one of the price series is empty "
                "(binance=%d, coinbase=%d rows).",
                len(binance),
                len(coinbase),
            )
            return pd.DataFrame(columns=columns)

        merged = binance[["timestamp", "datetime", "close"]].merge(
            coinbase[["timestamp", "close"]], on="timestamp", suffixes=("_binance", "_coinbase")
        )
        merged = merged.rename(
            columns={"close_binance": "binance_close", "close_coinbase": "coinbase_close"}
        )
        merged["premium"] = merged["coinbase_close"] - merged["binance_close"]
        # Guard against a zero binance close (would give inf); yield NaN instead.
        merged["premium_pct"] = (
            merged["premium"] / merged["binance_close"].where(merged["binance_close"] != 0) * 100
        )
        merged = merged.sort_values("timestamp").reset_index(drop=True).reindex(columns=columns)

        if checkpoint is not None:
            self._atomic_write_csv(merged, Path(checkpoint))

        return merged

    # ------------------------------------------------------------------ #
    # Discovery (which coins / products / exchanges velo supports)
    # ------------------------------------------------------------------ #
    def list_coins(self) -> list[str]:
        """Return the coin symbols available for aggregation (sorted).

        Handy to check whether a coin is supported, e.g. ``"BTC" in scraper.list_coins()``.
        """
        data = get_json(
            self.session,
            self.api_base + "coins",
            {},
            timeout=self.timeout,
            max_attempts=self.max_attempts,
        )
        if not isinstance(data, list):
            raise ValueError(f"Unexpected /coins response shape: {str(data)[:200]}")
        return sorted(row["coin"] for row in data)

    def list_products(self) -> pd.DataFrame:
        """Return the futures products available per exchange.

        Returns a DataFrame with columns ``exchange``, ``product``, ``coin``, ``min``
        (e.g. filter with ``df[df["coin"] == "BTC"]`` to see every BTC perp per exchange).
        """
        data = get_json(
            self.session,
            self.api_base + "products",
            {},
            timeout=self.timeout,
            max_attempts=self.max_attempts,
        )
        if not isinstance(data, dict):
            raise ValueError(f"Unexpected /products response shape: {str(data)[:200]}")
        rows = []
        for exchange, products in data.items():
            for item in products:
                if not (isinstance(item, list | tuple) and len(item) >= 3):
                    raise ValueError(f"Unexpected product entry from /products: {item!r}")
                rows.append(
                    {"exchange": exchange, "product": item[0], "coin": item[2], "min": item[1]}
                )
        return pd.DataFrame(rows, columns=["exchange", "product", "coin", "min"])
