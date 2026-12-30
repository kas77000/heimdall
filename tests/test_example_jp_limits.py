"""The shipped alert examples/alerts/jp-lcr-limit-up-down.json, run against fakes."""
import json
from pathlib import Path

import pandas as pd
import pytest

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "jp-lcr-limit-up-down.json"
ORDERS = pd.DataFrame({"sym": ["7203.JP", "9984.JP", "6758.JP"], "bbg": ["7203 JT Equity", "9984 JT Equity", "6758 JT Equity"],
                       "side": ["buy", "sell", "buy"], "size": [1000, 500, 300], "trader": ["jdoe"] * 3,
                       "algo": ["VWAP"] * 3, "lcr": ["LCR=0.05"] * 3, "leave": [800.0, 500.0, 300.0],
                       "id_target": [1, 2, 3]})
LIMITS = {"7203": (2500.0, 3500.0), "9984": (8000.0, 10000.0), "6758": (3000.0, 4000.0)}


class Bpipe:
    """7203 bid pinned at its limit up, 9984 offered at its limit down, 6758 trading normally."""

    def __init__(self):
        self.asked, self.tick = [], 0.0

    def fetch(self, operation, securities, fields, overrides=None):
        self.asked.append((operation, list(securities)))
        rows = []
        for sec in securities:
            lo, hi = LIMITS[sec.split()[0]]
            quote = {"7203": (hi, None, hi), "9984": (None, lo, lo + self.tick),
                     "6758": (3500.0, 3510.0, 3505.0 + self.tick)}.get(sec.split()[0], (lo + 10, lo + 20, lo + 15))
            data = {"MIN_LIMIT": lo, "MAX_LIMIT": hi, "BID": quote[0], "ASK": quote[1], "LAST_PRICE": quote[2]}
            rows.append({"security": sec, **{f: data[f] for f in fields}})
        return pd.DataFrame(rows, columns=["security", *fields])


class Res:
    def __init__(self, orders):
        self.orders, self.bbg, self.queries = orders, Bpipe(), []

    def kdb(self, name):
        assert name == "OMS RT"
        return self

    def query(self, q):
        self.queries.append(q)
        return self.orders.copy()

    def bloomberg(self, name):
        assert name == "bpipe"
        return self.bbg


def _alert() -> Alert:
    (a,) = json.loads(FILE.read_text(encoding="utf-8"))["alerts"]
    return Alert.model_validate(a)


def test_the_file_is_a_valid_alert_for_the_work_connections():
    conns = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1),
             "bpipe": Connection(name="bpipe", kind="bloomberg", host="h", port=8194)}
    assert validate(_alert(), conns, {}) == []
    q = _alert().steps[0].raw_q
    assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
    assert 'fixmsg like "*LCR=0.*"' in q and "state=`activated" in q
    assert '" JT Equity"' in q and "JP Equity" not in q               # Bloomberg's code for Tokyo is JT


def test_it_finds_the_stocks_at_their_limits_and_asks_limits_once():
    res, cache = Res(ORDERS), StepCache()
    out = run_steps(_alert(), res, cache=cache, day="2026-11-17")
    assert [o.error for o in out] == [None] * 5
    hit = out[-1].df.sort_values("sym")
    assert list(hit["sym"]) == ["7203.JP", "9984.JP"] and list(hit["limit"]) == ["UP", "DOWN"]
    assert "BID" not in hit.columns and "leave" not in hit.columns     # nothing that moves every tick
    run_steps(_alert(), res, cache=cache, day="2026-11-17")
    assert [op for op, _ in res.bbg.asked] == ["bdp", "snap", "snap"]  # limits once, prices each time
    res.orders = pd.concat([ORDERS, ORDERS.iloc[[2]].assign(sym="6501.JP", bbg="6501 JT Equity", id_target=4)])
    LIMITS["6501"] = (1000.0, 2000.0)
    run_steps(_alert(), res, cache=cache, day="2026-11-17")
    assert res.bbg.asked[3] == ("bdp", ["6501 JT Equity"])              # a new stock: only its limits


