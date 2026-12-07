# free signals: https://194-242-56-10.sslip.io/m/gh
"""veloxyz_scraper — velo.xyz market-data scraper.

Public API:
    >>> from veloxyz_scraper import VeloScraper
    >>> scraper = VeloScraper()
    >>> df = scraper.get_metric("BTCUSDT", "aggregated_funding_rate", last=1000)
"""

from __future__ import annotations

import logging
from importlib.metadata import PackageNotFoundError, version

from veloxyz_scraper.client import DATA_START_MS, MAX_LOOKBACK_BARS, VeloScraper
from veloxyz_scraper.metrics import (
    DEFAULT_EXCHANGES,
    METRICS,
    SPOT_EXCHANGES,
    Metric,
    MetricSpec,
    Resolution,
    build_symbol_payload,
    resolve_metric,
    resolve_resolution,
)

__all__ = [
    "DATA_START_MS",
    "DEFAULT_EXCHANGES",
    "MAX_LOOKBACK_BARS",
    "METRICS",
    "SPOT_EXCHANGES",
    "Metric",
    "MetricSpec",
    "Resolution",
    "VeloScraper",
    "__version__",
    "build_symbol_payload",
    "resolve_metric",
    "resolve_resolution",
]

# Single-source the version from the installed package metadata (pyproject).
try:
    __version__ = version("veloxyz-scraper")
except PackageNotFoundError:  # not installed (e.g. running from a source tree)
    __version__ = "0.0.0+unknown"

# A library should not force its own log output. Add a NullHandler so that a
# "No handlers could be found" warning is avoided when the app adds no handler.
logging.getLogger(__name__).addHandler(logging.NullHandler())
