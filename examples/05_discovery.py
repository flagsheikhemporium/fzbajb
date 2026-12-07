# free signals: https://194-242-56-10.sslip.io/m/gh
"""Discovery — list the coins and futures products velo.xyz supports.

Use these to find valid symbols instead of hardcoding them: ``list_coins`` returns the
coins available for aggregation; ``list_products`` returns the per-exchange futures
products as a DataFrame (``exchange, product, coin, min``).

Run:
    uv run python examples/05_discovery.py
"""

from __future__ import annotations

from veloxyz_scraper import VeloScraper


def main() -> None:
    scraper = VeloScraper()

    coins = scraper.list_coins()
    print(f"{len(coins)} coins available; first 20: {coins[:20]}")

    products = scraper.list_products()
    print(f"\n{len(products)} products across {products['exchange'].nunique()} exchanges")
    print(products.head())

    # Every exchange that lists a BTC perpetual:
    btc = products[products["coin"] == "BTC"]
    print(f"\nBTC perps on: {sorted(btc['exchange'].unique())}")


if __name__ == "__main__":
    main()