def test_it_imports_switched_off_with_its_cache_setting(store, engine, huginn):
    report = huginn.post("/import", json.loads(FILE.read_text(encoding="utf-8")))
    assert report["alerts"] == ["JP LCR orders at limit up/down"]
    a = store.alert_by_name("JP LCR orders at limit up/down")
    assert not a.enabled and a.steps[1].keep_for == "day" and a.steps[2].keep_for == ""
    assert a.once_a_day and a.interval_secs == 3600


def test_only_symbols_new_since_the_last_check_are_asked_for_their_limits():
    # 7203.JP on the first check; 7203.JP and 6970.JP on the second: only 6970 is asked,
    # and its limits are kept beside 7203's.
    LIMITS["6970"] = (1500.0, 2500.0)
    one = ORDERS.iloc[[0]]
    two = pd.concat([one, one.assign(sym="6970.JP", bbg="6970 JT Equity", id_target=9)])
    res, cache = Res(one), StepCache()
    run_steps(_alert(), res, cache=cache, day="d")
    res.orders = two
    out = run_steps(_alert(), res, cache=cache, day="d")
    limits_asked = [secs for op, secs in res.bbg.asked if op == "bdp"]
    assert limits_asked == [["7203 JT Equity"], ["6970 JT Equity"]]
    assert sorted(out[1].df["security"]) == ["6970 JT Equity", "7203 JT Equity"]
    run_steps(_alert(), res, cache=cache, day="d")                     # nothing new: nothing asked
    assert len([1 for op, _ in res.bbg.asked if op == "bdp"]) == 2


def test_no_orders_is_a_quiet_check_not_an_error():
    out = run_steps(_alert(), Res(ORDERS.iloc[0:0]), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5 and out[-1].df.empty


# -- the same alert, for orders of any state --------------------------------------------

ALL = FILE.with_name("jp-lcr-limit-up-down-all-orders.json")


def _all() -> Alert:
    (a,) = json.loads(ALL.read_text(encoding="utf-8"))["alerts"]
    return Alert.model_validate(a)


def test_the_all_orders_alert_is_the_same_but_for_the_state_filter():
    one, every = _alert(), _all()
    assert "state=`activated" not in every.steps[0].raw_q and "r:t lj s;" in every.steps[0].raw_q
    assert every.steps[0].raw_q.replace("r:t lj s;", "r:select from (t lj s) where state=`activated;") \
        == one.steps[0].raw_q
    assert "state" in every.steps[-1].keep
    same = lambda a: a.model_dump(exclude={"name", "description"}, mode="json")  # noqa: E731
    x, y = same(one), same(every)
    for d in (x, y):
        d["steps"][0].pop("raw_q"), d["steps"][0].pop("note"), d["steps"][-1].pop("keep")
    assert x == y
    conns = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1),
             "bpipe": Connection(name="bpipe", kind="bloomberg", host="h", port=8194)}
    assert validate(every, conns, {}) == []


