"""examples/alerts/kr-close.json: leave_close for the quantity, workorder0 / qatt for the price."""
import json
from pathlib import Path

import pandas as pd
import pytest

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.conditions import measure, moves
from heimdall.core.models import Alert, Connection, Schedule

DIR = Path(__file__).parents[1] / "examples" / "alerts"
NEW = json.loads((DIR / "kr-close.json").read_text(encoding="utf-8"))
CONNS = {n: Connection(name=n, kind="kdb", host="h", port=1) for n in ("OMS RT", "QATT RT")}
REM, ORDER, BASKET, LCR = NEW["alerts"]


def flat(alert, step):
    (s,) = [s for s in alert["steps"] if s["name"] == step]
    return " ".join(s["raw_q"].split())


def test_the_alerts_are_valid_and_run_only_from_their_schedule():
    names = ["KR Rem Qty", "KR Close Participation (by order)", "KR Close Participation (by basket)", "KR Close LCR"]
    assert [a["name"] for a in NEW["alerts"]] == names
    assert {a["group"] for a in NEW["alerts"]} == {"KR Close"}
    for raw in NEW["alerts"]:
        a = Alert.model_validate(raw)
        assert validate(a, CONNS, {}) == [] and not raw["enabled"] and a.interval_secs == 0 and a.severity == "critical"
        assert a.rearm.mode == ("every_run" if raw is REM else "delta")
        assert a.channels.gjallarhorn.enabled and a.channels.gjallarhorn.audience == []   # every trader
        for s in raw["steps"]:
            q = s.get("raw_q", "")
            for x, y in ("()", "[]", "{}"):
                assert q.count(x) == q.count(y)
            # sent as typed: every line after the first is indented, and no q comment
            assert all(line.startswith(" ") for line in q.split("\n")[1:]) and " /" not in q
        (q,) = [" ".join(s["raw_q"].split()) for s in raw["steps"] if "target_state" in s.get("raw_q", "")]
        assert 'sym like "*.KS"' in q and ".KQ" not in q and "state=`activated" in q and "id_server" not in q
        assert '"9012=*"' in q and 'like "15=1"' in q                       # the sub-tag of 9012, exactly
        if raw is REM:
            assert "IMBP" not in q and "IMBV" not in q
        else:                                                               # the closing auction's, never the opening's
            assert "cname in `IMBP`IMBV, sym in r`sym, time>=14:20:00.000, dvalue>0" in q and "`time xasc c" in q
    sched = {s["alert"]: s for s in NEW["schedules"]}
    assert {n: s["cron"] for n, s in sched.items()} == dict(zip(names, ["20 14 * * 1-5"] + ["21-29 14 * * 1-5"] * 3))
    for s in sched.values():
        assert s["action"] == "run" and s["tz"] == "Asia/Hong_Kong"
        Schedule.model_validate({k: v for k, v in s.items() if k != "alert"} | {"alert_id": 1})


def test_off_limit_orders_are_left_out_except_by_lcr():
    line = "where not (limit_price>0)&0<sidesign*"
    assert line in flat(REM, "orders") and line in flat(ORDER, "orders") and line in flat(BASKET, BASKET["steps"][2]["name"])
    assert line not in flat(LCR, "passive")


def _judge(raw, df):
    """The alert's last step on what its main query would have returned."""
    a = Alert.model_validate(raw)

    class Conn:
        def query(self, q):
            if "from qatt" in q:
                return pd.DataFrame({"sym": ["A.KS"], "lastPrice": [100.0]})
            return pd.DataFrame({"sym": ["A.KS"]}) if "select distinct sym" in q else df.copy()

    class Res:
        kdb = staticmethod(lambda name: Conn())
    out = run_steps(a, Res(), cache=StepCache(), day="d")
    assert not any(o.error for o in out)
    return out[-1].df


def test_rem_qty_flags_only_what_the_close_does_not_cover():
    df = pd.DataFrame({"sym": ["A.KS", "B.KS", "C.KS"], "shortfall": [1000, 0, -5]})
    assert list(_judge(REM, df)["sym"]) == ["A.KS"]
    assert _judge(REM, df.assign(shortfall=0)).empty


