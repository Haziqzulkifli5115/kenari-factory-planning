import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "app"))
import server
from eval.parse_eval import compare, truth_of
from kenari.planner import Planner


def stage(path):
    dst = os.path.join(ROOT, "scenarios", os.path.basename(path))
    if os.path.abspath(path) != os.path.abspath(dst):
        shutil.copy(path, dst)
    return os.path.basename(path)


def run_ours(path, use_llm=False, cfg=None):
    name = stage(path)
    c = server.app.test_client()
    c.post("/reset", json={"scenario": name})
    P = Planner(c.get("/master").get_json(), os.path.join(ROOT, "history"), cfg=cfg, use_llm=use_llm)
    times, daylog = [], []
    while True:
        b = c.get("/briefing").get_json()
        if b["finished"]:
            break
        snap = P.plan(b)
        times.append(snap["ms"])
        res = c.post("/plan", json=snap["plan"]).get_json()
        daylog.append(dict(day=b["day"], ms=snap["ms"], projected=snap["projected_cost"], cost=res.get("cost_so_far"),
                           approvals=len(snap["approvals"]), ot=snap["plan"]["overtime"],
                           expedites=[(p["material"], p["qty"]) for p in snap["plan"]["purchases"] if p["expedite"]]))
    rep = c.get("/report").get_json()
    sc = json.load(open(path))
    truth = {}
    for e in sc["events"]:
        if e.get("message"):
            truth[(e["announce_day"], e["message"]["text"])] = e
    pr = []
    for m in P.facts.messages:
        e = truth.get((m["day"], m["text"]))
        if not e:
            continue
        ok, errs, hal = compare(truth_of(e), m["facts"], m["quarantined"], sc["days"])
        pr.append(dict(ok=ok, errs=errs, halluc=hal, kind=e["type"], text=m["text"][:80]))
    return dict(report=rep, replan_ms=dict(avg=round(sum(times) / len(times)), max=max(times)), days=daylog,
                parsing=dict(n=len(pr), correct=sum(p["ok"] for p in pr), hallucinated=sum(p["halluc"] for p in pr),
                             wrong=[p for p in pr if not p["ok"]]))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def run_baseline(path):
    name = stage(path)
    port = free_port()
    env = dict(os.environ, SCENARIO=os.path.join(ROOT, "scenarios", name), PORT=str(port), ALLOW_RESET="1", MODE="manual")
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "server.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1); break
            except Exception:
                time.sleep(0.2)
        out = subprocess.run([sys.executable, os.path.join(ROOT, "baseline_client.py"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=600)
        return json.loads(out.stdout)
    finally:
        srv.terminate()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    paths = args or ([os.path.join(ROOT, "scenarios", "practice1.json"), os.path.join(ROOT, "scenarios", "practice2.json")] +
                     sorted(glob.glob(os.path.join(ROOT, "eval", "scenarios", "*.json"))))
    use_llm = os.getenv("USE_LLM", "0") == "1"
    os.makedirs(os.path.join(ROOT, "eval", "results"), exist_ok=True)
    rows = []
    for p in paths:
        r = run_ours(p, use_llm)
        base = None if "--no-baseline" in sys.argv else run_baseline(p)
        r["baseline"] = base
        name = os.path.splitext(os.path.basename(p))[0]
        json.dump(r, open(os.path.join(ROOT, "eval", "results", name + ".json"), "w"), indent=1)
        k = r["report"]["kpi"]
        rows.append((name, r["report"]["total_cost"], base["total_cost"] if base else None, k["on_time_pct"], base["kpi"]["on_time_pct"] if base else None,
                     k["shortage_events"], r["replan_ms"]["avg"], r["replan_ms"]["max"], f"{r['parsing']['correct']}/{r['parsing']['n']}", r["parsing"]["hallucinated"]))
        print(rows[-1], r["report"]["cost"], flush=True)
    print("\n%-14s %10s %10s %7s %7s %6s %7s %7s %7s %5s" % ("scenario", "ours RM", "base RM", "OT% us", "OT% bl", "short", "avg ms", "max ms", "parse", "hall"))
    for r in rows:
        print("%-14s %10.0f %10s %7.1f %7s %6d %7d %7d %7s %5d" % (r[0], r[1], f"{r[2]:.0f}" if r[2] is not None else "-", r[3],
                                                                  f"{r[4]:.1f}" if r[4] is not None else "-", r[5], r[6], r[7], r[8], r[9]))
    if all(r[2] for r in rows):
        print("total ours RM %.0f vs baseline RM %.0f (%.0f%% lower)" % (sum(r[1] for r in rows), sum(r[2] for r in rows),
                                                                      100 * (1 - sum(r[1] for r in rows) / sum(r[2] for r in rows))))


if __name__ == "__main__":
    main()
