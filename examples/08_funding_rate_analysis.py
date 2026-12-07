# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Funding-rate analysis — regime and extremes from aggregated funding.

Aggregated funding is the OI-weighted, cross-exchange funding rate. Persistently positive
funding means longs pay shorts (crowded longs); negative means the opposite. This example
summarizes a year of daily funding, flags the extremes, and smooths it with a rolling mean.

Run:
    uv run python examples/08_funding_rate_analysis.py
"""

from __future__ import annotations

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    df = scraper.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1d", last=365, progress=False
    ).set_index("datetime")
    funding = df["aggregated_funding_rate"]

    print("daily aggregated funding, summary:")
    print(funding.describe())

    negative_days = int((funding < 0).sum())
    print(f"\ndays with negative funding (shorts pay longs): {negative_days} / {len(funding)}")

    print("\nmost positive funding days:")
    print(funding.nlargest(5))
    print("\nmost negative funding days:")
    print(funding.nsmallest(5))

    print("\n30-day rolling mean (tail):")
    print(funding.rolling(30).mean().tail())


if __name__ == "__main__":
    main()