def test_participation_flags_30_pct_of_imbv_or_a_1_pct_push():
    nan = float("nan")
    df = pd.DataFrame([("A.KS", "buy", 1, 3000, 10000.0, 100.0, 100.0),        # exactly 30%
                       ("B.KS", "buy", 1, 2999, 10000.0, 100.0, 100.0),        # 29.99%: quiet
                       ("C.KS", "buy", 1, 200, 10000.0, 101.5, 100.0),         # 2%, but a buy into +1.5%
                       ("D.KS", "buy", 1, 200, 10000.0, 98.0, 100.0),          # going away from a buy: quiet
                       ("E.KS", "sellshort", -1, 200, 10000.0, 98.0, 100.0),   # a sell into -2%
                       ("F.KS", "sell", -1, 200, 10000.0, 101.5, 100.0),       # up, for a sell: quiet
                       ("G.KS", "buy", 1, 200, 10000.0, 101.0, 100.0),         # exactly 1% is not more than 1%
                       ("H.KS", "buy", 1, 9000, nan, 100.0, 100.0)],           # no IMBV: ignored
                      columns=["sym", "side", "sidesign", "close_qty", "imbv", "imbp", "lastPrice"])
    df = df.assign(date="2026-12-22", basket="B1", size=10000)
    for raw, extra in ((ORDER, dict(id_target=1, trader="jdoe", limit_price=0.0, close_px=0.0)), (BASKET, dict(n_orders=2))):
        hit = _judge(raw, df.assign(**extra))
        assert list(hit["sym"]) == ["A.KS", "C.KS", "E.KS"]
        assert list(hit["pct_of_imbv"]) == [30.0, 2.0, 2.0] and list(hit["shift_pct"]) == [0.0, 1.5, -2.0]


def test_only_new_lines_notify_and_each_day_starts_fresh():
    for raw in (ORDER, BASKET, LCR):
        rearm = Alert.model_validate(raw).rearm

        def seen(*rows):
            return measure(rearm, pd.DataFrame(rows, columns=["date", "id_target", "basket", "sym", "side"]))
        a, b = ("2026-12-22", 1, "B1", "A.KS", "buy"), ("2026-12-22", 2, "B1", "B.KS", "buy")
        assert moves(rearm, seen(a), seen(a)) == []                         # the same line, a minute later
        assert moves(rearm, seen(a, b), seen(a)) == []                      # one went away
        assert len(moves(rearm, seen(a), seen(a, b))) == 1                  # a new one
        assert len(moves(rearm, seen(a), seen(("2026-12-23",) + a[1:]))) == 1   # the same one, the next day


def test_quantities_come_from_leave_close():
    assert "workorder" not in flat(REM, "orders") and "shortfall:remaining-leave_close" in flat(REM, "orders")
    for a in (ORDER, BASKET):
        name = a["steps"][2]["name"]
        q = flat(a, name)
        assert "close_qty:0^leave_close" in q and "leave_close:last leave_close" in q
        assert "from workorder " not in q


def test_the_close_price_depends_on_the_kind_of_order():
    for a in (ORDER, BASKET):
        q = flat(a, a["steps"][2]["name"])
        assert "from `id_work xasc p" in q and "firm" not in q                # the latest price wins, firm or not
        assert "mkt_px:?[lcr>0;lastPrice*1+sidesign*lcr;0f]" in q               # market with an LCR; else 0 = at market
        assert "close_px:?[limit_price>0;limit_price^wo_px;mkt_px]" in q
        assert "imbp>0, (close_px=0)|0<=sidesign*close_px-imbp" in q
        # the value of LCR, not of SLCR or CLCR; "0.05,1" gives 0.05
        assert '(v like "LCR=*")|v like "1529=*"' in q and '"F"$first "," vs last "=" vs last v' in q


def test_qatt_is_asked_by_sym_without_a_date():
    q = flat(ORDER, "quotes")
    assert "select lastPrice:last price by sym from qatt" in q            # the trades' price, not qatt's lastPrice column
    assert "from qatt where sym in syms, price>0, size>0, not cond in `GC`IA`AC`AF }" in q and "date" not in q


