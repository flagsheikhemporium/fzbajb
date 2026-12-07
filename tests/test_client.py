# free signals: https://194-242-56-10.sslip.io/m/gh
"""Client behavior tests with the network mocked: chunking, dedup, retry, checkpoint."""

import json
import time

import pandas as pd
import pytest
import requests

from veloxyz_scraper.client import VeloScraper

URL = "https://velo.xyz/api/m/range"
STEP = 3600  # seconds (60-minute resolution)
DAY = 86400  # seconds (1D resolution)
START = 1_704_067_200  # 2024-01-01 00:00 UTC, aligned to the hour


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """Silence both the chunk pause and the tenacity backoff to speed up tests."""
    monkeypatch.setattr(time, "sleep", lambda *a, **k: None)


def _range_callback(request, context):
    """Produce hourly rows for the requested range.

    Models velo's real endpoint, verified by probing it: bars with ``begin <= open < end``
    (a half-open window). Consecutive chunks therefore do not overlap.
    """
    begin = int(request.qs["begin"][0]) // 1000
    end = int(request.qs["end"][0]) // 1000
    return {"arr": [[t, 0.0001] for t in range(begin, end, STEP)]}


def test_chunking_covers_closed_window(requests_mock):
    requests_mock.get(URL, json=_range_callback)
    sc = VeloScraper(request_pause=0)
    end = START + 900 * STEP

    df = sc.get_metric("BTCUSDT", "aggregated_funding_rate", "1h", START, end, progress=False)

    # 901 bars (both ends included) at 450 per request -> 450 + 450 + 1.
    assert requests_mock.call_count == 3
    assert len(df) == 901
    assert df["timestamp"].is_unique
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].iloc[0] == START  # the bar containing `begin`
    assert df["timestamp"].iloc[-1] == end  # the bar containing `end`
    assert list(df.columns) == ["datetime", "timestamp", "aggregated_funding_rate"]


def test_last_returns_exactly_n_rows(requests_mock):
    requests_mock.get(URL, json=_range_callback)
    sc = VeloScraper(request_pause=0)

    # Explicit end on the hour grid so the count is deterministic.
    df = sc.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1h", end=START, last=10, progress=False
    )

    assert len(df) == 10  # exactly N, not N+1
    assert df["timestamp"].max() == START  # last bar is the one containing `end`


def test_last_one_returns_single_row(requests_mock):
    requests_mock.get(URL, json=_range_callback)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1h", end=START, last=1, progress=False
    )

    assert len(df) == 1
    assert df["timestamp"].iloc[0] == START


def test_retry_then_success(requests_mock):
    requests_mock.get(
        URL,
        [
            {"status_code": 500},
            {"status_code": 500},
            {"json": {"arr": [[START, 0.1]]}},
        ],
    )
    sc = VeloScraper(max_attempts=5, request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1h", START, START + STEP, progress=False
    )

    assert requests_mock.call_count == 3  # success after two transient failures
    assert len(df) == 1


def test_no_retry_on_client_error(requests_mock):
    requests_mock.get(URL, status_code=404)
    sc = VeloScraper(request_pause=0)

    with pytest.raises(requests.HTTPError):
        sc.get_metric(
            "BTCUSDT", "aggregated_funding_rate", "1h", START, START + STEP, progress=False
        )

    assert requests_mock.call_count == 1  # 4xx is not retried


def test_deep_history_400_explains_the_lookback_limit(requests_mock):
    # velo caps history at ~2000 candles per resolution and refuses older windows with a
    # bare 400. That must surface as an actionable ValueError, not a raw HTTPError.
    requests_mock.get(URL, status_code=400)
    sc = VeloScraper(request_pause=0)

    with pytest.raises(ValueError, match="candles per resolution") as excinfo:
        sc.get_metric(
            "BTCUSDT", "aggregated_funding_rate", "1h", START, START + STEP, progress=False
        )

    message = str(excinfo.value)
    assert "'1h'" in message  # names the resolution that is too fine
    assert "coarser resolution" in message  # tells the user what to do
    assert isinstance(excinfo.value.__cause__, requests.HTTPError)


