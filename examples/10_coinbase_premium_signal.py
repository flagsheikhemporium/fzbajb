# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Coinbase premium — a proxy for US spot demand.

``coinbase_premium`` is a computed metric: the spot-price difference between Coinbase
(``BTC-USD``) and Binance (``BTCUSDT``). A positive premium means Coinbase trades above
Binance, often read as US buying pressure. This example summarizes 30 days of hourly
premium and smooths ``premium_pct`` with a 24-hour rolling mean.

Run:
    uv run python examples/10_coinbase_premium_signal.py
"""

from __future__ import annotations

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    df = scraper.get_coinbase_premium("BTCUSDT", "1h", last=720, progress=False).set_index(
        "datetime"
    )

    print("premium ($) summary:")
    print(df["premium"].describe())

    latest_abs = df["premium"].iloc[-1]
    latest_pct = df["premium_pct"].iloc[-1]
    print(f"\nlatest: premium = ${latest_abs:,.2f}  ({latest_pct:+.3f}%)")

    print("\n24h rolling mean of premium_pct (tail):")
    print(df["premium_pct"].rolling(24).mean().tail())


if __name__ == "__main__":
    main()
