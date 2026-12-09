import argparse
import os
import time

from .service import Service


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", default=os.getenv("SIM_URL", "http://localhost:8090"))
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--days", type=int, default=999)
    args = ap.parse_args()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    svc = Service(args.sim, os.path.join(root, "history"), mode="supervised", use_llm=not args.no_llm,
                  trace_path=os.path.join(root, "logs", "trace.jsonl"))
    n = 0
    while n < args.days:
        snap = svc.run_once("headless daily plan")
        if snap is None:
            print(svc.sim.call("/report"))
            break
        print(f"\n=== {svc.planner.M.day_label(snap['day'])}  ({snap['ms']} ms) ===")
        for line in snap["explanation"]:
            print(" -", line)
        for a in snap["approvals"]:
            print(" ! needs review:", a["text"])
        clock = svc.status.get("clock") or {}
        r = svc.submit(snap, "headless agent") if clock.get("mode") != "auto" else svc.maybe_submit(snap)
        if r.get("error"):
            print("submit failed:", r["error"]); time.sleep(2)
        if clock.get("mode") == "auto":
            while (svc.sim.call("/clock").get("day")) == snap["day"]:
                time.sleep(1)
        n += 1


if __name__ == "__main__":
    main()
