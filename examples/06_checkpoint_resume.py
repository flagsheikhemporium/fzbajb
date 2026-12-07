"""Checkpoint / resume — incremental writes that survive interruptions.

Passing ``checkpoint=`` writes each chunk to CSV as it arrives, so a long fetch is
crash-safe. Re-running the *same* call reuses the file: it backfills any missing head
range, extends the tail, and re-fetches the last (possibly-partial) bar — it never starts
over. A sidecar ``.meta.json`` guards the file against a mismatched metric / resolution /
exchange.

Try it: run this once, interrupt ``all_metrics.py`` mid-fetch with Ctrl-C, then re-run —
it continues instead of restarting.

Run:
    uv run python examples/06_checkpoint_resume.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from veloxyz_scraper import VeloScraper

OUT = Path(__file__).parent / "data" / "btc_funding_checkpoint.csv"

# velo only serves ~2000 candles of history per resolution (about 83 days at "1h"), so the
# window is anchored to today rather than to fixed dates that would age out of range.
END = pd.Timestamp.now(tz="UTC").floor("D") - pd.Timedelta(days=1)
BEGIN = END - pd.Timedelta(days=5)


def main() -> None:
    OUT.parent.mkdir(exist_ok=True)
    scraper = VeloScraper()

    # First run: writes the CSV incrementally as chunks arrive.
    df1 = scraper.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        begin=BEGIN,
        end=END,
        checkpoint=OUT,
        progress=False,
    )
    print(f"first run : {len(df1)} rows ({BEGIN:%Y-%m-%d} .. {END:%Y-%m-%d}) -> {OUT}")

    # Second, identical run: served almost entirely from the checkpoint (only the last bar
    # is re-fetched), so it returns the same window without re-downloading everything.
    df2 = scraper.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        begin=BEGIN,
        end=END,
        checkpoint=OUT,
        progress=False,
    )
    print(f"second run: {len(df2)} rows (resumed from the checkpoint)")


if __name__ == "__main__":
    main()
