# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-05

### Added

- **`dvol` metric** — Deribit's implied-volatility index, as OHLC candles. It is the first
  metric served by a different endpoint (`/api/m/options/range`) and is keyed by the bare
  coin, so `get_metric("BTCUSDT", "dvol", "1h", last=500)` normalizes the ticker to `BTC`
  for you. Only **BTC and ETH** are published, the exchange is pinned to `deribit`, and
  history starts **2021-03-31**. Available in the CLI as `--metric dvol`.
- `MetricSpec` gained three fields so alternative endpoints can be described declaratively
  rather than special-cased: `endpoint` (path under `API_BASE`), `exchange_param` (pins the
  `exchange` query parameter for single-venue metrics) and `coin_symbol` (the symbol is the
  bare coin). Custom specs can use them too.
- `to_coin_symbol` normalizes a market ticker to its coin (`BTCUSDT` / `BTC-USD` -> `BTC`).
- `MAX_LOOKBACK_BARS`, velo's per-resolution history cap (~2000 candles).

### Changed

- Checkpoint identity now records the `endpoint`, so a `dvol` checkpoint cannot be reused
  for a `price` fetch that happens to share the same symbol, resolution and exchange.
  Checkpoints written by 0.2.x (which have no `endpoint` key) keep validating.
- **velo now caps history at roughly 2000 candles per resolution** and refuses older windows
  with a bare HTTP 400. Deep-history requests used to work (hourly data from 2024 was
  reachable as late as August 2026), so this is a server-side policy change, not a library
  one. Such a rejection is now re-raised as a `ValueError` naming the reachable horizon and
  suggesting a coarser resolution, instead of surfacing an `HTTPError` and a 400-character
  URL. The CLI prints it as a clean one-line error. A 400 from anything else is passed
  through unchanged.
- Examples and README snippets that asked for deep history at fine resolutions now use
  candle counts or coarser resolutions so they keep working.

### Fixed

- Two error messages hardcoded `price` and were wrong for any other metric whose symbol is
  the ticker alone: the coins/dollars rejection in `build_symbol_payload` and the
  empty-result warning in `get_metric` now name the actual metric.

## [0.2.0] - 2026-07-10

### Changed

- **BREAKING:** `resolution` is now a ccxt-style lowercase string token instead of an integer
  number of minutes. Valid values are `1m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `12h`, `1d`,
  `1w` (case-sensitive); the new `Resolution` `StrEnum` enumerates them. Integer resolutions
  (e.g. `resolution=60`) and uppercase tokens (`"1D"`) are no longer accepted and raise
  `ValueError`. Migration: `60` → `"1h"`, `240` → `"4h"`, `"1D"` → `"1d"`, `"1W"` → `"1w"`.

### Added

- `Resolution` `StrEnum` (exported from the package); the CLI `--resolution` option now
  validates against it and lists the choices in `--help`.
- `resolve_resolution` is exported alongside `resolve_metric`; it maps a token to
  `(minutes, velo API param)`.
- A progressive examples suite in `examples/` (`01`–`10`, plus `all_metrics.py` and an index).
  `01_quickstart.py` is an interactive terminal app: it asks for a coin, metric, resolution and
  range, previews the equivalent Python call, and can write to a resumable checkpoint.

### Fixed

- `last=N` now returns **exactly N candles** ending at the bar that contains `end` (the
  current, in-progress bar when `end` defaults to now). It previously returned N+1 candles
  due to an off-by-one against velo's end-exclusive endpoint.
- The `begin`/`end` window is now consistently **closed on both sides**: the bars containing
  `begin` and `end` are always returned. Previously an `end` that landed exactly on a
  resolution boundary silently dropped its bar (e.g. daily `end="2024-06-01"` stopped at
  05-31), while a mid-bar `end` did not. velo's endpoint is half-open (`begin <= open < end`),
  which the fetch layer now accounts for explicitly.

### Documentation

- Rewrote the README: a `pip install` quick start, the stated Python 3.11+ requirement, the
  time-window rule and how it differs from velo's raw half-open endpoint, checkpoint semantics
  (accumulating superset, `.meta.json` identity guard, `coinbase_premium` sidecars),
  `VeloScraper` constructor options, and a condensed CLI reference.

## [0.1.0] - 2026-07-09

Initial release.

### Added

- `VeloScraper` client for velo.xyz free chart endpoints.
- Metrics: `price`, `aggregated_funding_rate`, `aggregated_premium`,
  `aggregated_open_interest`, `aggregated_spot_volume_delta`, `aggregated_volume_delta`,
  `aggregated_liquidations`, and the computed `coinbase_premium`.
- Chunked fetching (450-candle server cap), retry with exponential backoff and `Retry-After`
  handling on 429/5xx, coins/dollars unit toggle, and `last` N-candle ranges.
- Checkpoint/resume as a bidirectional cache: a resume backfills a missing head range as well
  as extending the tail, and the returned frame is always exactly the requested window.
- Checkpoint writes are atomic (temp file + `os.replace`); a sidecar `.meta.json` refuses a
  checkpoint written for a different metric / resolution / exchange.
- `api_base` override on `VeloScraper` (proxies / tests); the HTTP session is per-thread so
  one client is safe across threads.
- `METRICS` and `resolve_metric` are exported; a custom `MetricSpec` is the documented
  extension path.
- `veloscraper` CLI (`fetch` command) and discovery helpers
  (`list_coins`, `list_products`).

### Notes

- Naive dates/datetimes are consistently interpreted as UTC.
- `resolution <= 0` is rejected; the `datetime` column stays `datetime64` after a resume;
  `coinbase_premium` rejects unsupported args; `premium_pct` guards against a zero price; and
  an unexpected non-`arr` response surfaces a warning instead of an empty frame.