def test_the_all_orders_alert_runs_and_shows_each_orders_state():
    orders = ORDERS.assign(state=["activated", "done", "cancelled"])
    out = run_steps(_all(), Res(orders), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5
    hit = out[-1].df.sort_values("sym")
    assert list(hit["sym"]) == ["7203.JP", "9984.JP"] and list(hit["state"]) == ["activated", "done"]


def test_both_alerts_import_side_by_side(store, engine, huginn):
    for f in (FILE, ALL):
        huginn.post("/import", json.loads(f.read_text(encoding="utf-8")))
    names = {a.name for a in store.alerts()}
    assert {"JP LCR orders at limit up/down", "JP LCR orders at limit up/down (all orders)"} <= names



# -- every active order, every market, as information ------------------------------------

INFO = FILE.with_name("active-orders-limit-up-down-info.json")


def _info() -> Alert:
    (a,) = json.loads(INFO.read_text(encoding="utf-8"))["alerts"]
    return Alert.model_validate(a)


def test_the_info_alert_covers_every_market_and_every_activated_order():
    info = _info()
    assert info.severity == "info" and not info.once_a_day and info.rearm.mode == "rows_change"
    q = info.steps[0].raw_q
    assert "*.JP" not in q and "LCR=0." not in q and "state=`activated" in q
    assert "m:`TW`JP!`TT`JT;" in q and "JT Equity" not in q        # the suffix becomes the market code: JP -> JT, TW -> TT
    assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
    assert info.active_hours.tz == "Asia/Hong_Kong"
    conns = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1),
             "bpipe": Connection(name="bpipe", kind="bloomberg", host="h", port=8194)}
    assert validate(info, conns, {}) == []
    assert "sidesign,otype,limit_price" in q                          # what the marketable test needs
    assert info.steps[2].fields == ["BID", "ASK"] and "LAST_PRICE" not in INFO.read_text(encoding="utf-8")
    assert info.steps[1].fields == ["MIN_LIMIT", "MAX_LIMIT"] and info.steps[1].keep_for == ""
    # the join is the JP alert's, reading from "orders"
    one = _alert().model_dump(mode="json")["steps"][3]
    two = info.model_dump(mode="json")["steps"][3]
    assert json.dumps(two).replace("orders.", "jp_orders.").replace('"orders"', '"jp_orders"') == json.dumps(one)


