# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Interactive quickstart: a guided terminal app for a first fetch.

Walks through the choices ``get_metric`` accepts — coin, metric, resolution, range, and the
options that apply to it — then prints a summary, the equivalent Python call and a size
estimate before fetching anything. Only the questions that make sense for the chosen metric
are asked.

The fetch can write to a **checkpoint**: each chunk lands on disk as it arrives, so an
interrupted run resumes instead of restarting. Otherwise the frame is fetched in memory and
saving to CSV is offered at the end.

Run:
    uv run python examples/01_quickstart.py
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from veloxyz_scraper import (
    DATA_START_MS,
    DEFAULT_EXCHANGES,
    SPOT_EXCHANGES,
    Metric,
    Resolution,
    VeloScraper,
    resolve_metric,
    resolve_resolution,
)
from veloxyz_scraper.client import MAX_BARS_PER_REQUEST

PAGE_SIZE = 10
POPULAR = ["BTC", "ETH", "SOL", "XRP", "DOGE"]
DATA_DIR = Path(__file__).parent / "data"

METRIC_HELP: dict[Metric, str] = {
    Metric.price: "OHLCV candles from one exchange",
    Metric.aggregated_funding_rate: "Cross-exchange funding rate (OI-weighted)",
    Metric.aggregated_premium: "Perp premium over spot, % (OI-weighted)",
    Metric.aggregated_open_interest: "Open interest, as OHLC candles",
    Metric.aggregated_spot_volume_delta: "Spot buy minus sell volume, per candle",
    Metric.aggregated_volume_delta: "Futures buy minus sell volume, per candle",
    Metric.aggregated_liquidations: "Short and long liquidations, per candle",
    Metric.dvol: "Deribit implied-volatility index (BTC/ETH only)",
    Metric.coinbase_premium: "Coinbase minus Binance spot price (computed)",
}


# --------------------------------------------------------------------------- #
# Prompt helpers
# --------------------------------------------------------------------------- #
def _prompt(text: str) -> str:
    try:
        return input(text).strip()
    except EOFError:
        print("\nAborted.")
        sys.exit(0)


def _header(title: str) -> None:
    print(f"\n{title}")
    print("-" * len(title))


def _confirm(question: str, default: bool = True) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        raw = _prompt(f"{question} {hint} > ").lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("Please answer y or n.")


def _choose(
    title: str,
    values: Sequence[str],
    labels: Sequence[str] | None = None,
    default: int | None = None,
) -> int:
    """Numbered menu that also accepts the value itself (e.g. '1h' or 'price')."""
    _header(title)
    for i, label in enumerate(labels or values, 1):
        suffix = "  (default)" if i - 1 == default else ""
        print(f"  {i:>2}) {label}{suffix}")
    lowered = [value.lower() for value in values]
    while True:
        raw = _prompt("> ")
        if not raw and default is not None:
            return default
        if raw.isdigit() and 1 <= int(raw) <= len(values):
            return int(raw) - 1
        if raw.lower() in lowered:
            return lowered.index(raw.lower())
        print(f"Enter a number (1-{len(values)}) or the value itself.")


def _ask_date(text: str) -> str | None:
    """Read an optional date, re-prompting until pandas can parse it."""
    while True:
        raw = _prompt(text)
        if not raw:
            return None
        try:
            pd.Timestamp(raw)
        except ValueError:
            print("Could not parse that date. Use e.g. 2024-01-01.")
        else:
            return raw


# --------------------------------------------------------------------------- #
# Steps
# --------------------------------------------------------------------------- #
def _browse_coins(coins: list[str]) -> str | None:
    """Page through every coin. Returns None when the user goes back to search."""
    page, pages = 0, math.ceil(len(coins) / PAGE_SIZE)
    while True:
        start = page * PAGE_SIZE
        chunk = coins[start : start + PAGE_SIZE]
        _header(f"Coins {start + 1}-{start + len(chunk)} of {len(coins)} (page {page + 1}/{pages})")
        for i, coin in enumerate(chunk, 1):
            print(f"  {i:>2}) {coin}")
        print("   n) next    p) previous    s) back to search")
        raw = _prompt("> ").lower()
        if raw == "n":
            page = page + 1 if page + 1 < pages else page
        elif raw == "p":
            page = page - 1 if page else page
        elif raw == "s":
            return None
        elif raw.isdigit() and 1 <= int(raw) <= len(chunk):
            return chunk[int(raw) - 1]
        else:
            print("Enter a number, or n / p / s.")


