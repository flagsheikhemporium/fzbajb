# Examples

Runnable scripts that hit the live velo.xyz endpoints. Each is self-contained and prints to
stdout — no arguments, no plotting dependencies. Run any of them with `uv`:

```bash
uv run python examples/01_quickstart.py
```

Start with `01`, a guided terminal app: it asks for a coin, metric, resolution and range,
then prints the equivalent Python call before fetching. The rest are plain scripts —
`02`–`07` teach the API surface, `08`–`10` show real analyses built on top of it.

## API basics

| Script | Shows |
|---|---|
| [`01_quickstart.py`](01_quickstart.py) | **Interactive.** A guided first fetch: pick a coin, metric, resolution and range. |
| [`02_resolutions.py`](02_resolutions.py) | The `Resolution` enum and the ccxt-style timeframe tokens (`1m`…`1w`). |
| [`03_last_n_candles.py`](03_last_n_candles.py) | `last=N` to fetch the last N candles without a begin date. |
| [`04_units_coins_dollars.py`](04_units_coins_dollars.py) | The `unit="coins"` / `"dollars"` toggle for OI / volume delta / liquidations. |
| [`05_discovery.py`](05_discovery.py) | `list_coins()` / `list_products()` to find valid symbols. |
| [`06_checkpoint_resume.py`](06_checkpoint_resume.py) | `checkpoint=` for crash-safe incremental fetch + resume. |
| [`07_custom_metric.py`](07_custom_metric.py) | Pass a custom `MetricSpec` without forking the library. |

## Analysis

| Script | Shows |
|---|---|
| [`08_funding_rate_analysis.py`](08_funding_rate_analysis.py) | Funding regime, extremes and a rolling mean over a year of daily funding. |
| [`09_open_interest_vs_price.py`](09_open_interest_vs_price.py) | Merge OI with price and correlate their daily changes. |
| [`10_coinbase_premium_signal.py`](10_coinbase_premium_signal.py) | The computed `coinbase_premium` as a US-demand proxy. |

## Reference

| Script | Shows |
|---|---|
| [`all_metrics.py`](all_metrics.py) | Fetch every supported metric to a separate CSV, using each file as a checkpoint. |

CSV output from the checkpoint examples lands in `examples/data/` (git-ignored).
