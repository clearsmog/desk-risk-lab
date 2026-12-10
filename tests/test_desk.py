import copy
import shutil

import pandas as pd
import pytest

from desklab import alerts, db, investigate, report


@pytest.fixture(scope="module")
def con(world):
    with db.connect(world["db"]) as c:
        yield c


@pytest.fixture(scope="module")
def day(world):
    start = pd.Timestamp(world["cfg"]["sim"]["start"])
    return start, start + pd.Timedelta(days=1)


def test_alerts_have_a_severity_that_matches_their_value(con, world, day):
    found = alerts.run(con, world["cfg"], *day)
    assert len(found) > 0 and list(found.columns) == alerts.COLUMNS
    assert set(found["severity"]) <= {"warning", "breach"}
    for name, rule in world["cfg"]["alerts"].items():
        rows = found[found["rule"] == name]
        if "breach" in rule:
            assert ((rows["value"] >= rule["breach"]) == (rows["severity"] == "breach")).all()
            assert (rows["value"] >= rule["warn"]).all()


def test_feed_alerts_fire_only_where_a_fault_was_planted(con, world, day):
    cfg = copy.deepcopy(world["cfg"])
    cfg["alerts"] = {"feed_fault": {"warn": 1, "breach": 10}}
    found = alerts.run(con, cfg, *day)
    truth = con.execute("SELECT lp, symbol, ts_from, ts_to FROM truth_feed").df()
    assert len(found) > 5
    for _, a in found.iterrows():
        lp, symbol = a["entity"].split()
        hit = truth[(truth["lp"] == lp) & (truth["symbol"] == symbol)
                    & (truth["ts_to"] > a["ts"] - pd.Timedelta(hours=1)) & (truth["ts_from"] < a["ts"])]
        assert len(hit) > 0, a["entity"]


def test_exposure_alert_fires_when_a_level_is_passed(con, world, day):
    history = db.run(con, "01c", from_ts=day[0], to_ts=day[1])
    level = history["signed_utilisation"].abs().max() * 0.9
    cfg = copy.deepcopy(world["cfg"])
    cfg["alerts"] = {"exposure": {"warn": level, "breach": 10}}
    found = alerts.run(con, cfg, *day)
    assert len(found) >= 1 and (found["value"] >= round(level, 3) - 0.001).all()
    cfg["alerts"]["exposure"]["warn"] = level * 2
    assert alerts.run(con, cfg, *day).empty


def test_reconciliation_finds_planted_breaks(world, day, tmp_path):
    with db.connect(world["db"]) as con:
        assert db.run(con, "12", from_ts=day[0], to_ts=day[1]).empty
    copy_path = tmp_path / "broken.duckdb"
    shutil.copy(world["db"], copy_path)
    with db.connect(copy_path, read_only=False) as con:
        a, b, c = [r[0] for r in con.execute(
            "SELECT order_id FROM lp_fills WHERE purpose = 'client' AND status = 'filled' ORDER BY order_id LIMIT 3"
        ).fetchall()]
        con.execute("DELETE FROM lp_fills WHERE order_id = ?", [a])
        con.execute("UPDATE lp_fills SET filled = filled + 0.5 WHERE order_id = ? AND status = 'filled'", [b])
        con.execute("DELETE FROM deals WHERE order_id = ?", [c])
        breaks = db.run(con, "12", from_ts=day[0], to_ts=day[1]).set_index("order_id")["problem"]
    assert breaks.to_dict() == {a: "deal has no LP fill", b: "volume differs", c: "LP fill has no deal"}


def test_daily_report(con, world):
    text = report.build(con, world["cfg"], world["cfg"]["sim"]["start"])
    for heading in ("House P&L for the day", "Alerts", "LP execution", "Reconciliation with LPs"):
        assert heading in text
    assert "all match" in text


def test_investigator_tells_a_stale_fill_from_a_normal_one(con):
    pick = lambda where: con.execute(
        f"""
        SELECT d.deal_id FROM deals d
        JOIN truth_deals t USING (deal_id)
        JOIN symbols s ON s.symbol = d.symbol
        ASOF JOIN ref_mid r ON r.symbol = d.symbol AND d.ts >= r.ts
        WHERE {where} ORDER BY d.deal_id LIMIT 1
        """
    ).fetchall()[0][0]
    edge = "d.side * (r.mid - d.price) / (s.pip * s.spread_pips)"
    stale = investigate.facts(con, pick(f"t.pattern = 'latency_arb' AND {edge} > 1.5"))
    normal = investigate.facts(con, pick(f"t.pattern = 'retail' AND {edge} BETWEEN -1 AND -0.4"))
    assert investigate.verdict(stale)[0] == "off-market, in the client's favour"
    assert "LP3" in stale["lps_away"]
    assert investigate.verdict(normal)[0] == "on-market"
    assert "the trade stands" in investigate.render(normal)
    with pytest.raises(ValueError):
        investigate.facts(con, -1)


def test_investigator_reports_the_lp_on_an_a_book_deal(con):
    deal = con.execute("SELECT min(deal_id) FROM deals WHERE route <> 'B-book'").fetchall()[0][0]
    f = investigate.facts(con, deal)
    assert f["lp_latency_ms"] > 0 and f"A-book, {f['route']} filled" in investigate.render(f)
