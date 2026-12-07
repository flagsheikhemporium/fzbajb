# free signals: https://194-242-56-10.sslip.io/m/gh
"""Metric resolution and symbol-payload building tests."""

import pytest

from veloxyz_scraper.metrics import (
    DEFAULT_EXCHANGES,
    METRICS,
    SPOT_EXCHANGES,
    Metric,
    MetricSpec,
    build_symbol_payload,
    resolve_metric,
    to_coin_symbol,
)


def test_build_payload_funding_shape():
    payload = build_symbol_payload("BTCUSDT", "aggregated_funding_rate")
    assert payload.startswith("BTCUSDT#")
    assert payload.endswith("funding_rate#aggregated#Rate (%)#Open Interest Weighted#Average")
    for exchange in DEFAULT_EXCHANGES:
        assert exchange in payload


def test_build_payload_custom_exchanges():
    # aggregated_premium; the tail matches velo.xyz's canonical string exactly.
    payload = build_symbol_payload("ETHUSDT", "aggregated_premium", exchanges=["binance-futures"])
    assert payload == (
        "ETHUSDT#binance-futures#premium#aggregated#Open Interest Weighted#(%)#Average"
    )


def test_resolve_str_and_enum_equivalent():
    assert resolve_metric("aggregated_funding_rate") is resolve_metric(
        Metric.aggregated_funding_rate
    )


def test_resolve_passes_through_spec():
    spec = MetricSpec("custom", "custom#tail")
    assert resolve_metric(spec) is spec


def test_resolve_unknown_metric_raises():
    with pytest.raises(ValueError):
        resolve_metric("does_not_exist")


def test_resolve_computed_metric_raises():
    # coinbase_premium is not a single API metric; resolve_metric must raise clearly.
    with pytest.raises(ValueError, match="computed metric"):
        resolve_metric("coinbase_premium")
    with pytest.raises(ValueError, match="computed metric"):
        resolve_metric(Metric.coinbase_premium)


def test_price_payload_is_ticker_only():
    # Raw price: the symbol is just the ticker (the exchange is chosen by the query param).
    assert build_symbol_payload("BTCUSDT", "price") == "BTCUSDT"


def test_spot_volume_delta_uses_spot_exchanges():
    payload = build_symbol_payload("BTCUSDT", "aggregated_spot_volume_delta")
    for exchange in SPOT_EXCHANGES:
        assert f"#{exchange}#" in f"#{payload}#"
    # futures-only exchanges must not appear in a spot metric
    assert "hyperliquid" not in payload
    assert payload.endswith("spotvol#aggregated#Coins#Delta")


def test_open_interest_uses_validated_tail():
    payload = build_symbol_payload("BTCUSDT", "aggregated_open_interest")
    assert payload.endswith("open_interest#aggregated#Coins#Candles")


def test_explicit_exchanges_override_spec():
    payload = build_symbol_payload("BTCUSDT", "aggregated_spot_volume_delta", exchanges=["binance"])
    assert payload == "BTCUSDT#binance#spotvol#aggregated#Coins#Delta"


def test_volume_delta_tail_and_unit():
    payload = build_symbol_payload("BTCUSDT", "aggregated_volume_delta")
    assert payload.endswith("volume#aggregated#Coins#Delta")
    for exchange in DEFAULT_EXCHANGES:  # futures exchange set
        assert exchange in payload
    dollars = build_symbol_payload("BTCUSDT", "aggregated_volume_delta", unit="dollars")
    assert dollars.endswith("volume#aggregated#Dollars#Delta")


def test_liquidations_spec_and_tail():
    spec = METRICS[Metric.aggregated_liquidations]
    assert spec.columns == ("short_liquidations", "long_liquidations")
    payload = build_symbol_payload("BTCUSDT", "aggregated_liquidations")
    assert payload.endswith("liquidations#aggregated#Coins#Standard")


def test_unit_dollars_swaps_token():
    payload = build_symbol_payload("BTCUSDT", "aggregated_open_interest", unit="dollars")
    assert payload.endswith("open_interest#aggregated#Dollars#Candles")
    assert "Coins" not in payload


def test_unit_coins_explicit_is_default():
    payload = build_symbol_payload("BTCUSDT", "aggregated_open_interest", unit="coins")
    assert payload.endswith("open_interest#aggregated#Coins#Candles")


def test_unit_on_rate_metric_raises():
    with pytest.raises(ValueError):
        build_symbol_payload("BTCUSDT", "aggregated_funding_rate", unit="dollars")


def test_unit_on_price_raises():
    with pytest.raises(ValueError):
        build_symbol_payload("BTCUSDT", "price", unit="dollars")


def test_unit_invalid_raises():
    with pytest.raises(ValueError):
        build_symbol_payload("BTCUSDT", "aggregated_open_interest", unit="euros")


# --- dvol (Deribit volatility index; a different endpoint keyed by the bare coin) ---


def test_dvol_spec_targets_options_endpoint():
    spec = METRICS[Metric.dvol]
    assert spec.endpoint == "options/range"
    assert spec.exchange_param == "deribit"  # single-venue index
    assert spec.payload_tail is None  # symbol is the coin alone
    assert spec.coin_symbol is True
    assert spec.open_from_prev_close is False  # velo returns real OHLC here


def test_dvol_payload_is_bare_coin():
    # Whatever market ticker the caller passes, the symbol sent is the coin.
    for ticker in ("BTC", "BTCUSDT", "BTCUSDC", "BTC-USD", "btcusdt"):
        assert build_symbol_payload(ticker, "dvol") == "BTC"
    assert build_symbol_payload("ETHUSDT", "dvol") == "ETH"


def test_to_coin_symbol():
    assert to_coin_symbol("BTCUSDT") == "BTC"
    assert to_coin_symbol("ETH-USD") == "ETH"
    assert to_coin_symbol("SOL") == "SOL"
    assert to_coin_symbol(" btcperp ") == "BTC"
    # A ticker that is only a quote suffix must not be stripped to nothing.
    assert to_coin_symbol("USDT") == "USDT"


def test_dvol_rejects_unit():
    # payload_tail is None, and the error must name the metric it was called for.
    with pytest.raises(ValueError, match="dvol"):
        build_symbol_payload("BTCUSDT", "dvol", unit="dollars")


def test_default_metrics_use_range_endpoint():
    # Only the options indices deviate; everything else stays on `range`.
    for metric, spec in METRICS.items():
        if metric is not Metric.dvol:
            assert spec.endpoint == "range"
            assert spec.exchange_param is None
            assert spec.coin_symbol is False