def _choose_coin(coins: list[str]) -> str:
    """Search first: hundreds of coins are far too many to page through."""
    by_symbol = {coin.upper(): coin for coin in coins}
    _header(f"Coin ({len(coins)} available)")
    print(f"  popular: {', '.join(POPULAR)}")
    print("  Type a symbol or part of one (e.g. 'btc'), or 'list' to browse all.")
    while True:
        raw = _prompt("> ")
        if not raw:
            continue
        if raw.lower() == "list":
            picked = _browse_coins(coins)
            if picked:
                return picked
            continue
        if raw.upper() in by_symbol:  # an exact symbol always wins over a substring
            return by_symbol[raw.upper()]
        matches = [coin for coin in coins if raw.upper() in coin.upper()]
        if not matches:
            print(f"No coin matches {raw!r}.")
        elif len(matches) == 1:
            print(f"Selected {matches[0]}.")
            return matches[0]
        elif len(matches) <= PAGE_SIZE:
            return matches[_choose(f"{len(matches)} matches", matches)]
        else:
            shown = ", ".join(matches[:PAGE_SIZE])
            print(f"{len(matches)} matches: {shown}, ... be more specific.")


def _choose_range() -> dict[str, Any]:
    """Ask for either a candle count (`last`) or an explicit begin/end window."""
    if _choose("Range", ["Last N candles", "Date range"], default=0) == 0:
        while True:
            raw = _prompt("How many candles? [500] > ") or "500"
            if raw.isdigit() and int(raw) > 0:
                return {"last": int(raw)}
            print("Enter a positive integer.")
    return {
        "begin": _ask_date("Begin (YYYY-MM-DD, empty = 30 days before end) > "),
        "end": _ask_date("End (YYYY-MM-DD, empty = now) > "),
    }


def _supports_unit(metric: Metric) -> bool:
    """True for metrics whose payload carries a Coins/Dollars token."""
    if metric is Metric.coinbase_premium:  # computed metric; takes no unit
        return False
    tail = resolve_metric(metric).payload_tail
    return tail is not None and "Coins" in tail.split("#")


def _describe_checkpoint(path: Path) -> None:
    """Report what an existing checkpoint already holds, so resume is not a black box."""
    try:
        cached = pd.read_csv(path)
    except (OSError, ValueError) as exc:
        print(f"  Could not read {path}: {exc}")
        return
    if cached.empty or "timestamp" not in cached.columns:
        print(f"  {path} exists but holds no usable rows.")
        return
    first = pd.to_datetime(cached["timestamp"].min(), unit="s")
    last = pd.to_datetime(cached["timestamp"].max(), unit="s")
    print(f"  Found {len(cached):,} cached rows covering {first} .. {last}.")
    print("  Only the missing head/tail will be fetched.")


def _choose_checkpoint(ticker: str, metric: Metric, resolution: Resolution) -> Path | None:
    """Offer a resumable checkpoint file, previewing one that already exists."""
    _header("Checkpoint")
    print("  A checkpoint writes each chunk to CSV as it arrives, so an interrupted fetch")
    print("  resumes instead of restarting. The file is an accumulating cache: it can end up")
    print("  holding MORE rows than this run returns.")
    if not _confirm("Use a checkpoint file?"):
        return None

    default = DATA_DIR / f"{ticker}_{metric.value}_{resolution.value}.csv"
    raw = _prompt(f"Path [{default}] > ")
    path = Path(raw).expanduser() if raw else default
    if path.exists():
        _describe_checkpoint(path)
    if metric is Metric.coinbase_premium:
        print(f"  Computed metric: each price leg also caches to {path.stem}.binance/.coinbase")
    return path


