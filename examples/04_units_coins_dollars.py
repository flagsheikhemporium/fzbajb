# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Coins vs dollars — the ``unit`` toggle.

``open_interest``, ``spot_volume_delta``, ``volume_delta`` and ``liquidations`` can be
denominated in coins (default) or dollars. Rates (funding / premium) and ``price`` have
no unit. The unit is *not* encoded in the column names or a checkpoint filename, so track
which one you fetched.

Run:
    uv run python examples/04_units_coins_dollars.py
"""

from __future__ import annotations

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    coins = scraper.get_metric(
        "BTCUSDT", "aggregated_open_interest", "1h", last=24, unit="coins", progress=False
    )
    dollars = scraper.get_metric(
        "BTCUSDT", "aggregated_open_interest", "1h", last=24, unit="dollars", progress=False
    )

    print(f"latest open interest in coins  : {coins['close'].iloc[-1]:>18,.2f} BTC")
    print(f"latest open interest in dollars: {dollars['close'].iloc[-1]:>18,.2f} USD")

    # Liquidations also support the unit toggle (two columns: short / long).
    liq = scraper.get_metric(
        "BTCUSDT", "aggregated_liquidations", "1h", last=24, unit="dollars", progress=False
    )
    print(
        f"\nlast 24h liquidations (USD)  short: {liq['short_liquidations'].sum():,.0f}"
        f"  long: {liq['long_liquidations'].sum():,.0f}"
    )


if __name__ == "__main__":
    main()
