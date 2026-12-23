"""The shipped alerts examples/alerts/kr-close.json (Korea close alerts), run against fakes."""
import json
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.conditions import measure, moves
from heimdall.core.models import Alert, Connection, Schedule

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "kr-close.json"
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1)}

# What the KR Rem Qty query returns: one row per activated close order.
REM = pd.DataFrame({"sym": ["005930.KS", "000660.KS", "035420.KS"], "side": ["buy", "sell", "buy"],
                    "basket": ["B1", "B1", "B2"], "trader": ["jdoe"] * 3, "id_target": [1, 2, 3],
                    "size": [10000, 5000, 2000], "make": [4000, 5000, 0], "remaining": [6000, 0, 2000],
                    "close_wo_count": [1, 0, 0], "close_wo_qty": [5000, 0, 0], "shortfall": [1000, 0, 2000]})

ORDER, BASKET, LCR = "KR Close Participation (by order)", "KR Close Participation (by basket)", "KR Close LCR"
NAN = float("nan")

# What the by-order query returns: (sym, side, sidesign, close_qty, imbv, imbp, last_px)
PART = [("A.KS", "buy", 1, 3000, 10000.0, 100.0, 100.0),       # exactly 30%
        ("B.KS", "buy", 1, 2999, 10000.0, 100.0, 100.0),       # 29.99%: quiet
        ("C.KS", "buy", 1, 200, 10000.0, 101.5, 100.0),        # 2%, but a buy into +1.5%
        ("D.KS", "buy", 1, 200, 10000.0, 98.0, 100.0),         # price going away from a buy: quiet
        ("E.KS", "sellshort", -1, 200, 10000.0, 98.0, 100.0),  # a sell into -2%
        ("F.KS", "sell", -1, 200, 10000.0, 101.5, 100.0),      # up, for a sell: quiet
        ("G.KS", "buy", 1, 200, 10000.0, 101.0, 100.0),        # exactly 1% is not more than 1%
        ("H.KS", "buy", 1, 9000, NAN, 100.0, 100.0)]           # no IMBV: ignored


def _part(**extra) -> pd.DataFrame:
    df = pd.DataFrame(PART, columns=["sym", "side", "sidesign", "close_qty", "imbv", "imbp", "last_px"])
    return df.assign(date="2026-12-22", basket="B1", size=10000, **extra)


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


def test_the_alerts_are_valid_and_run_only_from_their_schedule():
    names = ["KR Rem Qty", ORDER, BASKET, LCR]
    assert [a["name"] for a in _bundle()["alerts"]] == names
    for name in names:
        a = _alert(name)
        assert validate(a, CONNS, {}) == []
        assert a.interval_secs == 0
        assert a.rearm.mode == ("every_run" if name == "KR Rem Qty" else "delta")
        assert a.channels.gjallarhorn.enabled and a.channels.gjallarhorn.audience == []   # every trader
        q = _q(name)
        assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
        assert 'sym like "*.KS"' in q and ".KQ" not in q
        assert "state=`activated" in q and "id_server" not in q
        assert '"9012=*"' in q and 'like "15=1"' in q                       # the sub-tag of 9012, exactly
        # the closing auction's figures: linked by sym, never the opening's, 0 = nothing yet
        if name != "KR Rem Qty":
            assert "cname in `IMBP`IMBV, sym in r`sym, time>=14:20:00.000, dvalue>0" in q and "`time xasc c" in q
    sched = {s["alert"]: s for s in _bundle()["schedules"]}
    assert {n: s["cron"] for n, s in sched.items()} == {
        "KR Rem Qty": "20 14 * * 1-5", ORDER: "21-29 14 * * 1-5", BASKET: "21-29 14 * * 1-5", LCR: "21-29 14 * * 1-5"}
    for s in sched.values():
        assert s["action"] == "run" and s["tz"] == "Asia/Hong_Kong"
        Schedule.model_validate({k: v for k, v in s.items() if k != "alert"} | {"alert_id": 1})


def test_off_limit_orders_are_left_out():
    # buy: ref above the limit; sell: ref below it; no limit (0) = market; no price at all = kept
    for name, ref in (("KR Rem Qty", "last_px"), (ORDER, "ref_px"), (BASKET, "ref_px")):
        q = _q(name)
        off = f"where not (limit_price>0)&0<sidesign*{ref}-limit_price"
        assert off in q and q.index(off) < q.index("from workorder")
        assert ("ref_px:last_px^imbp" in q) == (ref == "ref_px")            # IMBP, else the last price
    # what is left for the close is about our own orders: no auction figures
    assert "IMB" not in _q("KR Rem Qty") and "target_column" not in _q("KR Rem Qty")