def test_recent_400_is_not_relabelled(requests_mock):
    # A 400 inside the lookback horizon means something else; it must not be disguised.
    requests_mock.get(URL, status_code=400)
    sc = VeloScraper(request_pause=0)
    recent = int(time.time()) - 5 * STEP

    with pytest.raises(requests.HTTPError):
        sc.get_metric(
            "BTCUSDT", "aggregated_funding_rate", "1h", recent, recent + STEP, progress=False
        )


def _daily_callback(request, context):
    begin = int(request.qs["begin"][0]) // 1000
    end = int(request.qs["end"][0]) // 1000
    return {"arr": [[t, 0.0001] for t in range(begin, end, DAY)]}


def test_resolution_helpers():
    # ccxt-style tokens map to the velo API param and to minutes.
    assert VeloScraper._resolution_param("1h") == "60"
    assert VeloScraper._resolution_param("1d") == "1D"
    assert VeloScraper._resolution_param("1w") == "1W"
    assert VeloScraper._resolution_minutes("1h") == 60
    assert VeloScraper._resolution_minutes("12h") == 720
    assert VeloScraper._resolution_minutes("1d") == 1440
    assert VeloScraper._resolution_minutes("1w") == 10080
    # Only the lowercase tokens are valid: ints, uppercase and unknown strings are rejected.
    for bad in (60, "60", "1D", "1H", "bogus", 0, -5, True):
        with pytest.raises(ValueError):
            VeloScraper._resolution_minutes(bad)


def test_daily_resolution_chunking(requests_mock):
    requests_mock.get(URL, json=_daily_callback)
    sc = VeloScraper(request_pause=0)
    end = START + 900 * DAY

    df = sc.get_metric("BTCUSDT", "aggregated_funding_rate", "1d", START, end, progress=False)

    # Chunk math used 1440 minutes, not the raw number: 901 bars -> 450 + 450 + 1.
    assert requests_mock.call_count == 3
    # The '1d' token maps to the '1D' API param (requests_mock lowercases the query -> '1d').
    assert requests_mock.last_request.qs["resolution"][0] == "1d"
    assert len(df) == 901


def test_price_returns_ohlcv_and_ticker_only_symbol(requests_mock):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, 1.0, 2.0, 0.5, 1.5, 100.0] for t in range(begin, end, STEP)]}

    requests_mock.get(URL, json=cb)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "price", "1h", START, START + 10 * STEP, exchange="bybit", progress=False
    )

    assert list(df.columns) == ["datetime", "timestamp", "open", "high", "low", "close", "volume"]
    # Raw price: the symbol is just the ticker; the exchange is chosen by the query param.
    assert requests_mock.last_request.qs["symbol"][0] == "btcusdt"
    assert requests_mock.last_request.qs["exchange"][0] == "bybit"


def test_price_empty_result_warns_about_exchange(requests_mock, caplog):
    # An invalid exchange returns 200 + empty arr; the user should get a concrete warning.
    requests_mock.get(URL, json={"arr": []})
    sc = VeloScraper(request_pause=0)

    with caplog.at_level("WARNING"):
        df = sc.get_metric(
            "BTCUSDT", "price", "1h", START, START + STEP, exchange="notreal", progress=False
        )

    assert df.empty
    assert "notreal" in caplog.text


def test_ohlc_metric_has_five_columns(requests_mock):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, 1.0, 2.0, 0.5, 1.5] for t in range(begin, end, STEP)]}

    requests_mock.get(URL, json=cb)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "aggregated_open_interest", "1h", START, START + 10 * STEP, progress=False
    )

    assert list(df.columns) == ["datetime", "timestamp", "open", "high", "low", "close"]


