# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Candle resolutions: the ccxt-style ``Resolution`` tokens.

``Resolution`` is a ``StrEnum`` — you can pass a member (``Resolution.h1``) or its
plain string value (``"1h"``). Tokens are case-sensitive and lowercase:
``1m, 5m, 15m, 30m, 1h, 2h, 4h, 12h, 1d, 1w``.

Run:
    uv run python examples/02_resolutions.py
"""

from __future__ import annotations

from veloxyz_scraper import Resolution, VeloScraper

COLUMNS = ["datetime", "open", "high", "low", "close"]


def main() -> None:
    scraper = VeloScraper()

    print("available resolutions:", ", ".join(r.value for r in Resolution))
    print("\nSame call (BTCUSDT aggregated_open_interest, last=10) at four timeframes.")
    print("The gap between the two head rows equals the resolution, and `last=10`")
    print("covers a wider window as the timeframe grows.")

    # Mix enum members and plain strings freely.
    for res in (Resolution.m15, "1h", Resolution.h4, "1d"):
        label = res.value if isinstance(res, Resolution) else res
        df = scraper.get_metric("BTCUSDT", "aggregated_open_interest", res, last=10, progress=False)
        first, last = df["datetime"].iloc[0], df["datetime"].iloc[-1]

        print(f"\n--- {label} " + "-" * (48 - len(label)))
        print(f"{len(df)} candles | {first} -> {last} (span {last - first})")
        view = df[COLUMNS]
        print(view.head(2).to_string())
        print("      ...")
        print(view.tail(2).to_string())


if __name__ == "__main__":
    main()
