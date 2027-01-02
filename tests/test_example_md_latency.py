"""The shipped alerts in examples/alerts/md-latency.json, run against fakes.

q itself cannot run here (no kdb), so the fakes answer each query with the
table the real server would, and the tests check what is sent and what the
compute steps make of the answers.
"""
import json
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "md-latency.json"
BEHIND, STALE = "MD latency: ai3 behind qatt", "MD latency: ai3 quote vs Bloomberg"
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1),
         "QATT RT": Connection(name="QATT RT", kind="kdb", host="h", port=2),
         "bpipe": Connection(name="bpipe", kind="bloomberg", host="h", port=8194)}

# Three live orders, each with a target_oms row written at 09:00:30.000 (32,430,000 ms).
LIVE = pd.DataFrame({
    "date": ["2027-01-04"] * 3, "id_server": [1, 1, 2], "id_target": [11, 12, 11],
    "basket": ["B1", "B1", "B2"], "trader": ["jdoe"] * 3,
    "sym": ["005930.KS", "7203.JP", "0700.HK"], "side": ["buy", "sell", "buy"],
    "algo": ["VWAP"] * 3, "size": [1000, 500, 300], "state": ["activated"] * 3,
    "oms_time": ["09:00:30.000"] * 3, "oms_ms": [32_430_000] * 3,
    "lastv": [1_000_000.0, 50_000.0, 200_000.0], "lastprice": [70000.0, 2500.0, 400.0],
    "qbid": [70000.0, 2499.0, 399.8], "qask": [70100.0, 2500.0, 400.0], "age_secs": [2.0, 3.0, 1.0],
    "bbg": ["005930 KS Equity", "7203 JT Equity", "0700 HK Equity"]})

# qatt: the Korean order is 8 s behind with 5 trades missed; the Japanese one has a single
# trade beyond its volume (the opening print); the Hong Kong one is up to date.
SEEN = pd.DataFrame({"id_server": [1, 1, 2], "id_target": [11, 12, 11],
                     "qatt_vol": [1_020_000.0, 51_000.0, 200_000.0], "missed": [5, 1, 0],
                     "next_ms": [32_422_000, 32_410_000, None]})


class Kdb:
    def __init__(self, answer):
        self.answer, self.queries = answer, []

    def query(self, q):
        self.queries.append(q)
        return self.answer.copy()


class Bpipe:
    def __init__(self, quotes):
        self.quotes, self.asked = quotes, []

    def fetch(self, operation, securities, fields, overrides=None):
        self.asked.append((operation, list(securities), list(fields)))
        return pd.DataFrame([{"security": s, "BID": self.quotes[s][0], "ASK": self.quotes[s][1]}
                             for s in securities], columns=["security", *fields])


class Res:
    def __init__(self, live=LIVE, seen=SEEN, quotes=None):
        self.oms, self.qatt, self.bbg = Kdb(live), Kdb(seen), Bpipe(quotes or {})

    def kdb(self, name):
        return {"OMS RT": self.oms, "QATT RT": self.qatt}[name]

    def bloomberg(self, name):
        assert name == "bpipe"
        return self.bbg


def _alert(name: str) -> Alert:
    (a,) = [a for a in json.loads(FILE.read_text(encoding="utf-8"))["alerts"] if a["name"] == name]
    return Alert.model_validate(a)


def _balanced(q: str) -> bool:
    return q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")


def test_both_alerts_are_valid_for_the_work_connections_and_ship_switched_off():
    for name in (BEHIND, STALE):
        a = _alert(name)
        assert validate(a, CONNS, {}) == []
        assert not a.enabled and a.group == "Market data"
        assert a.active_hours.enabled and a.active_hours.tz == "Asia/Hong_Kong"
        assert a.rearm.mode == "delta" and a.rearm.delta_key == "id_server,id_target"   # a new order notifies
        for s in a.steps:
            if s.kind == "kdb":
                assert _balanced(s.raw_q)


