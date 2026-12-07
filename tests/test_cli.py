# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""CLI tests via typer's CliRunner (network mocked)."""

from typer.testing import CliRunner

from veloxyz_scraper.cli import app

runner = CliRunner()
URL = "https://velo.xyz/api/m/range"


def _arr(request, context):
    begin = int(request.qs["begin"][0]) // 1000
    end = int(request.qs["end"][0]) // 1000
    return {"arr": [[t, 0.0001] for t in range(begin, end, 3600)]}


def test_cli_requires_metric(tmp_path):
    result = runner.invoke(app, ["fetch", "--out", str(tmp_path / "x.csv")])
    assert result.exit_code != 0
    assert "metric" in result.output.lower()


def test_cli_fetch_writes_csv(tmp_path, requests_mock):
    requests_mock.get(URL, json=_arr)
    out = tmp_path / "x.csv"
    result = runner.invoke(
        app,
        [
            "fetch",
            "--metric",
            "aggregated_funding_rate",
            "--resolution",
            "1h",
            "--last",
            "5",
            "--out",
            str(out),
            "--quiet",
        ],
    )
    assert result.exit_code == 0, result.output
    assert out.exists()


def test_cli_begin_last_conflict(tmp_path):
    result = runner.invoke(
        app,
        [
            "fetch",
            "--metric",
            "price",
            "--begin",
            "2024-01-01",
            "--last",
            "5",
            "--out",
            str(tmp_path / "x.csv"),
        ],
    )
    assert result.exit_code == 1
    # A clean error message, not a raw traceback.
    assert "cannot be used together" in result.output
    assert "Traceback" not in result.output
