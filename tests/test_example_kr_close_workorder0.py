"""examples/alerts/kr-close-workorder0.json: leave_close for the quantity, workorder0 / qatt for the price."""
import json
from pathlib import Path

import pandas as pd
import pytest

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

DIR = Path(__file__).parents[1] / "examples" / "alerts"
NEW = json.loads((DIR / "kr-close-workorder0.json").read_text(encoding="utf-8"))
LIVE = {a["name"]: a for a in json.loads((DIR / "kr-close.json").read_text(encoding="utf-8"))["alerts"]}
CONNS = {n: Connection(name=n, kind="kdb", host="h", port=1) for n in ("OMS RT", "QATT RT")}
SUFFIX = " (workorder0)"
REM, ORDER, BASKET, LCR = NEW["alerts"]


def flat(alert, step):
    (s,) = [s for s in alert["steps"] if s["name"] == step]
    return " ".join(s["raw_q"].split())


def test_same_rules_as_the_first_versions():
    assert [a["name"] for a in NEW["alerts"]] == [n + SUFFIX for n in LIVE]
    for a in NEW["alerts"]:
        assert validate(Alert.model_validate(a), CONNS, {}) == [] and not a["enabled"]
        old = LIVE[a["name"].removesuffix(SUFFIX)]
        for k in ("condition", "rearm", "severity", "channels"):
            assert a[k] == old[k]
        if a in (ORDER, BASKET):
            assert a["steps"][-1] == old["steps"][-1]
        for s in a["steps"]:
            q = s.get("raw_q", "")
            for x, y in ("()", "[]", "{}"):
                assert q.count(x) == q.count(y)
            assert all(line.startswith(" ") for line in q.split("\n")[1:]) and " /" not in q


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
        assert "from `firm`id_work xasc p" in q                               # the newest firm price wins
        assert "mkt_px:?[lcr>0;qatt_px*1+sidesign*lcr;0f]" in q               # market with an LCR; else 0 = at market
        assert "close_px:?[limit_price>0;limit_price^wo_px;mkt_px]" in q
        assert "imbp>0, (close_px=0)|0<=sidesign*close_px-imbp" in q
        # the value of LCR, not of SLCR or CLCR; "0.05,1" gives 0.05
        assert '(v like "LCR=*")|v like "1529=*"' in q and '"F"$first "," vs last "=" vs last v' in q


def test_qatt_is_asked_by_sym_without_a_date():
    q = flat(ORDER, "quotes")
    assert "from qatt where sym in syms, lastPrice>0" in q and "date" not in q


@pytest.mark.parametrize("quotes", [pd.DataFrame({"sym": ["A.KS"], "qatt_px": [100.0]}),
                                    pd.DataFrame({"sym": pd.Series([], dtype=object), "qatt_px": pd.Series([], dtype=float)})])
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
                                 "imbv": [100.0], "imbp": [100.0], "last_px": [100.0]})

    class Res:
        kdb = staticmethod(Conn)
    out = run_steps(Alert.model_validate(ORDER), Res(), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 4 and list(out[-1].df["pct_of_imbv"]) == [40.0]
    assert ("enlist `A.KS" if len(quotes) else "`$()") in asked["QATT RT"][0]
    assert "{{" not in asked["OMS RT"][1] and '(`$("sym";"qatt_px"))!' in asked["OMS RT"][1]


def test_it_imports_beside_the_first_versions(store, engine, huginn):
    huginn.post("/import", json.loads((DIR / "kr-close.json").read_text(encoding="utf-8")))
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
    start, end = "p:select date,id_target,id_work,price,pricefirm", "close_qty:0^leave_close from r;"
    assert q[q.index(start):q.index(end)] == price[price.index(start):price.index(end)]   # one way to price an order
    assert "t:select from t where not null lcr;" in q                                     # only orders with the tag
    assert "should_px:?[limit_price>0;limit_price;imbp]" in q
    assert "where close_qty>0, close_px>0, should_px>0, 0<sidesign*should_px-close_px" in q
    assert "ref_px" not in q and "from workorder " not in q                               # off-limit orders are kept
    assert LCR["steps"][:2] == ORDER["steps"][:2]
