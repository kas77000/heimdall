"""examples/alerts/kr-close-ht-test-v2.json: Rem Qty from leave_close, LCR from the firm price, on OMS HT."""
import json
from pathlib import Path

import pandas as pd

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

FILE = Path(__file__).parents[1] / "examples" / "alerts" / "kr-close-ht-test-v2.json"
REM, LCR = [Alert.model_validate(a) for a in json.loads(FILE.read_text(encoding="utf-8"))["alerts"]]
CONNS = {"OMS HT": Connection(name="OMS HT", kind="kdb", host="h", port=1)}


def flat(a):
    return " ".join(a.steps[0].raw_q.split())


def test_they_are_valid_tests_that_send_nothing():
    assert json.loads(FILE.read_text(encoding="utf-8"))["schedules"] == []
    for a in (REM, LCR):
        assert validate(a, CONNS, {}) == [] and a.name.startswith("TEST HT - ")
        assert not a.enabled and not a.channels.gjallarhorn.enabled
        q = a.steps[0].raw_q
        for x, y in ("()", "[]", "{}"):
            assert q.count(x) == q.count(y)
        assert all(line.startswith(" ") for line in q.split("\n")[1:]) and ".z.D" not in q
        for part in flat(a).split(" from ")[1:]:                        # history is always read for one day
            if part.split()[0] in ("target", "target_state", "target_oms", "workorder", "workorder0"):
                assert part.split(" where ")[1].startswith("date=d, ")


def test_rem_qty_reads_no_work_order():
    assert "workorder" not in flat(REM) and "shortfall:remaining-leave_close" in flat(REM)

    class Res:
        def kdb(self, name):
            assert name == "OMS HT"
            return self

        def query(self, q):
            return pd.DataFrame({"sym": ["A.KS", "B.KS"], "shortfall": [500, 0]})
    out = run_steps(REM, Res(), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None, None] and list(out[-1].df["sym"]) == ["A.KS"]


def test_lcr_uses_only_firm_prices_of_limit_orders():
    q = flat(LCR)
    assert "r:select from r where limit_price>0;" in q and "haslcr each fixmsg" in q
    assert 'close_px>0, ((string pricefirm) like "1*")|(string pricefirm) like "t*"' in q
    assert "where 0<sidesign*limit_price-close_px" in q
