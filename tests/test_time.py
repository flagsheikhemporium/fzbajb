"""Time conversion and range resolution tests."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from veloxyz_scraper.client import VeloScraper

sc = VeloScraper()


def test_int_seconds_to_ms():
    assert sc._convert_to_timestamp_ms(1_700_000_000) == 1_700_000_000_000


def test_int_ms_passthrough():
    assert sc._convert_to_timestamp_ms(1_700_000_000_000) == 1_700_000_000_000


def test_str_date():
    expected = int(pd.Timestamp("2024-01-01").timestamp() * 1000)
    assert sc._convert_to_timestamp_ms("2024-01-01") == expected


def test_datetime():
    dt = datetime(2024, 1, 1, tzinfo=UTC)
    assert sc._convert_to_timestamp_ms(dt) == int(dt.timestamp() * 1000)


def test_naive_inputs_are_utc_and_agree():
    # A naive string, a naive datetime and a tz-aware UTC datetime must all agree,
    # regardless of the machine's local timezone.
    expected = int(pd.Timestamp("2024-01-01", tz="UTC").timestamp() * 1000)
    assert sc._convert_to_timestamp_ms("2024-01-01") == expected
    assert sc._convert_to_timestamp_ms(datetime(2024, 1, 1)) == expected
    assert sc._convert_to_timestamp_ms(datetime(2024, 1, 1, tzinfo=UTC)) == expected


def test_bool_rejected():
    # bool is a subclass of int; it must not be accepted as a date by accident.
    with pytest.raises(ValueError):
        sc._convert_to_timestamp_ms(True)


def test_resolve_default_begin_is_30_days():
    begin_ms, end_ms = sc._resolve_range(None, "2024-02-01")
    assert end_ms - begin_ms == 30 * 24 * 60 * 60 * 1000


def test_resolve_begin_after_end_raises():
    with pytest.raises(ValueError):
        sc._resolve_range("2024-02-01", "2024-01-01")


# --- last (last N candles) and DATA_START clamping ---

DAY_MS = 24 * 60 * 60 * 1000


def test_last_returns_exactly_n_bars():
    # The window is closed on both sides, so N bars span (N-1) steps.
    step = 60 * 60 * 1000
    begin_ms, end_ms = sc._resolve_range(None, "2024-02-01", last=1000, resolution_minutes=60)
    assert (end_ms - begin_ms) // step + 1 == 1000


def test_last_scales_with_resolution():
    # Same candle count, different resolution -> different duration; still exactly N bars.
    b1, e1 = sc._resolve_range(None, "2024-02-01", last=500, resolution_minutes=240)
    assert (e1 - b1) // (240 * 60 * 1000) + 1 == 500
    b2, e2 = sc._resolve_range(None, "2024-02-01", last=10, resolution_minutes=1440)  # 1D
    assert (e2 - b2) // DAY_MS + 1 == 10


def test_last_one_is_single_bar():
    # last=1 -> a single-bar window (begin == end), not an error.
    begin_ms, end_ms = sc._resolve_range(None, "2024-02-01", last=1, resolution_minutes=60)
    assert begin_ms == end_ms


def test_last_and_begin_conflict_raises():
    with pytest.raises(ValueError, match="cannot be used together"):
        sc._resolve_range("2024-01-01", "2024-02-01", last=100, resolution_minutes=60)


def test_last_non_positive_raises():
    with pytest.raises(ValueError):
        sc._resolve_range(None, "2024-02-01", last=0, resolution_minutes=60)
    with pytest.raises(ValueError):
        sc._resolve_range(None, "2024-02-01", last=-5, resolution_minutes=60)


def test_clamp_explicit_begin_before_data_start():
    from veloxyz_scraper import DATA_START_MS

    begin_ms, _ = sc._resolve_range("2019-01-01", "2022-01-01")
    assert begin_ms == DATA_START_MS


def test_clamp_last_exceeding_data_start():
    from veloxyz_scraper import DATA_START_MS

    # end 2021-06-01, last=100000 hours -> begin ~2010 -> clamped to DATA_START.
    begin_ms, _ = sc._resolve_range(None, "2021-06-01", last=100_000, resolution_minutes=60)
    assert begin_ms == DATA_START_MS


def _ms(ts: str) -> int:
    return int(pd.Timestamp(ts, tz="UTC").timestamp() * 1000)


def test_alignment_snaps_both_ends_to_the_containing_bar():
    # 12:37 -> 14:37 at hourly: both ends snap down to the bar that contains them.
    b, e = sc._resolve_range(_ms("2024-06-01 12:37:00"), _ms("2024-06-01 14:37:00"), None, 60)
    assert b == _ms("2024-06-01 12:00:00")
    assert e == _ms("2024-06-01 14:00:00")


def test_alignment_is_idempotent_on_grid():
    # An already-aligned pair must resolve to itself; get_coinbase_premium re-resolves the
    # window it already computed, so a non-idempotent alignment would widen it every hop.
    begin, end = _ms("2024-06-01 12:00:00"), _ms("2024-06-01 15:00:00")
    assert sc._resolve_range(begin, end, None, 60) == (begin, end)


def test_on_grid_end_bar_is_included():
    # The bar AT an on-grid `end` belongs to the window (closed on both sides).
    begin, end = _ms("2024-06-01 12:00:00"), _ms("2024-06-01 15:00:00")
    _, e = sc._resolve_range(begin, end, None, 60)
    assert e == end  # 15:00 is the last bar, not dropped
