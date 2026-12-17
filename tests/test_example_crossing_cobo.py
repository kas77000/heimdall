"""The shipped alerts examples/alerts/crossing-cobo.json (Crossing Opportunities, COBO), run against fakes."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.evaluate import AlertState, evaluate_alert
from heimdall.core.models import Alert, Connection

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "crossing-cobo.json"
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1)}
NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)          # 11:00 in Hong Kong, a Thursday


def _pairs(**cols) -> pd.DataFrame:
    """What the Crossing query returns: one row per stock, buying client and selling client."""
    base = {"sym": ["005930.KS", "7203.T", "0700.HK", "2330.TW"],
            "buy_client": ["CLIENT_A", "CLIENT_C", "CLIENT_E", "CLIENT_G"],
            "sell_client": ["CLIENT_B", "CLIENT_D", "CLIENT_F", "CLIENT_H"],
            "buy_orders": [1, 2, 1, 1], "sell_orders": [1, 1, 1, 1],
            "buy_qty": [5000, 20000, 100, 3000], "sell_qty": [8000, 10000, 100, 3000],
            "buy_traders": ["jdoe"] * 4, "sell_traders": ["asmith"] * 4,
            "adv": [1_000_000.0, 500_000.0, 10_000_000.0, 0.0],
            "px": [70000.0, 2500.0, 400.0, 1000.0], "fx": [0.00075, 0.0067, 0.128, 0.031],
            "currency": ["KRW", "JPY", "HKD", "TWD"]}
    base.update(cols)
    df = pd.DataFrame(base)
    df["cross_qty"] = df[["buy_qty", "sell_qty"]].min(axis=1)
    df["pair"] = df["sym"] + "|" + df["buy_client"] + "|" + df["sell_client"]
    return df


COBO = pd.DataFrame({"pair": ["CLIENT_A|005930.KS"], "basket": ["CLIENT_A"], "sym": ["005930.KS"],
                     "buy_orders": [1], "buy_qty": [5000], "buy_traders": ["jdoe"],
                     "sell_orders": [2], "sell_qty": [3000], "sell_traders": ["jdoe, asmith"]})


class Res:
    def __init__(self, df):
        self.df = df

    def kdb(self, name):
        assert name == "OMS RT"
        return self

    def bloomberg(self, name):  # pragma: no cover - neither alert asks Bloomberg
        raise AssertionError("no Bloomberg step")

    def query(self, q):
        return self.df.copy()


def _bundle() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def _alert(name) -> Alert:
    (a,) = [a for a in _bundle()["alerts"] if a["name"] == name]
    return Alert.model_validate(a)


def _q(name) -> str:
    return " ".join(_alert(name).steps[0].raw_q.split())


def test_both_alerts_are_valid_check_every_minute_and_notify_only_new_pairs():
    for name, sev in (("Crossing Opportunities", "info"), ("COBO", "warning")):
        a = _alert(name)
        assert validate(a, CONNS, {}) == []
        assert a.severity == sev and a.interval_secs == 60 and a.active_hours.enabled
        assert a.rearm.mode == "delta" and a.rearm.delta_key == "pair" and a.rearm.delta_measure == "rows"
        assert a.channels.gjallarhorn.enabled and a.channels.gjallarhorn.audience == []
        q = _q(name)
        assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
        assert "state=`activated" in q and "remaining:size-0^make" in q and "where remaining>0" in q
        assert "by sym,basket,buy:sidesign>0" in q                          # short sells are sells
        assert "not null basket" in q


def test_the_queries_are_laid_out_as_q_reads_them():
    for name in ("Crossing Opportunities", "COBO"):
        lines = _alert(name).steps[0].raw_q.split("\n")
        assert len(lines) > 10 and lines[0] == "{[d]" and lines[-1] == " }[.z.D]"
        assert all(line.startswith(" ") for line in lines[1:]) and "\t" not in "".join(lines)
        assert not any(" /" in line for line in lines)


def test_crossing_pairs_different_clients_on_the_same_stock():
    q = _q("Crossing Opportunities")
    assert "ej[`sym;b;v] where buy_client<>sell_client" in q
    assert "cross_qty:buy_qty&sell_qty" in q
    assert "adv,adjclose,fxlast,currency from target_stock" in q


def test_crossing_keeps_more_than_1_pct_adv_or_300k_usd():
    out = run_steps(_alert("Crossing Opportunities"), Res(_pairs()), cache=StepCache(), day="2026-12-17")
    assert [o.error for o in out] == [None, None]
    got = out[-1].df.set_index("sym")
    # 005930: 5000 of 1M ADV = 0.5%, 5000 x 70000 x 0.00075 = 262,500 USD: neither, out.
    # 7203: 10000 of 500K = 2%: in. 0700: 100 x 400 x 0.128 = 5,120 USD, 0.001%: out.
    # 2330: no ADV (0), 3000 x 1000 x 0.031 = 93,000 USD: out, and no division by zero.
    assert list(got.index) == ["7203.T"]
    assert got.loc["7203.T", "pct_adv"] == 2.0 and got.loc["7203.T", "cross_usd"] == 167500.0
    assert list(out[-1].df.columns)[:6] == ["sym", "buy_client", "sell_client", "cross_qty", "cross_usd", "pct_adv"]


def test_300k_usd_alone_is_enough():
    df = _pairs(buy_qty=[6000, 0, 0, 0], sell_qty=[6000, 0, 0, 0])      # 6000 x 70000 x 0.00075 = 315,000
    out = run_steps(_alert("Crossing Opportunities"), Res(df), cache=StepCache(), day="d")
    assert list(out[-1].df["sym"]) == ["005930.KS"] and out[-1].df["cross_usd"].iloc[0] == 315000.0


def test_1_pct_adv_is_compared_before_rounding():
    # 005930: exactly 1% of ADV, not more: out. 7203: 5001 of 500K = 1.0002%, shown as 1.0: in.
    df = _pairs(buy_qty=[10000, 5001, 0, 0], sell_qty=[10000, 5001, 0, 0], px=[1.0, 1.0, 400.0, 1000.0])
    out = run_steps(_alert("Crossing Opportunities"), Res(df), cache=StepCache(), day="d")
    assert list(out[-1].df["sym"]) == ["7203.T"] and out[-1].df["pct_adv"].iloc[0] == 1.0


def test_a_stock_without_adv_or_fx_is_judged_on_what_is_known():
    # No ADV anywhere: only the USD test can keep a line. 005930 has no fx either: out, however big.
    # 7203: 20000 x 2500 x 0.0067 = 335,000 USD: in, with no % ADV.
    df = _pairs(adv=[float("nan")] * 4, fx=[float("nan"), 0.0067, 0.128, 0.031],
                buy_qty=[90000, 20000, 100, 3000], sell_qty=[90000, 20000, 100, 3000])
    out = run_steps(_alert("Crossing Opportunities"), Res(df), cache=StepCache(), day="d")
    assert out[-1].error is None
    assert list(out[-1].df["sym"]) == ["7203.T"] and out[-1].df["cross_usd"].iloc[0] == 335000.0
    assert pd.isna(out[-1].df["pct_adv"].iloc[0])


def _run(name, df, state):
    a = _alert(name)
    ev = evaluate_alert(a, Res(df), state, NOW, cache=StepCache())
    if ev.notify == "trigger":
        state.delta_ref = ev.delta_value
        state.last_notified_at = NOW
    state.last_triggered, state.last_status = ev.condition_met, ev.status
    return ev


def test_crossing_notifies_only_when_a_new_pair_appears():
    state = AlertState()
    one = _pairs().iloc[[1]]                                    # 7203: C buys, D sells, 2% ADV
    assert _run("Crossing Opportunities", one, state).notify == "trigger"
    assert _run("Crossing Opportunities", one, state).notify is None            # same pair: quiet
    bigger = one.assign(buy_qty=[40000], sell_qty=[30000], cross_qty=[30000])
    assert _run("Crossing Opportunities", bigger, state).notify is None         # same pair, more size: quiet
    two = pd.concat([one, one.assign(sell_client=["CLIENT_X"], pair=["7203.T|CLIENT_C|CLIENT_X"])])
    ev = _run("Crossing Opportunities", two, state)
    assert ev.notify == "trigger" and len(ev.judged) == 2                     # a new pair: both lines shown
    assert _run("Crossing Opportunities", one, state).notify is None            # one went away: quiet


def test_cobo_flags_a_client_on_both_sides_and_notifies_new_ones_only():
    q = _q("COBO")
    assert "ej[`sym`basket;b;v]" in q                           # same client, same stock, buy and sell
    state = AlertState()
    assert _run("COBO", COBO, state).notify == "trigger"
    assert _run("COBO", COBO, state).notify is None
    more = pd.concat([COBO, COBO.assign(pair=["CLIENT_B|7203.T"], basket=["CLIENT_B"], sym=["7203.T"])])
    assert _run("COBO", more, state).notify == "trigger"
    assert _run("COBO", COBO.iloc[0:0], state).notify is None and not state.last_triggered   # cleared
    assert _run("COBO", COBO, state).notify == "trigger"        # back after clearing: new again


def test_import_brings_both_alerts(store, engine, huginn):
    report = huginn.post("/import", _bundle())
    assert sorted(report["alerts"]) == ["COBO", "Crossing Opportunities"]
    assert store.alert_by_name("COBO").rearm.delta_key == "pair"