@pytest.mark.parametrize("quotes", [pd.DataFrame({"sym": ["A.KS"], "lastPrice": [100.0]}),
                                    pd.DataFrame({"sym": pd.Series([], dtype=object), "lastPrice": pd.Series([], dtype=float)})])
def test_the_steps_feed_each_other(quotes):
    asked = {}

    class Conn:
        def __init__(self, name):
            self.name = name

        def query(self, q):
            asked.setdefault(self.name, []).append(q)
            if self.name == "QATT RT":
                return quotes.copy()
            if "select distinct sym" in q:
                return quotes[["sym"]].copy()
            return pd.DataFrame({"date": ["d"], "id_target": [1], "basket": ["B"], "trader": ["t"], "sym": ["A.KS"], "side": ["buy"],
                                 "sidesign": [1], "size": [100], "limit_price": [0.0], "close_qty": [40], "close_px": [105.0],
                                 "imbv": [100.0], "imbp": [100.0], "lastPrice": [100.0]})

    class Res:
        kdb = staticmethod(Conn)
    out = run_steps(Alert.model_validate(ORDER), Res(), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 4 and list(out[-1].df["pct_of_imbv"]) == [40.0]
    assert ("enlist `A.KS" if len(quotes) else "`$()") in asked["QATT RT"][0]
    assert "{{" not in asked["OMS RT"][1] and '(`$("sym";"lastPrice"))!' in asked["OMS RT"][1]


def test_import_brings_the_alerts_and_their_schedules(store, engine, huginn):
    report = huginn.post("/import", NEW)
    assert len(report["alerts"]) == 4 and report["schedules"] == 4 and report["skipped"] == []


def test_the_qatt_connection_imports_under_the_name_the_alerts_use(store, engine, huginn):
    bundle = json.loads((DIR.parent / "connections" / "qatt-rt.json").read_text(encoding="utf-8"))
    assert huginn.post("/import", bundle)["connections"] == ["QATT RT"]
    assert ORDER["steps"][1]["connection"] == BASKET["steps"][1]["connection"] == "QATT RT"
    assert store.connection("QATT RT").kind == "kdb"


def test_lcr_judges_the_same_close_price_against_the_limit_or_imbp():
    q = flat(LCR, "passive")
    price = flat(ORDER, "orders")
    for same in ("r:update mkt_px:?[lcr>0;lastPrice*1+sidesign*lcr;0f] from r;", "close_px:?[limit_price>0;limit_price^wo_px;mkt_px]"):
        assert same in q and same in price                                                # one way to price an order
    # the quantity: every CLOSE row of workorder0, those of market orders (price 0) too
    assert '(upper string venue) like "*CLOSE*"; r:r lj select close_qty:sum size by date,id_target from p;' in q
    assert "p:select wo_px:last price by date,id_target from `id_work xasc select from p where price>0;" in q
    assert "close_qty:0^close_qty from r;" in q and "leave_close" not in q
    assert "sym,side,lcr,qty_sent_close:close_qty, px_sent_close:close_px,versus,should_px,limit_price,imbp from r" in q
    assert "t:select from t where not null lcr;" in q                                     # only orders with the tag
    assert "should_px:?[limit_price>0;limit_price;imbp]" in q
    assert "where close_qty>0, close_px>0, should_px>0, 0<sidesign*should_px-close_px" in q
    assert "ref_px" not in q and "from workorder " not in q                               # off-limit orders are kept


def test_every_last_price_comes_from_qatt():
    for a in NEW["alerts"]:
        assert a["steps"][:2] == ORDER["steps"][:2]                         # the close's stocks, then their qatt price
        q = flat(a, a["steps"][2]["name"])
        assert "r:r lj `sym xkey quotes;" in q and "lastprice" not in q and "target_oms" not in q
        for use in ("sidesign*lastPrice-limit_price", "ref_px:lastPrice^imbp", "?[lcr>0;lastPrice*"):   # joined before it is used
            assert use not in q or q.index("xkey quotes") < q.index(use)
