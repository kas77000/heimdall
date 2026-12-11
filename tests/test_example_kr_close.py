"""The shipped alerts examples/alerts/kr-close.json (KR Rem Qty, KR Close Participation), run against fakes."""
import json
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection, Schedule

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "kr-close.json"
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1)}

# What the KR Rem Qty query returns: one row per activated close order.
REM = pd.DataFrame({"sym": ["005930.KS", "000660.KS", "035420.KS"], "side": ["buy", "sell", "buy"],
                    "basket": ["B1", "B1", "B2"], "trader": ["jdoe"] * 3, "id_target": [1, 2, 3],
                    "size": [10000, 5000, 2000], "make": [4000, 5000, 0], "remaining": [6000, 0, 2000],
                    "close_wo_count": [1, 0, 0], "close_wo_qty": [5000, 0, 0], "shortfall": [1000, 0, 2000]})

# What the KR Close Participation query returns: by basket, sym, side, with the sym's AVGMOC.
PART = pd.DataFrame({"basket": ["B1", "B1", "B2", "B3"], "sym": ["005930.KS", "000660.KS", "005930.KS", "035420.KS"],
                     "side": ["buy", "sell", "buy", "buy"], "n_orders": [2, 1, 1, 1],
                     "size": [10000, 5000, 2000, 800], "make": [4000, 4000, 0, 0],
                     "remaining": [6000, 1000, 2000, 800],
                     "AVGMOC": [20000.0, 10000.0, 20000.0, float("nan")]})


class Res:
    def __init__(self, df):
        self.df, self.queries = df, []

    def kdb(self, name):
        assert name == "OMS RT"
        return self

    def query(self, q):
        self.queries.append(q)
        return self.df.copy()


def _bundle() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def _q(name) -> str:
    """The alert's q with its layout folded: one space wherever the file breaks a line."""
    return " ".join(_alert(name).steps[0].raw_q.split())


def _alert(name) -> Alert:
    (a,) = [a for a in _bundle()["alerts"] if a["name"] == name]
    return Alert.model_validate(a)


def test_both_alerts_are_valid_and_run_only_from_their_schedule():
    for name in ("KR Rem Qty", "KR Close Participation"):
        a = _alert(name)
        assert validate(a, CONNS, {}) == []
        assert a.interval_secs == 0 and a.rearm.mode == "every_run"          # once a day, every breach notifies
        assert a.channels.gjallarhorn.enabled and a.channels.gjallarhorn.audience == []   # every trader
        q = _q(name)
        assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
        assert 'sym like "*.KS"' in q and ".KQ" not in q
        assert "state=`activated" in q and "remaining:size-0^make" in q
        assert '"9012=*"' in q and 'like "15=1"' in q                       # the sub-tag of 9012, exactly
    sched = {s["alert"]: s for s in _bundle()["schedules"]}
    assert (sched["KR Rem Qty"]["cron"], sched["KR Close Participation"]["cron"]) == ("20 14 * * 1-5", "21 14 * * 1-5")
    for s in sched.values():
        assert s["action"] == "run" and s["tz"] == "Asia/Hong_Kong"
        Schedule.model_validate({k: v for k, v in s.items() if k != "alert"} | {"alert_id": 1})


def test_rem_qty_counts_close_work_orders_open_at_the_exchange_or_filled():
    # A work order's state (ai3 OrderStateType, lower case, ":<kill reason>" sometimes appended):
    # activated = built, not sent yet; transmitted = sent, waiting for its ack; acked / leave = open
    # at the exchange; filled = done. The check: was all the remaining sent to the close?
    q = _q("KR Rem Qty")
    wo = q[q.index("from workorder"):]
    assert '(upper string venue) like "*CLOSE*"' in wo
    assert "by date,id_server,id_target,id_work from workorder" in q        # last row per child, not every row
    assert 'st:`$first each ":" vs/: string state' in wo                    # the kill reason does not hide the state
    assert "where st in `transmitted`acked`leave`filled" in wo and "activated" not in wo
    assert "close_wo_qty:sum 0|size-0^make" in wo                          # what is left on them: fills are in make already
    assert "open:last open, leave:last leave" in q and "make,open,leave,remaining" in q


def test_rem_qty_flags_what_the_close_work_orders_do_not_cover():
    out = run_steps(_alert("KR Rem Qty"), Res(REM), cache=StepCache(), day="2026-12-11")
    assert [o.error for o in out] == [None, None]
    assert sorted(out[-1].df["sym"]) == ["005930.KS", "035420.KS"]         # 1000 short, and no close order at all


def test_rem_qty_is_quiet_when_every_order_is_covered():
    out = run_steps(_alert("KR Rem Qty"), Res(REM.assign(shortfall=[0, 0, -5])), cache=StepCache(), day="d")
    assert out[-1].error is None and out[-1].df.empty


def test_participation_groups_like_the_desk_and_links_avgmoc_by_sym():
    q = _q("KR Close Participation")
    assert "by basket,sym,side from r" in q
    assert "from target_column where id_target in r`id_target, cname=`AVGMOC" in q
    assert "by sym from `time xasc c" in q and "g lj a" in q


def test_the_queries_are_laid_out_as_q_reads_them():
    # Sent as typed: q reads a line break inside the lambda as a space only when the next line
    # is indented, so the lambda opens at column 0 and every other line starts with a space.
    # No q comment either: a " /" would end the line's code.
    for name in ("KR Rem Qty", "KR Close Participation"):
        lines = _alert(name).steps[0].raw_q.split("\n")
        assert len(lines) > 10 and lines[0] == "{[d]" and lines[-1] == " }[.z.D]"
        assert all(line.startswith(" ") for line in lines[1:]) and "\t" not in "".join(lines)
        assert not any(" /" in line for line in lines)


def test_participation_flags_25_pct_of_avgmoc_or_no_avgmoc():
    out = run_steps(_alert("KR Close Participation"), Res(PART), cache=StepCache(), day="2026-12-11")
    assert [o.error for o in out] == [None, None]
    hit = out[-1].df.sort_values(["basket", "sym"])
    # B1 005930 6000/20000 = 30%; B2 005930 2000/20000 = 10% (quiet); B1 000660 10% (quiet); B3 no AVGMOC
    assert list(zip(hit["basket"], hit["sym"])) == [("B1", "005930.KS"), ("B3", "035420.KS")]
    assert hit["pct_of_avgmoc"].iloc[0] == 30.0


def test_exactly_25_pct_is_a_breach():
    df = PART.iloc[[0]].assign(remaining=[5000])
    out = run_steps(_alert("KR Close Participation"), Res(df), cache=StepCache(), day="d")
    assert len(out[-1].df) == 1 and out[-1].df["pct_of_avgmoc"].iloc[0] == 25.0


def test_import_brings_both_alerts_and_their_schedules(store, engine, huginn):
    report = huginn.post("/import", _bundle())
    assert sorted(report["alerts"]) == ["KR Close Participation", "KR Rem Qty"] and report["schedules"] == 2
    a = store.alert_by_name("KR Rem Qty")
    (s,) = store.schedules(a.id)
    assert s.action == "run" and s.cron == "20 14 * * 1-5" and s.tz == "Asia/Hong_Kong"