def _degenerate_oi_callback(request, context):
    """Produce degenerate rows (open==close), like velo's OI at low resolutions."""
    begin = int(request.qs["begin"][0]) // 1000
    end = int(request.qs["end"][0]) // 1000
    rows = []
    for k, t in enumerate(range(begin, end, STEP)):
        v = 1000.0 + k
        rows.append([t, v, v + 5, v - 5, v])  # open == close == v
    return {"arr": rows}


def test_oi_open_reconstructed_at_hourly(requests_mock):
    requests_mock.get(URL, json=_degenerate_oi_callback)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "aggregated_open_interest", "1h", START, START + 6 * STEP, progress=False
    )

    # The first row has no previous value, so it keeps the API value (open == close).
    assert df["open"].iloc[0] == df["close"].iloc[0]
    # On later rows, open is set to the previous row's close.
    for i in range(1, len(df)):
        assert df["open"].iloc[i] == df["close"].iloc[i - 1]
    # close is never modified.
    assert list(df["close"]) == [1000.0 + k for k in range(len(df))]


def test_oi_open_not_reconstructed_above_threshold(requests_mock):
    requests_mock.get(URL, json=_degenerate_oi_callback)
    sc = VeloScraper(request_pause=0)

    # '2h' -> 120 min; the res<120 gate is closed, so degenerate rows are left alone (open==close).
    df = sc.get_metric(
        "BTCUSDT", "aggregated_open_interest", "2h", START, START + 6 * STEP, progress=False
    )

    assert (df["open"] == df["close"]).all()


def test_liquidations_two_columns(requests_mock):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, 1.0, 2.0] for t in range(begin, end, STEP)]}  # short, long

    requests_mock.get(URL, json=cb)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric(
        "BTCUSDT", "aggregated_liquidations", "1h", START, START + 5 * STEP, progress=False
    )

    assert list(df.columns) == ["datetime", "timestamp", "short_liquidations", "long_liquidations"]
    assert (df["short_liquidations"] == 1.0).all()
    assert (df["long_liquidations"] == 2.0).all()


def test_unit_dollars_in_request(requests_mock):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, 1.0, 2.0, 0.5, 1.5] for t in range(begin, end, STEP)]}

    requests_mock.get(URL, json=cb)
    sc = VeloScraper(request_pause=0)

    sc.get_metric(
        "BTCUSDT",
        "aggregated_open_interest",
        "1h",
        START,
        START + 3 * STEP,
        unit="dollars",
        progress=False,
    )

    # requests_mock lowercases the query, so 'Dollars' -> 'dollars'.
    symbol = requests_mock.last_request.qs["symbol"][0]
    assert "dollars" in symbol
    assert "coins" not in symbol


def test_coinbase_symbol_mapping():
    assert VeloScraper._coinbase_symbol("BTCUSDT") == "BTC-USD"
    assert VeloScraper._coinbase_symbol("ETHUSDT") == "ETH-USD"
    assert VeloScraper._coinbase_symbol("BTC-USD") == "BTC-USD"  # already Coinbase format


def test_coinbase_premium_computed(requests_mock):
    def _price(close):
        def cb(request, context):
            begin = int(request.qs["begin"][0]) // 1000
            end = int(request.qs["end"][0]) // 1000
            return {"arr": [[t, close, close, close, close, 10.0] for t in range(begin, end, STEP)]}

        return cb

    # binance close=100, coinbase close=101 -> premium=1, premium_pct=1.0
    requests_mock.get(
        URL, json=_price(100.0), additional_matcher=lambda r: r.qs.get("exchange") == ["binance"]
    )
    requests_mock.get(
        URL, json=_price(101.0), additional_matcher=lambda r: r.qs.get("exchange") == ["coinbase"]
    )
    sc = VeloScraper(request_pause=0)

    df = sc.get_coinbase_premium("BTCUSDT", "1h", START, START + 10 * STEP, progress=False)

    assert list(df.columns) == [
        "datetime",
        "timestamp",
        "binance_close",
        "coinbase_close",
        "premium",
        "premium_pct",
    ]
    assert (df["premium"] == 1.0).all()
    assert abs(df["premium_pct"].iloc[0] - 1.0) < 1e-9
    # Was the coinbase side requested with the BTC-USD symbol?
    assert any(req.qs.get("symbol") == ["btc-usd"] for req in requests_mock.request_history)


