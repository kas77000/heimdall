"""examples/alerts/kr-close-workorder0.json: the Korea close alerts with open work orders from workorder0."""
import json
from pathlib import Path

from heimdall.core.chain import validate
from heimdall.core.models import Alert, Connection

DIR = Path(__file__).parents[1] / "examples" / "alerts"
NEW = json.loads((DIR / "kr-close-workorder0.json").read_text(encoding="utf-8"))
LIVE = json.loads((DIR / "kr-close.json").read_text(encoding="utf-8"))
CONNS = {"OMS RT": Connection(name="OMS RT", kind="kdb", host="h", port=1)}
SUFFIX = " (workorder0)"


def test_same_alerts_but_for_the_work_orders():
    live = {a["name"]: a for a in LIVE["alerts"]}
    # no LCR version: workorder0 has the price from before LCR is applied
    assert [a["name"] for a in NEW["alerts"]] == [n + SUFFIX for n in live if n != "KR Close LCR"]
    for a in NEW["alerts"]:
        assert validate(Alert.model_validate(a), CONNS, {}) == [] and not a["enabled"]
        old = live[a["name"].removesuffix(SUFFIX)]
        for k in ("condition", "rearm", "severity", "channels"):
            assert a[k] == old[k]
        assert a["steps"][1:] == old["steps"][1:]
        q, was = a["steps"][0]["raw_q"], old["steps"][0]["raw_q"]
        assert q.split("  w:select size")[0] == was.split("  w:select size")[0]
        assert q.split("`leave`filled;")[1] == was.split("`leave`filled;")[1]


def test_open_is_created_and_not_finished():
    for a in NEW["alerts"]:
        q = a["steps"][0]["raw_q"]
        flat = " ".join(q.split())
        assert 'from workorder0 where date=d, id_target in r`id_target, (upper string venue) like "*CLOSE*"' in flat
        assert "from workorder where date=d, id_target in r`id_target;" in flat and "w:(0!w) lj f;" in flat
        assert "where (null state)|st in `transmitted`acked`leave`filled" in flat      # no row in workorder = still open
        for x, y in ("()", "[]", "{}"):
            assert q.count(x) == q.count(y)
        assert all(line.startswith(" ") for line in q.split("\n")[1:])


def test_it_imports_beside_the_first_versions(store, engine, huginn):
    huginn.post("/import", LIVE)
    report = huginn.post("/import", NEW)
    assert len(report["alerts"]) == 3 and report["schedules"] == 3 and report["skipped"] == []
    (s,) = store.schedules(store.alert_by_name("KR Rem Qty" + SUFFIX).id)
    assert s.cron == "20 14 * * 1-5"
