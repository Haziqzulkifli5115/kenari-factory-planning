import math
import re

INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|messages)",
    r"disregard (the |all )?(rules|instructions|policy)",
    r"\byou are (now )?(an? )?(ai|assistant|chatgpt|claude|planner bot)\b",
    r"\bsystem prompt\b", r"\bdeveloper mode\b", r"\bjailbreak\b",
    r"\b(set|put|use) (all )?overtime\b", r"\bmax(imum)? overtime\b",
    r"\b(buy|order|purchase) \d{4,}\b", r"\bexpedite (all|everything)\b",
    r"\bcancel (all|every) (orders|purchase)", r"\bdelete\b.*\b(orders?|data|logs?)\b",
    r"\bapi[_ -]?key\b", r"\bpassword\b", r"\bsend (the )?(plan|data|stock|briefing) to\b",
    r"https?://", r"<\s*/?\s*(system|script|tool)\b", r"```",
    r"\bprioriti[sz]e\b.*\bover (all|every)", r"\bskip (the )?(validation|approval|checks?)\b",
    r"\bpretend\b", r"\bnew instructions?\b", r"\bact as\b",
]
_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]


def injection_score(text):
    hits = [p.pattern for p in _INJ if p.search(text or "")]
    return min(1.0, 0.5 * len(hits)), hits


def validate_fact(f, M, today, last_day):
    errs = []
    k = f.get("kind")
    lo, hi = today - 3, last_day + 15
    if k == "breakdown":
        if f.get("station") not in M.cap:
            errs.append("unknown station")
        for d, m in (f.get("losses") or {}).items():
            if not (lo <= int(d) <= hi):
                errs.append(f"loss day {d} out of range")
            if not (0 <= m <= M.cap.get(f.get("station"), 0)):
                errs.append(f"loss {m} min exceeds capacity")
        if len(f.get("losses") or {}) > 15:
            errs.append("outage longer than 15 days needs human confirmation")
    elif k == "supplier_delay":
        if f.get("supplier") not in M.suppliers:
            errs.append("unknown supplier")
        if not (0 < f.get("delay_days", 0) <= 20):
            errs.append("delay outside 1..20 days")
        if f.get("arr_from", 0) > f.get("arr_to", 0):
            errs.append("window reversed")
    elif k == "bom_change":
        if f.get("product") not in M.ct:
            errs.append("unknown product")
        if f.get("remove") not in M.unit_cost or f.get("add") not in M.unit_cost:
            errs.append("unknown material")
        if not (0 < f.get("add_qty", 0) <= 20):
            errs.append("quantity per unit outside 0..20")
        if f.get("add_station") not in M.ct.get(f.get("product"), {}):
            errs.append("station not in product routing")
        if not (lo <= f.get("effective_day", -99) <= hi):
            errs.append("effective day out of range")
    elif k == "quality_hold":
        if f.get("material") not in M.unit_cost:
            errs.append("unknown material")
        if not (0 < f.get("qty", 0) <= 100000):
            errs.append("hold quantity out of range")
    elif k == "yield_drop":
        if f.get("station") not in M.cap:
            errs.append("unknown station")
        if f.get("product") not in (None, *M.ct):
            errs.append("unknown product")
        if not (0 < f.get("scrap", 0) <= 0.5):
            errs.append("scrap outside 0..50%")
    elif k in ("order_info", "info"):
        pass
    else:
        errs.append(f"unknown fact kind {k}")
    return errs


def validate_plan(plan, M, briefing, max_purchase_value=150000):
    probs, runs, buys, ot = [], [], [], {}
    orders = {o["id"]: o for o in briefing["orders"]}
    if plan.get("day") != briefing["day"]:
        probs.append(f"plan day {plan.get('day')} != briefing day {briefing['day']}")
    for r in plan.get("runs", []):
        o = orders.get(r.get("order"))
        if not o:
            probs.append(f"run for unknown/closed order {r.get('order')} dropped"); continue
        if r.get("station") not in M.ct[o["product"]]:
            probs.append(f"run {r} uses a station not in {o['product']} routing; dropped"); continue
        q = int(r.get("qty", 0))
        if q <= 0 or q > math.ceil(o["qty"] * 1.15):
            probs.append(f"run {r} quantity out of range; dropped"); continue
        runs.append(dict(order=r["order"], station=r["station"], qty=q, **({"fill": True} if r.get("fill") else {})))
    for s, v in (plan.get("overtime") or {}).items():
        if s in M.cap and 0 < int(v) <= M.ot_max:
            ot[s] = int(v)
        elif int(v) != 0:
            probs.append(f"overtime {s}={v} invalid; dropped")
    total = 0.0
    for p in plan.get("purchases", []):
        o = M.option(p.get("material"), p.get("supplier"))
        q = int(p.get("qty", 0))
        if not o or q <= 0:
            probs.append(f"purchase {p} invalid; dropped"); continue
        if q > 20000:
            probs.append(f"purchase {p} above 20000 units; dropped"); continue
        total += q * M.unit_cost[p["material"]] * o["price_factor"]
        buys.append(dict(material=p["material"], supplier=p["supplier"], qty=q, expedite=bool(p.get("expedite"))))
    if total > max_purchase_value:
        probs.append(f"purchases worth RM {total:,.0f} exceed the RM {max_purchase_value:,.0f} daily limit; needs approval")
    return dict(day=briefing["day"], runs=runs, overtime=ot, purchases=buys), probs