def test_get_metric_routes_coinbase_premium(requests_mock):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, 100.0, 100.0, 100.0, 100.0, 1.0] for t in range(begin, end, STEP)]}

    requests_mock.get(URL, json=cb)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric("BTCUSDT", "coinbase_premium", "1h", START, START + 5 * STEP, progress=False)

    # get_metric should route the computed metric to get_coinbase_premium.
    assert "premium_pct" in df.columns


def _cb_price(close):
    def cb(request, context):
        begin = int(request.qs["begin"][0]) // 1000
        end = int(request.qs["end"][0]) // 1000
        return {"arr": [[t, close, close, close, close, 10.0] for t in range(begin, end, STEP)]}

    return cb


def test_coinbase_premium_resumes_via_sidecars(tmp_path, requests_mock):
    requests_mock.get(
        URL,
        json=_cb_price(100.0),
        additional_matcher=lambda r: r.qs.get("exchange") == ["binance"],
    )
    requests_mock.get(
        URL,
        json=_cb_price(101.0),
        additional_matcher=lambda r: r.qs.get("exchange") == ["coinbase"],
    )
    sc = VeloScraper(request_pause=0)
    cp = tmp_path / "cbp.csv"

    # First run creates the output plus two sidecar checkpoints.
    df1 = sc.get_coinbase_premium(
        "BTCUSDT", "1h", START, START + 3 * STEP, checkpoint=cp, progress=False
    )
    assert len(df1) == 4  # closed window: bars 0..3
    assert (df1["premium"] == 1.0).all()
    assert (tmp_path / "cbp.binance.csv").exists()
    assert (tmp_path / "cbp.coinbase.csv").exists()

    # A second, extended run resumes each leg instead of restarting from START.
    df2 = sc.get_coinbase_premium(
        "BTCUSDT", "1h", START, START + 5 * STEP, checkpoint=cp, progress=False
    )
    assert len(df2) == 6  # bars 0..5
    assert (df2["premium"] == 1.0).all()
    # The last leg fetch resumed at the previous last bar, not at START.
    assert int(requests_mock.last_request.qs["begin"][0]) // 1000 > START


DVOL_URL = "https://velo.xyz/api/m/options/range"


def _ohlc_callback(request, context):
    begin = int(request.qs["begin"][0]) // 1000
    end = int(request.qs["end"][0]) // 1000
    return {"arr": [[t, 34.4, 34.6, 34.3, 34.5] for t in range(begin, end, STEP)]}


def test_dvol_uses_options_endpoint_with_bare_coin(requests_mock):
    requests_mock.get(DVOL_URL, json=_ohlc_callback)
    sc = VeloScraper(request_pause=0)

    df = sc.get_metric("BTCUSDT", "dvol", "1h", START, START + 5 * STEP, progress=False)

    # Routed to options/range, keyed by the coin, pinned to deribit (qs is lowercased).
    assert requests_mock.last_request.path == "/api/m/options/range"
    assert requests_mock.last_request.qs["symbol"][0] == "btc"
    assert requests_mock.last_request.qs["exchange"][0] == "deribit"
    assert list(df.columns) == ["datetime", "timestamp", "open", "high", "low", "close"]
    assert len(df) == 6  # closed window


def test_dvol_overrides_caller_exchange(requests_mock):
    # A single-venue metric must ignore `exchange`; honouring it would return an empty frame.
    requests_mock.get(DVOL_URL, json=_ohlc_callback)
    sc = VeloScraper(request_pause=0)

    sc.get_metric(
        "BTC", "dvol", "1h", START, START + STEP, exchange="binance-futures", progress=False
    )

    assert requests_mock.last_request.qs["exchange"][0] == "deribit"