def test_the_info_alert_finds_limits_in_several_markets():
    LIMITS.update({"0700": (300.0, 400.0), "2330": (500.0, 600.0), "BHP": (40.0, 50.0)})
    orders = pd.concat([ORDERS.assign(lcr=[None, "LCR=0.05", None], sidesign=[1, -1, 1], otype="market", limit_price=0.0),
                        ORDERS.iloc[[2]].assign(sym="0700.HK", bbg="0700 HK Equity", id_target=7),
                        ORDERS.iloc[[2]].assign(sym="2330.TW", bbg="2330 TT Equity", id_target=8)])
    out = run_steps(_info(), Res(orders), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5
    assert sorted(out[-1].df["sym"]) == ["7203.JP", "9984.JP"]         # the others trade inside their band
    assert "2330 TT Equity" in out[1].df["security"].tolist()


def test_all_the_limit_alerts_import_side_by_side(store, engine, huginn):
    for f in (FILE, ALL, INFO):
        huginn.post("/import", json.loads(f.read_text(encoding="utf-8")))
    a = store.alert_by_name("Active orders at limit up/down (all markets)")
    assert a and a.severity == "info" and not a.enabled
    assert {"JP LCR orders at limit up/down", "JP LCR orders at limit up/down (all orders)"} <= {x.name for x in store.alerts()}


def test_the_info_alert_keeps_only_orders_marketable_at_the_limit():
    """7203 is stuck at its limit up (3500), 9984 at its limit down (8000)."""
    def o(i, sym, sidesign, otype, px):
        code = sym.split(".")[0]
        return {"sym": sym, "bbg": f"{code} JT Equity", "side": "buy" if sidesign > 0 else "sell",
                "sidesign": sidesign, "otype": otype, "limit_price": px, "size": 100, "trader": "jdoe",
                "algo": "VWAP", "lcr": None, "id_target": i}
    orders = pd.DataFrame([
        o(1, "7203.JP", 1, "limit", 3500.0),     # buy at the limit up: marketable
        o(2, "7203.JP", 1, "limit", 3400.0),     # buy below it: not
        o(3, "7203.JP", -1, "limit", 4000.0),    # sell above the ceiling: not
        o(4, "7203.JP", -1, "limit", 3200.0),    # sell below it: marketable (unfavourable side still counts)
        o(5, "9984.JP", -1, "limit", 8000.0),    # sell at the limit down: marketable
        o(6, "9984.JP", -1, "limit", 8100.0),    # sell above it: not
        o(7, "9984.JP", 1, "limit", 8500.0),     # buy above it: marketable
        o(8, "9984.JP", 1, "market", 0.0),       # market order: marketable
        o(9, "9984.JP", 1, "limit", None),       # no price on it: treated as market
        o(10, "6758.JP", 1, "market", 0.0),      # marketable but the stock is not at a limit
    ])
    out = run_steps(_info(), Res(orders), cache=StepCache(), day="d")
    assert [x.error for x in out] == [None] * 5
    df = out[-1].df.sort_values("id_target")
    assert list(df["id_target"]) == [1, 4, 5, 7, 8, 9]
    assert list(df["limit_px"]) == [3500.0, 3500.0, 8000.0, 8000.0, 8000.0, 8000.0]
    assert {"otype", "limit_price", "limit_px"} <= set(df.columns)


def test_stocks_without_both_limits_are_dropped_before_the_prices_are_judged(monkeypatch):
    nan = float("nan")
    monkeypatch.setitem(LIMITS, "0005", (nan, nan))         # no daily limits, e.g. Hong Kong
    monkeypatch.setitem(LIMITS, "0006", (nan, 600.0))       # only one of the two
    monkeypatch.setitem(LIMITS, "0007", (0.0, 0.0))         # zeros are no limits either
    extra = [ORDERS.iloc[[0]].assign(sym=f"000{i}.HK", bbg=f"000{i} HK Equity", id_target=10 + i,
                                     sidesign=1, otype="market", limit_price=0.0) for i in (5, 6, 7)]
    orders = pd.concat([ORDERS.assign(sidesign=[1, -1, 1], otype="market", limit_price=0.0), *extra])
    for alert in (_alert(), _info()):
        out = run_steps(alert, Res(orders), cache=StepCache(), day="d")
        assert [o.error for o in out] == [None] * 5
        with_limits = out[3].df
        assert not with_limits["sym"].str.endswith(".HK").any()
        assert with_limits["MIN_LIMIT"].notna().all() and with_limits["MAX_LIMIT"].notna().all()


@pytest.mark.parametrize("name", ["_alert", "_all", "_info"])
def test_a_last_trade_at_the_limit_is_ignored(name):
    """Traded at the limit, but the bid and ask have moved away: not limit up or down any more."""
    class Quotes(Bpipe):
        def fetch(self, operation, securities, fields, overrides=None):
            quote = {"7203": (3480.0, 3490.0, 3500.0),       # last at the limit up, bid below it
                     "9984": (8010.0, 8020.0, 8000.0),       # last at the limit down, ask above it
                     "6758": (4000.0, None, 3990.0)}         # bid at the limit up, last below it
            out = super().fetch(operation, securities, fields, overrides)
            for i, f in enumerate(("BID", "ASK", "LAST_PRICE")):
                if f in out:
                    out[f] = [quote[s.split()[0]][i] for s in out["security"]]
            return out
    res = Res(ORDERS.assign(sidesign=[1, -1, 1], otype="market", limit_price=0.0, state="activated"))
    res.bbg = Quotes()
    out = run_steps(globals()[name](), res, cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5
    assert list(out[-1].df["sym"]) == ["6758.JP"] and list(out[-1].df["limit"]) == ["UP"]


def test_the_info_alert_asks_the_limits_again_at_every_check(monkeypatch):
    """Yesterday's limits at the first check must not last the day."""
    res, cache = Res(ORDERS.assign(sidesign=[1, -1, 1], otype="market", limit_price=0.0)), StepCache()
    first = run_steps(_info(), res, cache=cache, day="d")
    monkeypatch.setitem(LIMITS, "6758", (3000.0, 3500.0))    # its bid is 3500
    second = run_steps(_info(), res, cache=cache, day="d")
    assert [op for op, _ in res.bbg.asked] == ["bdp", "snap", "bdp", "snap"]
    assert "6758.JP" not in set(first[-1].df["sym"]) and "6758.JP" in set(second[-1].df["sym"])
