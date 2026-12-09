import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "app"))
import server
from kenari.facts import FactStore, build_state
from kenari.forecast import History
from kenari.master import Master
from kenari.optimizer import optimise


def oracle_fact(e):
    t = e["type"]
    if t == "breakdown":
        return dict(kind="breakdown", station=e["station"], losses={int(k): v for k, v in e["loss"].items()})
    if t == "supplier_delay":
        return dict(kind="supplier_delay", supplier=e["supplier"], arr_from=e["arr_from"], arr_to=e["arr_to"], delay_days=e["delay_days"])
    if t == "bom_change":
        return dict(kind="bom_change", product=e["product"], effective_day=e["effective_day"], remove=e["remove"]["material"],
                    add=e["add"]["material"], add_qty=e["add"]["qty"], add_station=e["add"]["station"])
    if t == "quality_hold":
        return dict(kind="quality_hold", material=e["material"], qty=e["qty"], day=e["day"])
    if t == "yield_drop":
        return dict(kind="yield_drop", station=e["station"], product=e.get("product"), scrap=e["scrap"], days=e["days"])
    return None


def run(scn, cfg=None):
    c = server.app.test_client()
    c.post("/reset", json={"scenario": scn})
    sc = json.load(open(os.path.join(ROOT, "scenarios", scn)))
    M = Master(c.get("/master").get_json())
    hist = History(os.path.join(ROOT, "history"))
    facts = FactStore()
    times = []
    while True:
        b = c.get("/briefing").get_json()
        if b["finished"]:
            break
        for e in sc["events"]:
            if e["announce_day"] == b["day"]:
                f = oracle_fact(e)
                if f:
                    facts.add(f, b)
        st = build_state(M, b, facts)
        t0 = time.time()
        r = optimise(M, st, hist, facts.delays, cfg)
        times.append(time.time() - t0)
        c.post("/plan", json=dict(day=b["day"], **r["plan"]))
    rep = c.get("/report").get_json()
    return rep, times


if __name__ == "__main__":
    cfg = json.loads(os.environ.get("CFG", "{}"))
    for scn in sys.argv[1:] or ["practice1.json", "practice2.json"]:
        rep, times = run(scn, cfg)
        print(scn, rep["total_cost"], rep["cost"], rep["kpi"], "avg s/day %.2f max %.2f" % (sum(times) / len(times), max(times)))