def test_only_live_orders_with_a_fresh_target_oms_row_are_looked_at():
    for name in (BEHIND, STALE):
        q = _alert(name).steps[0].raw_q
        assert "state=`activated" in q and "from target_oms" in q
        assert "age_secs within 0 15" in q
        assert "last qbid" in q and "last qask" in q          # the quote, not the VWAP values in bid and ask
        assert "last bid" not in q and "last ask" not in q


def test_behind_lists_the_order_ai3_wrote_late_and_not_the_others():
    res = Res()
    out = run_steps(_alert(BEHIND), res, cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 4
    hit = out[-1].df
    assert list(hit["sym"]) == ["005930.KS"]                  # one trade beyond (an opening print) is not enough
    assert list(hit["lag_secs"]) == [8.0] and list(hit["missed"]) == [5] and list(hit["vol_gap"]) == [20_000.0]
    assert list(hit["id_server"]) == [1] and list(hit["trader"]) == ["jdoe"]
    sent = res.qatt.queries[0]                                # qatt is asked about these stocks and volumes only
    assert '`$"005930.KS"' in sent and '`$"7203.JP"' in sent and "32430000" in sent and "{{" not in sent


def test_behind_needs_five_seconds():
    seen = SEEN.assign(next_ms=[32_425_001, 32_410_000, None], missed=[5, 5, 0])
    hit = run_steps(_alert(BEHIND), Res(seen=seen), cache=StepCache(), day="d")[-1].df
    assert list(hit["sym"]) == ["7203.JP"]                    # 4.999 s is not listed, 20 s is


def test_behind_with_no_live_order_is_a_quiet_check():
    res = Res(live=LIVE.iloc[0:0], seen=SEEN.iloc[0:0])
    out = run_steps(_alert(BEHIND), res, cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 4 and out[-1].df.empty
    assert "if[0=count k;" in _alert(BEHIND).steps[2].raw_q   # the qatt query answers an empty table itself


def test_stale_lists_orders_whose_quote_cannot_be_true_against_bloomberg():
    quotes = {"005930 KS Equity": (70900.0, 71000.0),         # market moved up 1%: ai3's ask is below the bid
              "7203 JT Equity": (2499.0, 2500.0),             # the same quote
              "0700 HK Equity": (399.0, 399.6)}               # ai3's bid 399.8 is above the ask, by 5 bps only
    res = Res(quotes=quotes)
    out = run_steps(_alert(STALE), res, cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 3
    hit = out[-1].df
    assert list(hit["sym"]) == ["005930.KS"] and list(hit["ai3_is"]) == ["BELOW"]
    assert list(hit["off_bps"]) == [112.8] and list(hit["BID"]) == [70900.0]
    assert res.bbg.asked == [("snap", ["005930 KS Equity", "7203 JT Equity", "0700 HK Equity"], ["BID", "ASK"])]


def test_stale_flags_a_quote_above_the_market_and_skips_auction_quotes():
    quotes = {"005930 KS Equity": (69000.0, 69100.0),         # market fell: ai3's bid is above the ask
              "7203 JT Equity": (2600.0, 2550.0),             # crossed: an auction, not judged
              "0700 HK Equity": (None, 400.2)}                # one side missing: not judged
    hit = run_steps(_alert(STALE), Res(quotes=quotes), cache=StepCache(), day="d")[-1].df
    assert list(hit["sym"]) == ["005930.KS"] and list(hit["ai3_is"]) == ["ABOVE"]


def test_the_bloomberg_ticker_is_built_from_the_ai3_suffix_with_tokyo_as_jt():
    q = _alert(STALE).steps[0].raw_q
    assert "(enlist `JP)!enlist `JT" in q and '" Equity"' in q


def test_they_import_switched_off(store, engine, huginn):
    report = huginn.post("/import", json.loads(FILE.read_text(encoding="utf-8")))
    assert report["alerts"] == [BEHIND, STALE]
    a, b = store.alert_by_name(BEHIND), store.alert_by_name(STALE)
    assert not a.enabled and not b.enabled
    assert a.interval_secs == 15 and b.interval_secs == 30
    assert [r.severity for r in a.severity_rules] == ["critical"] and a.severity_else == "warning"
