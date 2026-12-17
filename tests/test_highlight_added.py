"""Colouring the lines an alert added since its last notification (Rearm.highlight_added)."""
from datetime import datetime, timezone

import pandas as pd

from heimdall import gjallarhorn
from heimdall.bifrost.common import ADDED_TINTS, with_added
from heimdall.core import conditions
from heimdall.core.evaluate import AlertState, added_rows, evaluate_alert
from heimdall.core.models import Alert, Rearm
from heimdall.core.notify import SEVERITY_TINTS, compose

NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)


class Res:
    def __init__(self, df):
        self.df = df

    def kdb(self, name):
        return self

    def query(self, q):
        return self.df.copy()


def _alert(highlight=True, severity="info") -> Alert:
    return Alert.model_validate({
        "name": "Crossing", "severity": severity,
        "steps": [{"kind": "kdb", "name": "orders", "connection": "c", "mode": "raw", "raw_q": "x"}],
        "condition": {"type": "has_rows", "step": "orders"},
        "rearm": {"mode": "delta", "delta_measure": "rows", "delta_key": "basket,sym,side",
                  "delta_amount": 1, "delta_direction": "up", "highlight_added": highlight},
        "channels": {"gjallarhorn": {"enabled": True}}})


A = pd.DataFrame({"basket": ["C1", "C2"], "sym": ["X", "X"], "side": ["buy", "sell"], "size": [1, 2]})
# A new client, and one more line under C1/X/buy; C2/X/sell unchanged.
B = pd.DataFrame({"basket": ["C1", "C1", "C2", "C3"], "sym": ["X"] * 4,
                  "side": ["buy", "buy", "sell", "sell"], "size": [1, 5, 2, 9]})


def _run(alert, df, state):
    ev = evaluate_alert(alert, Res(df), state, NOW)
    if ev.notify == "trigger":
        state.delta_ref, state.last_notified_at = ev.delta_value, NOW
    state.last_triggered, state.last_status = ev.condition_met, ev.status
    return ev


def test_added_keys_are_new_keys_or_keys_with_more_rows():
    r = Rearm(mode="delta", delta_measure="rows", delta_key="k")
    assert conditions.added_keys(r, {"a": 1, "b": 2}, {"a": 2, "b": 1, "c": 1}) == {"a", "c"}
    v = Rearm(mode="delta", delta_measure="value", delta_column="px", delta_key="k")
    assert conditions.added_keys(v, {"a": 1}, {"a": 5, "c": 1}) == {"c"}      # a value rising adds no line


def test_the_lines_added_since_the_last_notification_are_found():
    a, state = _alert(), AlertState()
    first = _run(a, A, state)
    assert first.notify == "trigger" and added_rows(a, first, first.judged) == []   # first firing: nothing to compare
    ev = _run(a, B, state)
    assert ev.notify == "trigger"
    assert added_rows(a, ev, ev.judged) == [0, 1, 3]          # C1/X/buy has one more line, C3 is new
    assert _run(a, B, state).notify is None                    # nothing added: quiet


def test_switched_off_nothing_is_coloured():
    a, state = _alert(highlight=False), AlertState()
    _run(a, A, state)
    ev = _run(a, B, state)
    assert ev.notify == "trigger" and not ev.added_keys and added_rows(a, ev, ev.judged) == []


def _second(severity="info"):
    a, state = _alert(severity=severity), AlertState()
    _run(a, A, state)
    return a, _run(a, B, state)


def test_gjallarhorn_gets_the_positions_to_colour():
    a, ev = _second()
    data = gjallarhorn.payload(a, ev, "trigger", 7, NOW)
    assert data["rows"]["added"] == [0, 1, 3] and data["severity"] == "info"
    a, first = _alert(), AlertState()
    ev1 = _run(a, A, first)
    assert "added" not in gjallarhorn.payload(a, ev1, "trigger", 8, NOW)["rows"]


def test_the_mail_colours_the_added_lines_in_the_severity_tint():
    a, ev = _second("critical")
    msg = compose(a, ev, "trigger")
    tint = SEVERITY_TINTS["critical"]
    assert msg.html.count(f'<tr style="background:{tint}">') == 3
    assert "3 line(s) added since the last notification are highlighted." in msg.text


def test_bifrost_colours_the_added_lines():
    df = B.reset_index(drop=True)
    styled = with_added(df, {"added": [1], "severity": "warning"})
    html = styled.to_html()
    assert ADDED_TINTS["warning"] in html
    assert with_added(df, {"rows": []}) is df                  # nothing added: the plain table


def test_the_pop_up_has_no_firing_again_section():
    a, ev = _second()
    assert ev.moves                                            # it did fire again
    data = gjallarhorn.payload(a, ev, "trigger", 9, NOW)
    assert all(d["kind"] != "again" for d in data["details"])
    assert not any("again" in line.lower() for line in data["lines"])
