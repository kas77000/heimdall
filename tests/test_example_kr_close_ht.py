"""examples/alerts/kr-close-ht-test.json: the Korea close alerts replayed on OMS HT, against fakes."""
import json
from pathlib import Path

import pandas as pd
import pytest

from heimdall.core.chain import StepCache, run_steps, validate
from heimdall.core.models import Alert, Connection

DIR = Path(__file__).parents[1] / "examples" / "alerts"
TESTS = json.loads((DIR / "kr-close-ht-test.json").read_text(encoding="utf-8"))
LIVE = {a["name"]: a for a in json.loads((DIR / "kr-close.json").read_text(encoding="utf-8"))["alerts"]}
CONNS = {"OMS HT": Connection(name="OMS HT", kind="kdb", host="h", port=1)}


class Res:
    def __init__(self, df):
        self.df = df

    def kdb(self, name):
        assert name == "OMS HT"
        return self

    def query(self, q):
        return self.df.copy()


def test_there_is_one_replay_per_live_alert_and_nothing_leaves_heimdall():
    assert [a["name"] for a in TESTS["alerts"]] == ["TEST HT - " + n for n in LIVE]
    assert TESTS["schedules"] == []
    for raw in TESTS["alerts"]:
        a = Alert.model_validate(raw)
        assert validate(a, CONNS, {}) == []
        assert not a.enabled and a.interval_secs == 0 and not a.channels.gjallarhorn.enabled


@pytest.mark.parametrize("raw", TESTS["alerts"], ids=lambda a: a["name"])
def test_the_rules_and_columns_are_the_live_alerts(raw):
    live = LIVE[raw["name"].removeprefix("TEST HT - ")]
    assert raw["steps"][1:] == live["steps"][1:] and raw["condition"] == live["condition"]
    last = lambda a: a["steps"][0]["raw_q"].rpartition("\n }[")[0].split("\n")[-3:]  # noqa: E731
    assert last(raw) == last(live)


@pytest.mark.parametrize("raw", TESTS["alerts"], ids=lambda a: a["name"])
def test_every_table_is_read_for_one_day_and_nothing_after_the_chosen_time(raw):
    q = raw["steps"][0]["raw_q"]
    lines = q.split("\n")
    assert lines[0] == "{[d;tm]" and lines[-1].startswith(" }[2026.12.28;14:2")
    assert all(line.startswith(" ") for line in lines[1:]) and not any(" /" in line for line in lines)
    for a, b in ("()", "[]", "{}"):
        assert q.count(a) == q.count(b)
    flat = " ".join(q.split())
    assert ".z.D" not in q and "id_server" not in q
    for table in ("target", "target_state", "target_oms", "target_column", "workorder"):
        for part in flat.split(f"from {table} where ")[1:]:
            where = part.split(";")[0]
            assert where.startswith("date=d, ")                      # else history is read whole
            assert table == "workorder" or "time<=tm" in where
    assert "live:(not null t_transmit)&(t_transmit<=tm)&t_close>tm" in flat
    assert "string fixmsg" not in flat                               # already text in history


def test_a_replay_runs_end_to_end():
    df = pd.DataFrame({"sym": ["A.KS", "B.KS"], "shortfall": [1000, 0]})
    out = run_steps(Alert.model_validate(TESTS["alerts"][0]), Res(df), cache=StepCache(), day="d")
    assert [o.error for o in out] == [None, None] and list(out[-1].df["sym"]) == ["A.KS"]


def test_it_imports_beside_the_live_alerts(store, engine, huginn):
    report = huginn.post("/import", TESTS)
    assert len(report["alerts"]) == 4 and report["schedules"] == 0
