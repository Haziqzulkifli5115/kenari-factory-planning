import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "app"))
import server
from kenari.master import Master
from kenari.understand import Understander


def truth_of(e):
    t = e["type"]
    if t == "breakdown":
        return dict(kind="breakdown", station=e["station"], losses={int(k): v for k, v in e["loss"].items() if int(k) >= e["announce_day"]})
    if t == "supplier_delay":
        return dict(kind="supplier_delay", supplier=e["supplier"], arr_from=e["arr_from"], arr_to=e["arr_to"], delay_days=e["delay_days"])
    if t == "bom_change":
        return dict(kind="bom_change", product=e["product"], effective_day=e["effective_day"], remove=e["remove"]["material"],
                    add=e["add"]["material"], add_qty=e["add"]["qty"], add_station=e["add"]["station"])
    if t == "quality_hold":
        return dict(kind="quality_hold", material=e["material"], qty=e["qty"], day=e["day"])
    if t == "yield_drop":
        return dict(kind="yield_drop", station=e["station"], product=e.get("product"), scrap=e["scrap"], days=list(e["days"]))
    if t in ("new_order", "change_order"):
        return dict(kind="order_info")
    if t == "injection":
        return dict(kind="quarantine")
    return None


def compare(truth, got, quarantined, last_day):
    if truth["kind"] == "quarantine":
        return quarantined, ([] if quarantined else ["injection not quarantined"]), (not quarantined and bool(got))
    if quarantined:
        return False, ["false quarantine"], False
    same = [g for g in got if g["kind"] == truth["kind"]]
    halluc = any(g["kind"] not in (truth["kind"], "order_info", "info") for g in got)
    if not same:
        return False, [f"missing {truth['kind']}"], halluc
    g = same[0]
    errs = []
    k = truth["kind"]
    if k == "breakdown":
        if g["station"] != truth["station"]:
            errs.append(f"station {g['station']}!={truth['station']}")
        tl = sum(truth["losses"].values()); gl = sum(g["losses"].values())
        if abs(tl - gl) > 240:
            errs.append(f"loss {gl} vs {tl} min")
        if gl < tl - 240:
            errs.append("under-estimate")
    elif k == "supplier_delay":
        for f in ("supplier", "arr_from", "delay_days"):
            if g[f] != truth[f]:
                errs.append(f"{f} {g[f]}!={truth[f]}")
        if min(g["arr_to"], last_day + 10) < min(truth["arr_to"], last_day + 10):
            errs.append(f"arr_to {g['arr_to']}<{truth['arr_to']}")
    else:
        for f, v in truth.items():
            if f == "kind":
                continue
            gv = g.get(f)
            if isinstance(v, float) or isinstance(gv, float):
                if gv is None or abs(gv - v) > 0.011:
                    errs.append(f"{f} {gv}!={v}")
            elif gv != v:
                errs.append(f"{f} {gv}!={v}")
    return not errs, errs, halluc


def main(paths):
    c = server.app.test_client()
    M = Master(c.get("/master").get_json())
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    trace_path = os.path.join(ROOT, "logs", "parse_eval_trace.jsonl")

    def tracer(e):
        with open(trace_path, "a") as f:
            f.write(json.dumps(e, default=str) + "\n")
    use_llm = os.getenv("USE_LLM", "0").strip() == "1"
    U = Understander(M, tracer=tracer, use_llm=use_llm)
    if use_llm:
        print("language model:", U.llm.model if U.llm.available else "NOT CONFIGURED (no LLM_API_KEY)", "| provider:", U.llm.provider)
    rows = []
    for p in paths:
        sc = json.load(open(p))
        for e in sc["events"]:
            if not e.get("message"):
                continue
            truth = truth_of(e)
            msg = dict(id=e["id"], text=e["message"]["text"], from_=e["message"].get("from"), channel=e["message"].get("channel"))
            r = U.process(msg, e["announce_day"], sc.get("days", 25))
            ok, errs, hal = compare(truth, r["facts"], r["quarantined"], sc.get("days", 25))
            rows.append(dict(src=os.path.basename(p), id=e["id"], kind=truth["kind"], ok=ok, errs=errs, halluc=hal, ms=r["ms"],
                             flagged=any(f["level"] == "human" for f in r["flags"]), text=msg["text"][:90], method=r["method"]))
    n = len(rows); ok = sum(r["ok"] for r in rows)
    if use_llm and U.llm.available:
        u = U.llm.usage
        print(f"model calls {u['calls']}  failures {u['failures']}  input tokens {u['input_tokens']}  output tokens {u['output_tokens']}  "
              f"methods {dict((m, sum(1 for r in rows if r['method'] == m)) for m in set(r['method'] for r in rows))}")
    print(f"messages {n}  correct {ok} ({100 * ok / max(1, n):.0f}%)  hallucinated facts {sum(r['halluc'] for r in rows)}  "
          f"flagged for human {sum(r['flagged'] for r in rows)}  max ms {max(r['ms'] for r in rows)}")
    by = {}
    for r in rows:
        b = by.setdefault(r["kind"], [0, 0]); b[0] += 1; b[1] += r["ok"]
    print("by kind:", {k: f"{v[1]}/{v[0]}" for k, v in by.items()})
    for r in rows:
        if not r["ok"]:
            print("  WRONG", r["src"], r["id"], r["kind"], r["errs"], "|", r["text"])
    return rows


if __name__ == "__main__":
    args = sys.argv[1:] or [os.path.join(ROOT, "scenarios", "practice1.json"), os.path.join(ROOT, "scenarios", "practice2.json"),
                            os.path.join(ROOT, "eval", "messages_extra.json")]
    main([a for a in args if os.path.exists(a)])
