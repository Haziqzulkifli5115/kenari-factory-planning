def rm(x):
    return f"RM {x:,.0f}"


def describe_fact(M, f):
    k = f["kind"]
    if k == "breakdown":
        if not f["losses"]:
            return f"{f['station']} ({M.station_name[f['station']]}): past loss only, already fixed - no effect on the plan."
        days = sorted(f["losses"])
        full = [d for d in days if f["losses"][d] >= M.cap[f["station"]]]
        part = [d for d in days if d not in full]
        txt = f"{f['station']} ({M.station_name[f['station']]})"
        if full:
            txt += f" down on {', '.join(M.day_label(d) for d in full)}"
        if part:
            txt += ("; " if full else " ") + "reduced on " + ", ".join(f"{M.day_label(d)} (-{f['losses'][d]} min)" for d in part)
        ret = max(days) + 1
        return txt + f". Planned return to full capacity: {M.day_label(ret)}."
    if k == "supplier_delay":
        to = "onwards" if f["arr_to"] >= 900 else f"to Day {f['arr_to']}"
        aff = f.get("affected") or {}
        ids = list(aff)
        po = (f" Affects {', '.join(ids[:5])}" + (f" and {len(ids) - 5} more" if len(ids) > 5 else "") + ".") if aff else " No open purchase order is in that window."
        return f"{f['supplier']} deliveries due Day {f['arr_from']} {to} arrive {f['delay_days']} working days late.{po}"
    if k == "bom_change":
        if f["remove"] == f["add"]:
            return f"ECN: {f['product']} uses {f['add_qty']} x {f['add']} per unit from {M.day_label(f['effective_day'])}."
        return f"ECN: {f['product']} replaces {f['remove']} with {f['add']} (x{f['add_qty']}, at {f['add_station']}) from {M.day_label(f['effective_day'])}."
    if k == "quality_hold":
        return f"Quality hold: {f['qty']} x {f['material']} removed from usable stock on {M.day_label(f['day'])}."
    if k == "yield_drop":
        who = f["product"] or "all products"
        return f"Yield drop at {f['station']} for {who}: about {f['scrap'] * 100:.0f}% scrap on Days {f['days'][0]}-{f['days'][-1]}; more units are started to compensate."
    if k == "order_info":
        return f"Order message about {', '.join(f.get('orders', []))}{' (rush)' if f.get('rush') else ''}; the order book already reflects it."
    return k


def order_risks(M, st, end_state, shortages):
    out = []
    cause_by_order = {}
    for d, oid, s, units, mats in shortages:
        c = cause_by_order.setdefault(oid, {})
        for m in mats:
            c[m] = c.get(m, 0) + units
    for oid, o in st.orders.items():
        e = end_state.orders.get(oid) if end_state else None
        done_day = e.get("complete_day") if e else None
        route = M.route[o["product"]]
        prog = {s: round(100 * min(1, o["done"][s] / max(1, o["qty"]))) for s in route}
        late_by = None
        if done_day is None:
            late_by = max(0, end_state.last_day - o["due"] + 1) if o["due"] <= end_state.last_day else None
        elif done_day > o["due"]:
            late_by = done_day - o["due"]
        cause = None
        if late_by:
            mats = cause_by_order.get(oid)
            if mats:
                cause = "waiting for " + ", ".join(sorted(mats, key=lambda m: -mats[m])[:2])
            else:
                cause = "capacity (queue at the bottleneck)"
        out.append(dict(order=oid, product=o["product"], qty=o["qty"], due=o["due"], penalty=o["penalty"], rush=o.get("rush", False),
                        progress=prog, projected_done=done_day, late_days=late_by or 0, at_risk=bool(late_by), cause=cause))
    out.sort(key=lambda r: (not r["rush"], r["due"], -r["penalty"]))
    return out


