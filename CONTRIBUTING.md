# Contributing

Thanks for your interest in improving veloxyz-scraper.

## Development setup

The project uses [uv](https://docs.astral.sh/uv/).

```bash
uv sync            # create the venv and install runtime + dev dependencies
```

## Checks

All of these must pass (CI runs them on every push/PR):

```bash
uv run pytest         # tests — the network is mocked, so no internet is needed
uv run ruff check     # lint
uv run ruff format --check
uvx basedpyright src/ # type check
uv build              # sdist + wheel build
```

Please add or update tests for any behavior change, and keep tests network-free
(`requests-mock` is available; a live call in the suite is a bug).

## Adding a metric

velo exposes metrics via a `#`-joined `symbol` payload. Capture the exact request from a
velo chart (browser dev tools → Network → `/api/m/range?...`), then either:

- pass a `MetricSpec(name, tail)` to `get_metric` (no code change needed), or
- to contribute it upstream, add a **verified** `MetricSpec` to the `METRICS` dict in
  `src/veloxyz_scraper/metrics.py` with a test.

## Commit / PR

- Keep changes focused; update `CHANGELOG.md` under `## [Unreleased]`.
- Describe what you verified (which check passed, any live check you ran).

## Note

This is an unofficial client for velo.xyz's free chart endpoints (undocumented, may change).
Please keep it key-free and respect Velo's terms of service.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
