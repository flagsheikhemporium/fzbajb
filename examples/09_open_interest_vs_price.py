# free signals: https://194-242-56-10.sslip.io/m/gh
"""Open interest vs price — merge two series and inspect their relationship.

A quick read on positioning: rising price + rising OI = new money entering; rising price +
falling OI = short covering. This example fetches daily OI and price, aligns them on
timestamp, and correlates their daily percentage changes.

Run:
    uv run python examples/09_open_interest_vs_price.py
"""

from __future__ import annotations

import pandas as pd

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    oi = scraper.get_metric("BTCUSDT", "aggregated_open_interest", "1d", last=180, progress=False)
    px = scraper.get_metric(
        "BTCUSDT", "price", "1d", last=180, exchange="binance-futures", progress=False
    )

    merged = pd.merge(
        px[["timestamp", "datetime", "close"]].rename(columns={"close": "price"}),
        oi[["timestamp", "close"]].rename(columns={"close": "open_interest"}),
        on="timestamp",
    )
    merged["price_chg"] = merged["price"].pct_change()
    merged["oi_chg"] = merged["open_interest"].pct_change()

    corr = merged["price_chg"].corr(merged["oi_chg"])
    print(f"aligned rows: {len(merged)}")
    print(f"corr(daily price change, daily OI change) = {corr:.3f}")
    print("\ntail:")
    print(merged[["datetime", "price", "open_interest", "price_chg", "oi_chg"]].tail())


if __name__ == "__main__":
    main()
