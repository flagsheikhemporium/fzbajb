# free signals: https://194-242-56-10.sslip.io/m/gh
"""Real example: fetch every supported metric and write a separate CSV for each.

Each metric is saved to ``examples/data/{TICKER}_{metric}_{RESOLUTION}.csv`` and used as a
checkpoint, so re-running resumes each file where it stopped (and re-fetches the last bar).
If one metric fails the others are unaffected; a summary table is printed at the end.

velo serves only about 2000 candles of history per resolution, so this asks for a candle
count rather than a start date: 1000 daily candles stays well inside that cap while still
spanning several chunks.

Run:
    uv run python examples/all_metrics.py
"""

from __future__ import annotations

import logging
from pathlib import Path

from veloxyz_scraper import Metric, VeloScraper

# Example script: show library logs (including warnings) but keep the noise low.
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

TICKER = "BTCUSDT"
RESOLUTION = "1d"  # ccxt-style token (1m, 5m, 15m, 30m, 1h, 2h, 4h, 12h, 1d, 1w)
LAST = 1000  # candles; keep under ~2000, velo's per-resolution history cap
OUT_DIR = Path(__file__).parent / "data"


def main() -> None:
    scraper = VeloScraper()
    OUT_DIR.mkdir(exist_ok=True)

    results: list[tuple[str, int, str]] = []

    for metric in Metric:
        # Pass the output file as checkpoint -> incremental write + resume on re-run.
        out_path = OUT_DIR / f"{TICKER}_{metric.value}_{RESOLUTION}.csv"
        print(f"\n=== fetching {metric.value} (last {LAST}, {RESOLUTION}) ===")
        try:
            df = scraper.get_metric(
                ticker=TICKER,
                metric=metric,
                resolution=RESOLUTION,
                last=LAST,
                checkpoint=out_path,
                progress=True,
            )
        except Exception as exc:  # example script: keep going if one metric fails
            print(f"  ERROR: {exc}")
            results.append((metric.value, 0, "ERROR"))
            continue

        if df.empty:
            print("  no data, skipped.")
            results.append((metric.value, 0, "empty"))
            continue

        # The checkpoint already wrote the CSV; no extra df.to_csv needed.
        print(f"  {len(df)} rows | columns: {list(df.columns)}")
        print(f"  date range: {df['datetime'].iloc[0]} -> {df['datetime'].iloc[-1]}")
        print(f"  saved: {out_path}")
        results.append((metric.value, len(df), out_path.name))

    # Summary
    print("\n" + "=" * 52)
    print(f"{'metric':16s} {'rows':>7s}  file")
    print("-" * 52)
    for name, rows, target in results:
        print(f"{name:16s} {rows:>7d}  {target}")


if __name__ == "__main__":
    main()