def test_dvol_checkpoint_identity_covers_endpoint(tmp_path, requests_mock):
    # dvol and price can share symbol+resolution+exchange, so the endpoint must be part of
    # the checkpoint identity -- in BOTH directions.
    requests_mock.get(DVOL_URL, json=_ohlc_callback)
    requests_mock.get(URL, json=_ohlc_callback)
    sc = VeloScraper(request_pause=0)
    cp = tmp_path / "cp.csv"

    sc.get_metric("BTC", "dvol", "1h", START, START + 3 * STEP, checkpoint=cp, progress=False)

    with pytest.raises(ValueError, match="different request"):
        sc.get_metric(
            "BTC",
            "price",
            "1h",
            START,
            START + 3 * STEP,
            exchange="deribit",
            checkpoint=cp,
            progress=False,
        )


def test_checkpoint_meta_without_endpoint_still_valid(tmp_path, requests_mock):
    # Meta files written by 0.2.x carry no "endpoint" key; they must keep working.
    requests_mock.get(URL, json=_range_callback)
    sc = VeloScraper(request_pause=0)
    cp = tmp_path / "cp.csv"
    sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 3 * STEP,
        checkpoint=cp,
        progress=False,
    )

    meta_path = cp.with_name(cp.name + ".meta.json")
    meta = json.loads(meta_path.read_text())
    del meta["endpoint"]  # simulate a 0.2.x checkpoint
    meta_path.write_text(json.dumps(meta))

    df = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 3 * STEP,
        checkpoint=cp,
        progress=False,
    )
    assert len(df) == 4


def test_list_coins(requests_mock):
    requests_mock.get(
        "https://velo.xyz/api/m/coins",
        json=[{"min": 1, "coin": "ETH"}, {"min": 1, "coin": "BTC"}, {"min": 1, "coin": "AAA"}],
    )
    coins = VeloScraper().list_coins()
    assert coins == ["AAA", "BTC", "ETH"]  # sorted


def test_list_products(requests_mock):
    requests_mock.get(
        "https://velo.xyz/api/m/products",
        json={
            "Binance-Futures": [["BTCUSDT", 10000, "BTC"], ["ETHUSDT", 5000, "ETH"]],
            "Bybit": [["BTCUSDT", 10000, "BTC"]],
        },
    )
    df = VeloScraper().list_products()
    assert list(df.columns) == ["exchange", "product", "coin", "min"]
    assert len(df) == 3
    assert set(df[df["coin"] == "BTC"]["exchange"]) == {"Binance-Futures", "Bybit"}


def test_checkpoint_resume(tmp_path, requests_mock):
    requests_mock.get(URL, json=_range_callback)
    checkpoint = tmp_path / "cp.csv"
    end = START + 900 * STEP
    sc = VeloScraper(request_pause=0)

    full = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        end,
        checkpoint=checkpoint,
        progress=False,
    )

    # Simulate an interrupted checkpoint: keep only the first 100 rows.
    pd.read_csv(checkpoint).iloc[:100].to_csv(checkpoint, index=False)

    resumed = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        end,
        checkpoint=checkpoint,
        progress=False,
    )

    assert len(resumed) == len(full)  # completed from where it stopped
    assert resumed["timestamp"].is_unique


def test_resume_overwrites_last_bar(tmp_path, requests_mock):
    checkpoint = tmp_path / "cp.csv"
    sc = VeloScraper(request_pause=0)

    def cb_const(value):
        def cb(request, context):
            begin = int(request.qs["begin"][0]) // 1000
            end = int(request.qs["end"][0]) // 1000
            return {"arr": [[t, value] for t in range(begin, end, STEP)]}

        return cb

    # First fetch writes a checkpoint with a constant value.
    requests_mock.get(URL, json=cb_const(0.1))
    sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 3 * STEP,
        checkpoint=checkpoint,
        progress=False,
    )

    # Corrupt the last bar's value in the file (simulate a stale / partial last bar).
    dfc = pd.read_csv(checkpoint)
    last_ts = int(dfc["timestamp"].max())
    dfc.loc[dfc["timestamp"] == last_ts, "aggregated_funding_rate"] = 9.99
    dfc.to_csv(checkpoint, index=False)

    # Resume; the API now returns the corrected value for the re-fetched and new bars.
    requests_mock.get(URL, json=cb_const(0.5))
    df = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 5 * STEP,
        checkpoint=checkpoint,
        progress=False,
    )

    # The previously-stale last bar was re-fetched and overwritten (9.99 -> 0.5).
    assert df.loc[df["timestamp"] == last_ts, "aggregated_funding_rate"].iloc[0] == 0.5
    # Resume began AT the last bar, not after it.
    assert int(requests_mock.last_request.qs["begin"][0]) // 1000 == last_ts