def test_rem_qty_counts_close_work_orders_open_at_the_exchange_or_filled():
    # A work order's state (ai3 OrderStateType, lower case, ":<kill reason>" sometimes appended):
    # activated = built, not sent yet; transmitted = sent, waiting for its ack; acked / leave = open
    # at the exchange; filled = done. The check: was all the remaining sent to the close?
    q = _q("KR Rem Qty")
    wo = q[q.index("from workorder"):]
    assert '(upper string venue) like "*CLOSE*"' in wo
    assert "by date,id_target,id_work from workorder" in q        # last row per child, not every row
    assert 'st:`$first each ":" vs/: string state' in wo                    # the kill reason does not hide the state
    assert "where st in `transmitted`acked`leave`filled" in wo and "activated" not in wo
    assert "close_wo_qty:sum 0|size-0^make" in wo                          # what is left on them: fills are in make already
    assert "make,leave,remaining" in q and "last open" not in q            # target_state.open repeats remaining
    assert q.count("side,otype,algo,") == 2                                 # read from target, and shown


def test_rem_qty_flags_what_the_close_work_orders_do_not_cover():
    out = run_steps(_alert("KR Rem Qty"), Res(REM), cache=StepCache(), day="2026-12-11")
    assert [o.error for o in out] == [None, None]
    assert sorted(out[-1].df["sym"]) == ["005930.KS", "035420.KS"]         # 1000 short, and no close order at all


def test_rem_qty_is_quiet_when_every_order_is_covered():
    out = run_steps(_alert("KR Rem Qty"), Res(REM.assign(shortfall=[0, 0, -5])), cache=StepCache(), day="d")
    assert out[-1].error is None and out[-1].df.empty


def test_participation_counts_close_work_orders_at_imbp_or_better():
    for name in (ORDER, BASKET):
        q = _q(name)
        assert "where imbp>0, (price<=0)|0<=sidesign*price-imbp" in q       # price 0 = market
        assert "close_qty:sum size" in q and "AVGMOC" not in q
        assert "last_px:last lastprice by sym from target_oms" in q
    assert "by date,basket,sym,side,sidesign from r" in _q(BASKET)
    assert " by date,basket" not in _q(ORDER)


def test_lcr_compares_the_close_price_with_the_limit_or_imbp():
    q = _q(LCR)
    assert "should_px:?[limit_price>0;limit_price;imbp]" in q
    # only orders with an LCR sub-tag of 9012, by name or number; not SLCR= or CLCR=
    assert 'any (v like "LCR=*")|v like "1529=*"' in q and "where haslcr each string fixmsg" in q
    assert not any("haslcr" in _q(n) for n in ("KR Rem Qty", ORDER, BASKET))
    assert "where close_px>0, should_px>0, 0<sidesign*should_px-close_px" in q
    df = pd.DataFrame({"sym": ["A.KS"], "close_px": [106.0], "should_px": [110.0]})
    out = run_steps(_alert(LCR), Res(df), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None] and len(out[-1].df) == 1


def test_the_queries_are_laid_out_as_q_reads_them():
    # Sent as typed: q reads a line break inside the lambda as a space only when the next line
    # is indented, so the lambda opens at column 0 and every other line starts with a space.
    # No q comment either: a " /" would end the line's code.
    for name in ("KR Rem Qty", ORDER, BASKET, LCR):
        lines = _alert(name).steps[0].raw_q.split("\n")
        assert len(lines) > 10 and lines[0] == "{[d]" and lines[-1] == " }[.z.D]"
        assert all(line.startswith(" ") for line in lines[1:]) and "\t" not in "".join(lines)
        assert not any(" /" in line for line in lines)


def test_participation_flags_30_pct_of_imbv_or_a_1_pct_push():
    frames = {ORDER: _part(id_target=1, trader="jdoe", limit_price=0.0, close_px=0.0), BASKET: _part(n_orders=2)}
    for name, df in frames.items():
        out = run_steps(_alert(name), Res(df), cache=StepCache(), day="2026-12-22")
        assert [o.error for o in out] == [None, None]
        hit = out[-1].df
        assert list(hit["sym"]) == ["A.KS", "C.KS", "E.KS"]
        assert list(hit["pct_of_imbv"]) == [30.0, 2.0, 2.0] and list(hit["shift_pct"]) == [0.0, 1.5, -2.0]


def test_only_new_lines_notify_and_each_day_starts_fresh():
    for name in (ORDER, BASKET, LCR):
        rearm = _alert(name).rearm
        def seen(*rows):
            return measure(rearm, pd.DataFrame(rows, columns=["date", "id_target", "basket", "sym", "side"]))
        a, b = ("2026-12-22", 1, "B1", "A.KS", "buy"), ("2026-12-22", 2, "B1", "B.KS", "buy")
        assert moves(rearm, seen(a), seen(a)) == []                         # the same line, a minute later
        assert moves(rearm, seen(a, b), seen(a)) == []                      # one went away
        assert len(moves(rearm, seen(a), seen(a, b))) == 1                  # a new one
        assert len(moves(rearm, seen(a), seen(("2026-12-23",) + a[1:]))) == 1   # the same one, the next day


def test_import_brings_the_alerts_and_their_schedules(store, engine, huginn):
    report = huginn.post("/import", _bundle())
    assert sorted(report["alerts"]) == sorted(["KR Rem Qty", ORDER, BASKET, LCR]) and report["schedules"] == 4
    a = store.alert_by_name("KR Rem Qty")
    (s,) = store.schedules(a.id)
    assert s.action == "run" and s.cron == "20 14 * * 1-5" and s.tz == "Asia/Hong_Kong"
