# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""``last=N`` — fetch the last N candles without picking a begin date.

``begin`` is derived as ``end - last * resolution``, so the same N spans a longer
history at a coarser resolution. ``last`` cannot be combined with ``begin``.

Run:
    uv run python examples/03_last_n_candles.py
"""

from __future__ import annotations

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    for res in ("1h", "4h", "1d"):
        df = scraper.get_metric("BTCUSDT", "aggregated_funding_rate", res, last=200, progress=False)
        first = df["datetime"].iloc[0]
        last = df["datetime"].iloc[-1]
        print(f"{res:>3}  200 candles  ->  {first}  ..  {last}  (span {last - first})")


if __name__ == "__main__":
    main()
