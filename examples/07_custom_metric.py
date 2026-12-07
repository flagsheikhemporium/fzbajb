"""Custom metric — pass a ``MetricSpec`` without forking the library.

The symbol-payload tail is copied verbatim from a velo.xyz chart request
(browser DevTools -> Network -> ``/api/m/range?...&symbol=...``); the part after
``{ticker}#{exchanges}#`` is the tail. Here we reproduce the aggregated premium under a
custom column name to show the mechanism — swap in any tail you captured.

Run:
    uv run python examples/07_custom_metric.py
"""

from __future__ import annotations

from veloxyz_scraper import MetricSpec, VeloScraper


def main() -> None:
    scraper = VeloScraper()

    # name       -> the value column in the returned DataFrame
    # payload_tail -> the metric part of the symbol payload (after {ticker}#{exchanges}#)
    spec = MetricSpec(
        name="my_premium",
        payload_tail="premium#aggregated#Open Interest Weighted#(%)#Average",
    )

    df = scraper.get_metric("BTCUSDT", spec, "1h", last=48, progress=False)
    print(f"columns: {list(df.columns)}")
    print(df.tail())


if __name__ == "__main__":
    main()