def explain(M, st, result, facts_new, prev=None, limits=None):
    lim = dict(expedite_each=2000, expedite_total=5000, overtime_total=240, purchase_value=60000, **(limits or {}))
    plan = result["plan"]
    lines, approvals = [], []
    risks = result["risks"]
    late = [r for r in risks if r["at_risk"]]
    lines.append(f"{M.day_label(st.day)}: projected cost to end of horizon {rm(result['projected_cost'])}; "
                 f"{len(late)} of {len(risks)} open orders projected late.")
    for f in facts_new:
        lines.append("Change: " + describe_fact(M, f))
    if prev:
        before = {r["order"]: r for r in prev.get("risks", [])}
        moved = []
        for r in risks:
            b = before.get(r["order"])
            if b and r["late_days"] != b["late_days"]:
                moved.append(f"{r['order']} ({r['product']}) {'now' if r['late_days'] > b['late_days'] else 'no longer as'} late: {b['late_days']} -> {r['late_days']} days")
        if moved:
            lines.append("Effect on orders: " + "; ".join(moved[:8]) + ("" if len(moved) <= 8 else f"; +{len(moved) - 8} more"))
        dc = result["projected_cost"] - prev.get("projected_cost", result["projected_cost"])
        if abs(dc) >= 1:
            lines.append(f"Projected cost {'up' if dc > 0 else 'down'} {rm(abs(dc))} versus the previous plan.")
    for r in late[:6]:
        txt = f"{r['order']} ({r['product']}, {r['qty']} pcs, due Day {r['due']}, {rm(r['penalty'])}/day) projected {r['late_days']} day(s) late - {r['cause']}."
        lines.append("Risk: " + txt)
        if r["rush"]:
            approvals.append(dict(kind="rush_late", text=f"Rush order {txt} Tell the customer or approve extra measures.", order=r["order"]))
    ot = plan.get("overtime", {})
    if ot:
        lines.append("Overtime: " + ", ".join(f"{s} +{v} min" for s, v in ot.items()) + f" ({rm(sum(ot.values()) * M.ot_cost)}), chosen because it lowers projected penalties more than it costs.")
        if sum(ot.values()) > lim["overtime_total"]:
            approvals.append(dict(kind="overtime", text=f"Overtime of {sum(ot.values())} min today ({rm(sum(ot.values()) * M.ot_cost)}) is above the {lim['overtime_total']} min guideline."))
    exp = [p for p in plan["purchases"] if p.get("expedite")]
    tot_prem = 0.0
    for e in result["expedite"]:
        if e.get("accepted"):
            tot_prem += e["premium"]
            saved = (e.get("cost_without") or 0) - (e.get("cost_with") or 0)
            if e.get("forced"):
                lines.append(f"Expedite {e['qty']} x {e['material']} requested by a planner (premium {rm(e['premium'])}).")
                continue
            lines.append(f"Expedite {e['qty']} x {e['material']} from {e['supplier']} (arrives Day {st.day + M.exp_lead}, premium {rm(e['premium'])}): "
                         f"stock runs out on Day {e['first_short']} before a normal delivery can arrive; without it projected cost is {rm(saved)} higher.")
            if e["premium"] > lim["expedite_each"]:
                approvals.append(dict(kind="expedite", text=f"Approve expedite of {e['qty']} x {e['material']} (premium {rm(e['premium'])})?", material=e["material"]))
    if tot_prem > lim["expedite_total"]:
        approvals.append(dict(kind="expedite_total", text=f"Total expedite premium today {rm(tot_prem)} exceeds {rm(lim['expedite_total'])}."))
    normal = [p for p in plan["purchases"] if not p.get("expedite")]
    if normal:
        val = sum(p["qty"] * M.unit_cost[p["material"]] * M.option(p["material"], p["supplier"])["price_factor"] for p in normal)
        lines.append(f"Purchases: {len(normal)} normal orders worth {rm(val)} (fastest reliable supplier; quantities cover open orders, forecast demand and a safety buffer).")
        if val > lim["purchase_value"] and val <= lim.get("hard_purchase_value", 250000):
            approvals.append(dict(kind="purchase_value", text=f"Normal purchases today worth {rm(val)} exceed {rm(lim['purchase_value'])}."))
    bought = {p["material"] for p in plan["purchases"]}
    for m, row in sorted(result["projection"].items()):
        exp_day = st.day + M.exp_lead
        short = [t for t in sorted(row) if row[t] < 0 and exp_day <= t <= min(st.last_day, st.day + 10)]
        normal = min([st.day + o["lead_days"] for o in M.options.get(m, [])] or [999])
        if short and short[0] < normal and m not in bought and not any(po["material"] == m and po["arrival"] <= short[0] for po in st.pos):
            hurt = sorted({oid for d, oid, s, u, mats in result["shortages"] if m in mats})[:6]
            if not hurt:
                continue
            txt = (f"{m} runs out on Day {short[0]} and no purchase can arrive in time without air freight; the optimiser judged "
                   f"expediting not worth the premium on current information. Affected: {', '.join(hurt)}.")
            lines.append("Shortage: " + txt)
            approvals.append(dict(kind="shortage", text=txt + " Approve to keep this decision, or reject to ask for an expedite on the next re-plan.", material=m))
    th = result["theta"]
    lines.append(f"Sequencing rule chosen by simulation: {th['rule'].upper()} priority, start orders up to {th['L']} days ahead, "
                 f"changeover grouping {th['group']}, overtime trigger {th['ot_k']} (best of {result['n_rollouts']} simulated policies).")
    return lines, approvals