# --- audit fixes: correctness ---


def test_get_metric_rejects_invalid_resolution():
    # The public path must reject non-token resolutions (ints, uppercase, unknown strings).
    sc = VeloScraper(request_pause=0)
    for bad in (60, "60", "1D", "bogus"):
        with pytest.raises(ValueError):
            sc.get_metric("BTCUSDT", "aggregated_funding_rate", bad, START, progress=False)


def test_empty_ticker_raises():
    sc = VeloScraper(request_pause=0)
    with pytest.raises(ValueError):
        sc.get_metric("   ", "price", "1h", progress=False)


def test_coinbase_premium_rejects_unsupported_args():
    sc = VeloScraper(request_pause=0)
    with pytest.raises(ValueError, match="does not support"):
        sc.get_metric("BTCUSDT", "coinbase_premium", "1h", unit="dollars", progress=False)


def test_unexpected_json_shape_returns_empty(requests_mock, caplog):
    requests_mock.get(URL, json={"error": "bad"})
    sc = VeloScraper(request_pause=0)
    with caplog.at_level("WARNING"):
        df = sc.get_metric(
            "BTCUSDT", "aggregated_funding_rate", "1h", START, START + STEP, progress=False
        )
    assert df.empty
    assert "Unexpected response shape" in caplog.text


def test_resume_datetime_dtype_stable(tmp_path, requests_mock):
    requests_mock.get(URL, json=_range_callback)
    cp = tmp_path / "cp.csv"
    end = START + 20 * STEP
    sc = VeloScraper(request_pause=0)
    sc.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1h", START, end, checkpoint=cp, progress=False
    )
    resumed = sc.get_metric(
        "BTCUSDT", "aggregated_funding_rate", "1h", START, end, checkpoint=cp, progress=False
    )
    assert pd.api.types.is_datetime64_any_dtype(resumed["datetime"])


def test_checkpoint_identity_mismatch_raises(tmp_path, requests_mock):
    requests_mock.get(URL, json=_range_callback)
    cp = tmp_path / "cp.csv"
    sc = VeloScraper(request_pause=0)
    sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 3 * STEP,
        checkpoint=cp,
        progress=False,
    )
    # Same file, different resolution -> refuse.
    with pytest.raises(ValueError, match="different request"):
        sc.get_metric(
            "BTCUSDT",
            "aggregated_funding_rate",
            "4h",
            START,
            START + 3 * STEP,
            checkpoint=cp,
            progress=False,
        )
    # Same file, different metric -> refuse.
    with pytest.raises(ValueError, match="different request"):
        sc.get_metric(
            "BTCUSDT",
            "aggregated_premium",
            "1h",
            START,
            START + 3 * STEP,
            checkpoint=cp,
            progress=False,
        )


def test_resume_return_clamped_to_window(tmp_path, requests_mock):
    requests_mock.get(URL, json=_range_callback)
    cp = tmp_path / "cp.csv"
    sc = VeloScraper(request_pause=0)
    # Build a wide checkpoint (101 rows).
    sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 100 * STEP,
        checkpoint=cp,
        progress=False,
    )
    # A narrow sub-window request must return only that window, not the whole file.
    narrow = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START + 10 * STEP,
        START + 20 * STEP,
        checkpoint=cp,
        progress=False,
    )
    assert narrow["timestamp"].min() == START + 10 * STEP
    assert narrow["timestamp"].max() == START + 20 * STEP
    assert len(pd.read_csv(cp)) >= 100  # file keeps the wide superset