# --------------------------------------------------------------------------- #
# Preview / output
# --------------------------------------------------------------------------- #
def _estimate(resolution: Resolution, kwargs: dict[str, Any]) -> tuple[int, int]:
    """Rough (candles, requests) estimate, so a huge fetch is never a surprise."""
    step_ms = resolve_resolution(resolution)[0] * 60_000
    if "last" in kwargs:
        candles = int(kwargs["last"])
    else:
        end = kwargs["end"]
        end_ts = pd.Timestamp(end, tz="UTC") if end else pd.Timestamp.now(tz="UTC")
        begin = kwargs["begin"]
        begin_ts = pd.Timestamp(begin, tz="UTC") if begin else end_ts - pd.Timedelta(days=30)
        begin_ms = max(int(begin_ts.timestamp() * 1000), DATA_START_MS)
        candles = max(1, (int(end_ts.timestamp() * 1000) - begin_ms) // step_ms + 1)
    return candles, max(1, math.ceil(candles / MAX_BARS_PER_REQUEST))


def _summary(ticker: str, metric: Metric, resolution: Resolution, kwargs: dict[str, Any]) -> None:
    _header("Summary")
    rows = [("ticker", ticker), ("metric", metric.value), ("resolution", resolution.value)]
    rows += [(key, str(value)) for key, value in kwargs.items() if value is not None]
    for key, value in rows:
        print(f"  {key:<11} {value}")


def _call_preview(
    ticker: str, metric: Metric, resolution: Resolution, kwargs: dict[str, Any]
) -> str:
    args = [repr(ticker), repr(metric.value), repr(resolution.value)]
    args += [f"{key}={value!r}" for key, value in kwargs.items() if value is not None]
    return f"scraper.get_metric({', '.join(args)})"


def _fetch(
    scraper: VeloScraper,
    ticker: str,
    metric: Metric,
    resolution: Resolution,
    kwargs: dict[str, Any],
) -> pd.DataFrame:
    """Fetch, letting the user retarget a checkpoint that its identity guard rejects."""
    while True:
        checkpoint = kwargs.get("checkpoint")
        try:
            if checkpoint:
                Path(checkpoint).parent.mkdir(parents=True, exist_ok=True)
            return scraper.get_metric(ticker, metric, resolution, **kwargs)
        except OSError as exc:
            print(f"\nCould not write the checkpoint: {exc}")
            raise SystemExit(1) from exc
        except ValueError as exc:
            print(f"\nError: {exc}")
            # A sidecar .meta.json refuses a file written for a different request; every other
            # ValueError (a bad range, an empty ticker) is not worth retrying.
            if not checkpoint or "checkpoint" not in str(exc).lower():
                raise SystemExit(1) from exc
            if not _confirm("Use a different checkpoint path?"):
                raise SystemExit(1) from exc
            raw = _prompt("Path > ")
            if not raw:
                raise SystemExit(1) from exc
            kwargs["checkpoint"] = str(Path(raw).expanduser())


def _report_checkpoint(path: Path, returned: int) -> None:
    """Show the superset property: the file may hold more rows than this run returned."""
    print(f"\nCheckpoint: {path}")
    try:
        rows = len(pd.read_csv(path))
    except (OSError, ValueError):
        return
    print(f"  holds {rows:,} rows; this run returned {returned:,} for the requested window.")
    print("  Re-run with the same answers to resume or extend it.")


def _save_csv(df: pd.DataFrame) -> None:
    raw = _prompt("\nSave to CSV? (path, empty to skip) > ")
    if not raw:
        return
    path = Path(raw).expanduser()
    if path.exists() and not _confirm(f"{path} exists. Overwrite?", default=False):
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(path, index=False)
    except OSError as exc:
        print(f"Could not write {path}: {exc}")
        return
    print(f"Wrote {len(df)} rows -> {path}")


# --------------------------------------------------------------------------- #
def main() -> None:
    print("velo.xyz interactive quickstart")
    scraper = VeloScraper()

    print("\nLoading the coin list from velo.xyz ...")
    try:
        coins = scraper.list_coins()
    except Exception as exc:  # example script: a clean message beats a traceback
        print(f"Could not reach velo.xyz: {exc}")
        raise SystemExit(1) from exc

    coin = _choose_coin(coins)
    ticker = _prompt(f"Ticker (the market symbol) [{coin}USDT] > ") or f"{coin}USDT"

    metrics = list(Metric)
    metric = metrics[
        _choose(
            "Metric",
            [m.value for m in metrics],
            [f"{m.value:<30} {METRIC_HELP[m]}" for m in metrics],
            default=1,
        )
    ]

    resolutions = list(Resolution)
    resolution = resolutions[_choose("Resolution", [r.value for r in resolutions], default=4)]

    kwargs = _choose_range()

    # Ask only what this metric actually accepts.
    if _supports_unit(metric):
        units = ["coins", "dollars"]
        kwargs["unit"] = units[_choose("Unit", units, default=0)]
    if metric is Metric.price:
        exchanges = [*DEFAULT_EXCHANGES, *SPOT_EXCHANGES]
        kwargs["exchange"] = exchanges[
            _choose("Exchange (price is per-exchange)", exchanges, default=0)
        ]

    checkpoint = _choose_checkpoint(ticker, metric, resolution)
    if checkpoint is not None:
        kwargs["checkpoint"] = str(checkpoint)

    _summary(ticker, metric, resolution, kwargs)
    print("\nEquivalent call:")
    print(f"    {_call_preview(ticker, metric, resolution, kwargs)}")

    candles, requests = _estimate(resolution, kwargs)
    cached = (
        " (a matching checkpoint will reduce this)" if checkpoint and checkpoint.exists() else ""
    )
    print(
        f"\n~{candles:,} candle{'' if candles == 1 else 's'}, "
        f"~{requests} request{'' if requests == 1 else 's'}.{cached}"
    )
    if not _confirm("Fetch?"):
        print("Nothing fetched.")
        return

    df = _fetch(scraper, ticker, metric, resolution, kwargs)

    if df.empty:
        print("No data returned for that combination.")
        return

    _header(f"{len(df)} candles")
    print(f"columns: {list(df.columns)}")
    print(f"range:   {df['datetime'].iloc[0]} -> {df['datetime'].iloc[-1]}")
    print("\nhead:")
    print(df.head().to_string(index=False))
    print("\ntail:")
    print(df.tail().to_string(index=False))

    # In checkpoint mode the file is already written (and may hold more than this window).
    written = kwargs.get("checkpoint")
    if written:
        _report_checkpoint(Path(written), len(df))
    else:
        _save_csv(df)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(130)
