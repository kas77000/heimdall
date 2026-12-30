"""examples/alerts/kr-close-ht.json: the KR Close alerts replayed on history."""
import json
from pathlib import Path

import pandas as pd
import pytest

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

DIR = Path(__file__).parents[1] / "examples"
ALL = json.loads((DIR / "alerts" / "kr-close-ht.json").read_text(encoding="utf-8"))["alerts"]
REM, TESTS = ALL[0], ALL[1:]
LIVE = {a["name"]: a for a in json.loads((DIR / "alerts" / "kr-close.json").read_text(encoding="utf-8"))["alerts"]}
CONNS = {n: Connection(name=n, kind="kdb", host="h", port=1) for n in ("OMS HT", "QATT HT")}


@pytest.mark.parametrize("raw", TESTS, ids=lambda a: a["name"])
def test_same_rule_on_history_and_nothing_is_sent(raw):
    live = LIVE[raw["name"].removeprefix("TEST HT - ")]
    a = Alert.model_validate(raw)
    assert validate(a, CONNS, {}) == [] and not a.enabled and not a.channels.gjallarhorn.enabled
    if raw["condition"]["step"] == "breach":
        assert raw["steps"][-1] == live["steps"][-1]
    q, was = raw["steps"][3]["raw_q"], live["steps"][2]["raw_q"]
    assert "firm" not in q                                          # the latest workorder0 price, firm or not
    start = "  p:select wo_px:"                                     # from the price on, word for word the live query
    assert q[q.index(start):q.rindex("}[")] == was[was.index(start):was.rindex("}[")]
    for s in raw["steps"][:4]:
        q = s["raw_q"]
        assert ".z.D" not in q and "string fixmsg" not in q
        for x, y in ("()", "[]", "{}"):
            assert q.count(x) == q.count(y)
        assert all(line.startswith(" ") for line in q.split("\n")[1:])
        for part in " ".join(q.split()).split(" from ")[1:]:
            if part.split()[0] in ("target", "target_state", "target_oms", "target_column", "workorder0", "qatt"):
                where = part.split(" where ")[1].split(";")[0]
                assert where.startswith("date=d, ") and "<=tm" in where


def test_the_day_and_time_are_set_once_and_reach_every_step():
    asked = []

    class Conn:
        def __init__(self, name):
            self.name = name

        def query(self, q):
            asked.append((self.name, q))
            if "enlist `int$d" in q:
                return pd.DataFrame({"d": pd.Series([9858], dtype="int32"), "tm": pd.Series([52140000], dtype="int32")})
            if "select distinct sym" in q:
                return pd.DataFrame({"sym": ["A.KS"]})
            if self.name == "QATT HT":
                return pd.DataFrame({"sym": ["A.KS"], "lastPrice": [100.0]})
            return pd.DataFrame({"date": ["d"], "basket": ["B"], "sym": ["A.KS"], "side": ["buy"], "sidesign": [1], "n_orders": [2],
                                 "size": [100], "close_qty": [40], "imbv": [100.0], "imbp": [100.0], "lastPrice": [100.0]})

    class Res:
        kdb = staticmethod(Conn)
    out = run_steps(Alert.model_validate(TESTS[1]), Res(), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5 and len(out[-1].df) == 1
    assert [n for n, _ in asked] == ["OMS HT", "OMS HT", "QATT HT", "OMS HT"]
    assert all('}["d"$9858;"t"$52140000' in q for _, q in asked[1:])


def test_they_import_with_their_connection(store, engine, huginn):
    assert huginn.post("/import", json.loads((DIR / "connections" / "qatt-ht.json").read_text(encoding="utf-8")))["connections"] == ["QATT HT"]
    assert len(huginn.post("/import", {"alerts": ALL})["alerts"]) == 4


def test_rem_qty_is_replayed_from_leave_close():
    a = Alert.model_validate(REM)
    assert validate(a, CONNS, {}) == [] and not a.enabled and not a.channels.gjallarhorn.enabled
    assert "14:20:00.000" in REM["steps"][0]["raw_q"] and REM["steps"][1:3] == TESTS[0]["steps"][1:3]
    raw = REM["steps"][3]["raw_q"]
    q = " ".join(raw.split())
    assert "workorder" not in q and "lastprice" not in q and "shortfall:remaining-leave_close" in q and ".z.D" not in q
    assert all(q.count(x) == q.count(y) for x, y in ("()", "[]", "{}"))
    assert all(line.startswith(" ") for line in raw.split("\n")[1:])
    for part in q.split(" from ")[1:]:
        if part.split()[0] in ("target", "target_state"):
            where = part.split(" where ")[1].split(";")[0]
            assert where.startswith("date=d, ") and "time<=tm" in where

    class Conn:
        def query(self, q):
            if "enlist `int$d" in q:
                return pd.DataFrame({"d": pd.Series([9858], dtype="int32"), "tm": pd.Series([51600000], dtype="int32")})
            if "from qatt" in q:
                return pd.DataFrame({"sym": ["A.KS"], "lastPrice": [100.0]})
            return pd.DataFrame({"sym": ["A.KS", "B.KS"], "shortfall": [500, 0]})

    class Res:
        kdb = staticmethod(lambda name: Conn())
    out = run_steps(a, Res(), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] * 5 and list(out[-1].df["sym"]) == ["A.KS"]


def test_each_live_alert_has_its_replay_in_its_own_group():
    assert [a["name"] for a in ALL] == ["TEST HT - " + n for n in LIVE]
    assert {a["group"] for a in ALL} == {"KR Close HT"}


def test_the_replayed_last_price_leaves_out_the_same_condition_codes():
    for a in ALL:
        assert "time<=tm, price>0, size>0, not cond in `GC`IA`AC`AF\n }[" in a["steps"][2]["raw_q"]
