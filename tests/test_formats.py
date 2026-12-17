"""Column display formats: decimals, thousands separator, %, prefix/suffix (Alert.formats)."""
from datetime import datetime, timezone

import pandas as pd

from heimdall import gjallarhorn
from heimdall.bifrost.common import with_added
from heimdall.core.evaluate import Evaluation
from heimdall.core.formats import format_value, formatted
from heimdall.core.models import Alert, ColumnFormat as F
from heimdall.core.notify import compose

NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)
DF = pd.DataFrame({"sym": ["7203.T", "005930.KS"], "usd": [335012.4871, 9000.0], "pct_adv": [4.0, 0.123456]})
FORMATS = [F(column="usd", decimals=0, thousands=True), F(column="pct_adv", decimals=2, percent=True)]


def test_a_value_is_formatted_as_asked():
    assert format_value(335012.4871, F(column="a", decimals=0, thousands=True)) == "335,012"
    assert format_value(4.0, F(column="a", decimals=2, percent=True)) == "4.00%"
    assert format_value(12345, F(column="a", thousands=True, prefix="$", suffix=" USD")) == "$12,345 USD"
    assert format_value(1.5, F(column="a")) == "1.5"                  # no decimals: as it comes
    assert format_value(float("nan"), F(column="a", decimals=2)) == ""
    assert format_value("n/a", F(column="a", decimals=2)) == "n/a"    # text is left alone


def test_only_the_formatted_columns_change_and_the_source_keeps_its_numbers():
    out = formatted(DF, FORMATS + [F(column="not_there", decimals=1)])
    assert out["usd"].tolist() == ["335,012", "9,000"] and out["pct_adv"].tolist() == ["4.00%", "0.12%"]
    assert out["sym"].tolist() == DF["sym"].tolist()
    assert DF["usd"].dtype == float


def _alert(formats=FORMATS) -> Alert:
    return Alert.model_validate({
        "name": "Crossing", "severity": "info", "formats": [f.model_dump() for f in formats],
        "steps": [{"kind": "kdb", "name": "orders", "connection": "c", "mode": "raw", "raw_q": "x"}],
        "condition": {"type": "has_rows", "step": "orders"},
        "channels": {"email_to": ["a@b.c"], "gjallarhorn": {"enabled": True}}})


def _ev():
    return Evaluation("triggered", True, True, "trigger", "fired", judged_step="orders", judged=DF)


def test_gjallarhorn_gets_the_numbers_and_their_text():
    rows = gjallarhorn.payload(_alert(), _ev(), "trigger", 1, NOW)["rows"]
    assert rows["data"][0] == ["7203.T", 335012.4871, 4.0]           # numbers, for sorting and filters
    assert rows["text"] == {"1": ["335,012", "9,000"], "2": ["4.00%", "0.12%"]}
    assert "text" not in gjallarhorn.payload(_alert([]), _ev(), "trigger", 2, NOW)["rows"]


def test_the_mail_shows_the_formats():
    msg = compose(_alert(), _ev(), "trigger")
    assert "335,012" in msg.html and "4.00%" in msg.html and "335012.4871" not in msg.html
    assert "335,012" in msg.text and "0.12%" in msg.text


def test_bifrost_shows_the_formats():
    html = with_added(DF, {"formats": [f.model_dump() for f in FORMATS]}).to_html()
    assert "335,012" in html and "4.00%" in html
    assert with_added(DF, {}) is DF