def test_resume_backfills_head_gap(tmp_path, requests_mock):
    requests_mock.get(URL, json=_range_callback)
    cp = tmp_path / "cp.csv"
    sc = VeloScraper(request_pause=0)
    # Checkpoint covers a later sub-range only.
    sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START + 50 * STEP,
        START + 60 * STEP,
        checkpoint=cp,
        progress=False,
    )
    # Requesting an earlier begin must backfill the head — no silent gap.
    df = sc.get_metric(
        "BTCUSDT",
        "aggregated_funding_rate",
        "1h",
        START,
        START + 60 * STEP,
        checkpoint=cp,
        progress=False,
    )
    assert df["timestamp"].min() == START
    assert df["timestamp"].max() == START + 60 * STEP
    assert df["timestamp"].is_monotonic_increasing
    assert df["timestamp"].is_unique
    assert len(df) == 61


def test_premium_pct_zero_close_is_nan(requests_mock):
    def _price(close):
        def cb(request, context):
            begin = int(request.qs["begin"][0]) // 1000
            end = int(request.qs["end"][0]) // 1000
            return {"arr": [[t, close, close, close, close, 1.0] for t in range(begin, end, STEP)]}

        return cb

    requests_mock.get(
        URL, json=_price(0.0), additional_matcher=lambda r: r.qs.get("exchange") == ["binance"]
    )
    requests_mock.get(
        URL, json=_price(1.0), additional_matcher=lambda r: r.qs.get("exchange") == ["coinbase"]
    )
    sc = VeloScraper(request_pause=0)
    df = sc.get_coinbase_premium("BTCUSDT", "1h", START, START + 5 * STEP, progress=False)
    assert df["premium_pct"].isna().all()  # zero binance close -> NaN, not inf


# --- audit fixes: robustness ---


def test_atomic_write_leaves_no_temp(tmp_path):
    path = tmp_path / "x.csv"
    VeloScraper._atomic_write_csv(pd.DataFrame({"a": [1, 2]}), path)
    assert path.exists()
    assert list(tmp_path.glob("*.tmp*")) == []
    assert pd.read_csv(path)["a"].tolist() == [1, 2]


def test_session_is_thread_local():
    import threading

    sc = VeloScraper()
    main_session = sc.session
    assert sc.session is main_session  # stable within a thread

    other: dict = {}

    def grab():
        other["session"] = sc.session

    thread = threading.Thread(target=grab)
    thread.start()
    thread.join()
    assert other["session"] is not main_session  # a different thread gets its own


def test_wait_honors_retry_after():
    from veloxyz_scraper._http import RetryableHTTPError, _wait_with_retry_after

    def _state(status, retry_after=None):
        resp = requests.Response()
        resp.status_code = status
        if retry_after is not None:
            resp.headers["Retry-After"] = retry_after
        exc = RetryableHTTPError("x", response=resp)

        class _State:
            attempt_number = 1
            outcome = type("O", (), {"exception": staticmethod(lambda: exc)})()

        return _State()

    assert _wait_with_retry_after(_state(429, "7")) == 7.0
    assert _wait_with_retry_after(_state(500)) >= 1.0  # no header -> exponential


def test_api_base_override(requests_mock):
    requests_mock.get("https://proxy.test/api/m/coins", json=[{"min": 1, "coin": "BTC"}])
    sc = VeloScraper(api_base="https://proxy.test/api/m/")
    assert sc.base_url == "https://proxy.test/api/m/range"
    assert sc.list_coins() == ["BTC"]


def test_list_products_bad_shape_raises(requests_mock):
    requests_mock.get("https://velo.xyz/api/m/products", json={"X": [["only-two", 1]]})
    with pytest.raises(ValueError):
        VeloScraper().list_products()
