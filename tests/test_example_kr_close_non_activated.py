"""examples/alerts/kr-close-non-activated.json: the KR Close alerts on orders in any state."""
import json
from pathlib import Path

from heimdall.core.chain import validate
from heimdall.core.models import Alert, Connection

DIR = Path(__file__).parents[1] / "examples" / "alerts"
LIVE, NEW = (json.loads((DIR / f).read_text(encoding="utf-8")) for f in ("kr-close.json", "kr-close-non-activated.json"))
CONNS = {n: Connection(name=n, kind="kdb", host="h", port=1) for n in ("OMS RT", "QATT RT")}
SUFFIX = " (non activated)"


def test_only_the_activated_filter_differs_from_the_live_alerts():
    assert [a["name"] for a in NEW["alerts"]] == [a["name"] + SUFFIX for a in LIVE["alerts"]]
    for a, live in zip(NEW["alerts"], LIVE["alerts"]):
        assert validate(Alert.model_validate(a), CONNS, {}) == [] and not a["enabled"]
        assert a["group"] == "KR Close non activated"
        for k in live:
            if k not in ("name", "group", "description", "steps"):
                assert a[k] == live[k]
        for s, was in zip(a["steps"], live["steps"], strict=True):
            q = was.get("raw_q", "").replace("r:select from (t lj s) where state=`activated;", "r:t lj s;")
            assert s.get("raw_q", "") == q and "activated" not in q
            assert {k: v for k, v in s.items() if k not in ("raw_q", "note")} == {k: v for k, v in was.items() if k not in ("raw_q", "note")}
    assert [dict(s, alert=s["alert"].removesuffix(SUFFIX)) for s in NEW["schedules"]] == LIVE["schedules"]


def test_it_imports_beside_the_live_alerts(store, engine, huginn):
    huginn.post("/import", LIVE)
    report = huginn.post("/import", NEW)
    assert len(report["alerts"]) == 4 and report["schedules"] == 4 and report["skipped"] == []
