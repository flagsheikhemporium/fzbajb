"""veloscraper command-line interface.

Example:
    veloscraper fetch --ticker BTCUSDT --metric aggregated_funding_rate \\
        --resolution 1h --begin 2024-01-01 --end 2024-02-01 --out btc.csv
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer

from veloxyz_scraper import __version__
from veloxyz_scraper.client import VeloScraper
from veloxyz_scraper.metrics import Metric, Resolution

app = typer.Typer(help="velo.xyz market-data scraper", add_completion=False)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"veloscraper {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    _version: bool | None = typer.Option(
        None, "--version", callback=_version_callback, is_eager=True, help="Print the version."
    ),
) -> None:
    """velo.xyz market-data scraper."""


@app.command()
def fetch(
    out: Path = typer.Option(..., "--out", "-o", help="Output CSV path."),
    ticker: str = typer.Option("BTCUSDT", help="Symbol, e.g. BTCUSDT."),
    metric: Metric = typer.Option(..., help="Metric to fetch (required)."),
    resolution: Resolution = typer.Option(
        Resolution.h1, help="Candle timeframe (1m, 5m, 15m, 30m, 1h, 2h, 4h, 12h, 1d, 1w)."
    ),
    begin: str | None = typer.Option(
        None, help="Start (YYYY-MM-DD / epoch). Defaults to end-30 days."
    ),
    end: str | None = typer.Option(None, help="End (YYYY-MM-DD / epoch). Defaults to now."),
    last: int | None = typer.Option(
        None, help="Last N candles (e.g. 1000); used instead of begin, with resolution."
    ),
    exchanges: str | None = typer.Option(
        None, help="Comma-separated exchange list (overrides the metric's default)."
    ),
    exchange: str = typer.Option(
        "binance-futures",
        help="For 'price' only: which exchange's candles to fetch (ignored for aggregates).",
    ),
    unit: str | None = typer.Option(
        None, help="'coins' or 'dollars' for open_interest / *_volume_delta / liquidations."
    ),
    resume: bool = typer.Option(
        True, help="Use the output file as a checkpoint (resume where it stopped)."
    ),
    timeout: float = typer.Option(30.0, help="Per-request read timeout (seconds)."),
    max_attempts: int = typer.Option(5, help="Max attempts per request on transient errors."),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Silence progress/logs."),
) -> None:
    """Fetch a metric from velo.xyz and write it to CSV."""
    logging.basicConfig(
        level=logging.WARNING if quiet else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    exchange_list = [e.strip() for e in exchanges.split(",") if e.strip()] if exchanges else None
    checkpoint = out if resume else None

    scraper = VeloScraper(timeout=(10.0, timeout), max_attempts=max_attempts)
    try:
        df = scraper.get_metric(
            ticker=ticker,
            metric=metric,
            resolution=resolution,
            begin=begin,
            end=end,
            last=last,
            exchanges=exchange_list,
            exchange=exchange,
            unit=unit,
            checkpoint=checkpoint,
            progress=not quiet,
        )
    except ValueError as exc:  # invalid input -> clean message, not a traceback
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    # In checkpoint mode the file is already written; otherwise write it now.
    if checkpoint is None:
        df.to_csv(out, index=False)

    typer.echo(f"Wrote {len(df)} rows -> {out}")


if __name__ == "__main__":
    app()
