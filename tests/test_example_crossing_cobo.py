"""The shipped alerts examples/alerts/crossing-cobo.json (Crossing Opportunities, COBO), run against fakes."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.evaluate import AlertState, evaluate_alert
from heimdall.core.models import Alert, Connection

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "crossing-cobo.json"
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1)}
NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)          # 11:00 in Hong Kong, a Thursday


# What the Crossing query returns: the order lines, each big enough, of a buy and a sell of one
# stock from different clients.
CROSS = pd.DataFrame({"date": ["2026-12-17"] * 2, "id_server": [1, 1], "id_target": [21, 22],
                      "basket": ["CLIENT_C", "CLIENT_D"], "trader": ["jdoe", "asmith"],
                      "sym": ["7203.T"] * 2, "side": ["buy", "sell"], "size": [20000, 10000],
                      "usd": [335000.0, 167500.0], "pct_adv": [4.0, 2.0], "order": ["1|21", "1|22"]})


# What the COBO query returns: the order lines of each client with a buy and a sell on one stock.
COBO = pd.DataFrame({"date": ["2026-12-17"] * 3, "id_server": [1] * 3, "id_target": [11, 12, 13],
                     "basket": ["CLIENT_A"] * 3, "trader": ["jdoe", "jdoe", "asmith"],
                     "sym": ["005930.KS"] * 3, "side": ["buy", "sell", "sell"], "sidesign": [1, -1, -1],
                     "size": [5000, 2000, 1000], "pair": ["CLIENT_A|005930.KS"] * 3})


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


def test_both_alerts_are_valid_check_every_minute_and_notify_only_what_is_new():
    for name, sev, key in (("Crossing Opportunities", "info", "order"), ("COBO", "warning", "pair")):
        a = _alert(name)
        assert validate(a, CONNS, {}) == []
        assert a.severity == sev and a.interval_secs == 60
        h = a.active_hours
        assert h.enabled and h.days == [0, 1, 2, 3, 4] and h.tz == "Asia/Hong_Kong"
        assert (h.windows[0].start, h.windows[0].end) == ("08:00", "18:00")
        assert a.rearm.mode == "delta" and a.rearm.delta_key == key and a.rearm.delta_direction == "up"
        assert a.channels.gjallarhorn.enabled and a.channels.gjallarhorn.audience == []
        q = _q(name)
        assert q.count("[") == q.count("]") and q.count("{") == q.count("}") and q.count("(") == q.count(")")
        # Live orders only: today's orders whose last state is activated, with quantity left.
        assert "from target where date=d, side<>`sellshort;" in q
        assert "t:select from (t lj s) where state=`activated, size>0^make;" in q
        assert "from target_state" in q and "null basket" not in q


def test_the_queries_name_nothing_after_a_q_builtin():
    # q rejects a built-in (ss, sv, in, like...) used as a column or variable name, e.g. 'ss.
    builtins = {"ss", "sv", "vs", "in", "like", "sum", "max", "min", "avg", "last", "first", "count",
                "type", "key", "value", "string", "where", "select", "from", "by", "and", "or", "not",
                "xasc", "xkey", "lj", "ej", "ij", "uj", "delete", "update", "exec", "til", "neg", "abs",
                "all", "any", "cols", "dev", "div", "each", "except", "fills", "flip", "inter", "mod",
                "next", "prev", "rank", "ratios", "reverse", "show", "signum", "sqrt", "ssr", "sublist",
                "union", "upper", "lower", "wavg", "within", "wsum", "xbar", "xcol", "xcols", "xdesc",
                "xexp", "xlog", "xprev", "xrank", "attr", "asc", "desc", "enlist", "null", "distinct",
                "group", "iasc", "idesc", "med", "var", "sdev", "scov", "svar", "cor", "cov", "differ",
                "do", "if", "while", "exit", "get", "set", "load", "save", "read0", "read1", "meta",
                "tables", "view", "views", "hcount", "hdel", "hopen", "hclose", "hsym", "parse", "eval",
                "raze", "ltrim", "rtrim", "trim", "lsq", "mmu", "inv", "prd", "sums", "prds", "maxs",
                "mins", "deltas", "mavg", "mcount", "mdev", "mmax", "mmin", "msum", "rotate", "sv",
                "wj", "wj1", "aj", "aj0", "asof", "pj", "fby", "getenv", "setenv", "gtime", "ltime",
                "insert", "upsert", "md5", "tan", "sin", "cos", "exp", "log", "floor", "ceiling", "string"}
    import re
    for name in ("Crossing Opportunities", "COBO"):
        q = _alert(name).steps[0].raw_q
        named = set(re.findall(r"([A-Za-z_][A-Za-z0-9_]*):(?!:)", q))
        assert not (named & builtins), (name, named & builtins)


def test_the_queries_are_laid_out_as_q_reads_them():
    for name in ("Crossing Opportunities", "COBO"):
        lines = _alert(name).steps[0].raw_q.split("\n")
        assert len(lines) > 5 and lines[0] == "{[d]" and lines[-1] == " }[.z.D]"
        assert all(line.startswith(" ") for line in lines[1:]) and "\t" not in "".join(lines)
        assert not any(" /" in line for line in lines)


def test_crossing_is_exactly_the_rule_asked_for():
    q = _q("Crossing Opportunities")
    # Each order's size in USD at the previous close, and as a share of ADV.
    assert "adv,adjclose,fxlast from target_stock" in q
    assert "usd:size*adjclose*fxlast" in q and "pct_adv:?[adv>0;100*size%adv;0n]" in q
    # Both orders must pass: the size test comes before pairing.
    assert q.index("where (pct_adv>1) or usd>=300000") < q.index("ej[`sym;bo;so]")
    assert "ej[`sym;bo;so] where buy_cli<>sell_cli" in q                               # same sym, different clients
    assert "where sidesign>0" in q and "where sidesign<0" in q
    assert "select from t where ([]id_server;id_target) in ids" in q        # the order lines themselves
    out = run_steps(_alert("Crossing Opportunities"), Res(CROSS), cache=StepCache(), day="d")
    assert out[-1].error is None and len(out[-1].df) == 2


def _run(name, df, state):
    a = _alert(name)
    ev = evaluate_alert(a, Res(df), state, NOW, cache=StepCache())
    if ev.notify == "trigger":
        state.delta_ref = ev.delta_value
        state.last_notified_at = NOW
    state.last_triggered, state.last_status = ev.condition_met, ev.status
    return ev


def test_crossing_notifies_only_when_a_new_order_line_appears():
    state = AlertState()
    assert _run("Crossing Opportunities", CROSS, state).notify == "trigger"
    assert _run("Crossing Opportunities", CROSS, state).notify is None         # same lines: quiet
    more = pd.concat([CROSS, CROSS.iloc[[1]].assign(id_target=[23], basket=["CLIENT_X"], order=["1|23"])])
    ev = _run("Crossing Opportunities", more, state)
    assert ev.notify == "trigger" and len(ev.judged) == 3                     # a new line: all shown
    assert _run("Crossing Opportunities", CROSS, state).notify is None         # one went away: quiet


def test_cobo_is_exactly_the_rule_asked_for():
    # Live orders: same client (basket), same stock, a buy and a sell.
    # The lines themselves are shown, not a summary.
    q = _q("COBO")
    assert "state=`activated, size>0^make" in q and "remaining" not in q
    assert "nb:sum sidesign>0, ns:sum sidesign<0 by basket,sym from t) where nb>0, ns>0" in q
    assert "select from t where ([]basket;sym) in key k" in q
    out = run_steps(_alert("COBO"), Res(COBO), cache=StepCache(), day="d")
    assert out[-1].error is None and len(out[-1].df) == 3


def test_cobo_notifies_new_client_and_stock_only():
    state = AlertState()
    assert _run("COBO", COBO, state).notify == "trigger"
    assert _run("COBO", COBO, state).notify is None                            # same situation: quiet
    one_more = pd.concat([COBO, COBO.iloc[[1]].assign(id_target=[14])])
    assert _run("COBO", one_more, state).notify is None                        # another order, same pair: quiet
    other = COBO.assign(basket=["CLIENT_B"] * 3, sym=["7203.T"] * 3, pair=["CLIENT_B|7203.T"] * 3)
    ev = _run("COBO", pd.concat([one_more, other]), state)
    assert ev.notify == "trigger" and len(ev.judged) == 7                      # a new pair: every line shown
    assert _run("COBO", COBO.iloc[0:0], state).notify is None and not state.last_triggered   # cleared
    assert _run("COBO", COBO, state).notify == "trigger"                       # back after clearing: new again


def test_import_brings_both_alerts(store, engine, huginn):
    report = huginn.post("/import", _bundle())
    assert sorted(report["alerts"]) == ["COBO", "Crossing Opportunities"]
    assert store.alert_by_name("COBO").rearm.delta_key == "pair"
