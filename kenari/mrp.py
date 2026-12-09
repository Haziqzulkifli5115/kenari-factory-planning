import math


def reorder_rule(M, st, lead_buffer=1):
    d = st.day
    need = {}
    for o in st.orders.values():
        if not o["open"]:
            continue
        p = o["product"]
        for m, q, s in M.bom(p, d + 3, st.ecns):
            rem = max(0, math.ceil(o["qty"] * 1.02) - o["done"][s])
            need[m] = need.get(m, 0) + rem * q
    onorder = {}
    for po in st.pos:
        onorder[po["material"]] = onorder.get(po["material"], 0) + po["qty"]
    buys = []
    for m, n in need.items():
        short = n - st.stock.get(m, 0) - onorder.get(m, 0)
        if short > 0 and M.options.get(m):
            opt = min(M.options[m], key=lambda x: x["lead_days"])
            buys.append(dict(material=m, supplier=opt["supplier"], qty=short, expedite=False))
    return buys


def projected_position(M, st, cons, forecast, arrivals_buffer, horizon):
    d = st.day
    proj = {}
    for m in M.materials:
        arr = {}
        for po in st.pos:
            if po["material"] == m:
                a = po["arrival"] + arrivals_buffer.get(po["supplier"], 0)
                arr[a] = arr.get(a, 0) + po["qty"]
        hold = {h["day"]: h["qty"] for h in st.holds if h["material"] == m and h["day"] >= d}
        level = st.stock.get(m, 0)
        row = {}
        for t in range(d, horizon + 1):
            level += sum(q for a, q in arr.items() if a == t or (t == d and a < d))
            level -= hold.get(t, 0)
            level -= cons.get(m, {}).get(t, 0) + forecast.get(m, {}).get(t, 0)
            row[t] = level
        proj[m] = row
    return proj


def plan_purchases(M, st, cons, forecast, cfg, delay_facts):
    d = st.day
    horizon = st.last_day + cfg["beyond_days"]
    buf = cfg["arrival_buffer"]
    proj = projected_position(M, st, cons, forecast, buf, horizon)
    buys, notes = [], []
    for m in M.materials:
        opts = M.options.get(m) or []
        if not opts:
            continue
        def eff_lead(o):
            a = d + o["lead_days"]
            return a + extra_delay(delay_facts, o["supplier"], a) + buf.get(o["supplier"], 0)
        opt = min(opts, key=lambda o: (eff_lead(o), o["price_factor"]))
        arrive = eff_lead(opt)
        cover = cfg["cover_local"] if opt["lead_days"] <= 4 else cfg["cover_overseas"]
        t_end = min(horizon, arrive + cover)
        if arrive > horizon:
            continue
        row = proj[m]
        daily = max(0.0, (row[d] - row[t_end]) / max(1, t_end - d)) if t_end > d else 0
        safety = cfg["safety_days"] * daily
        low = min(row[t] for t in range(arrive, t_end + 1))
        if low < safety:
            qty = safety - low
            q = M.round_qty(m, opt["supplier"], qty)
            buys.append(dict(material=m, supplier=opt["supplier"], qty=q, expedite=False))
            first_short = next((t for t in range(d, horizon + 1) if row[t] < 0), None)
            notes.append(dict(material=m, supplier=opt["supplier"], qty=q, arrive=arrive, first_short=first_short,
                              reason=f"projected stock falls to {int(low)} by {t_end} (needs cover to Day {t_end})"))
            for t in range(arrive, horizon + 1):
                row[t] += q
    return buys, proj, notes


def expedite_candidates(M, st, proj, cfg, delay_facts):
    d = st.day
    out = []
    a_exp = d + M.exp_lead
    for m, row in proj.items():
        opts = M.options.get(m) or []
        if not opts:
            continue
        horizon = max(row)
        normal = min(d + o["lead_days"] + extra_delay(delay_facts, o["supplier"], d + o["lead_days"]) for o in opts)
        window = [t for t in range(a_exp, min(normal, horizon + 1)) if row[t] < 0]
        if not window:
            continue
        deficit = -min(row[t] for t in range(a_exp, min(normal + cfg["exp_cover"], horizon + 1)))
        if deficit <= 0:
            continue
        full = net_need(M, st, m, normal)
        qtys = sorted({round(deficit), round(max(deficit, full))})
        for want in qtys:
            opt = min(opts, key=lambda o: M.round_qty(m, o["supplier"], want) * o["price_factor"])
            q = M.round_qty(m, opt["supplier"], want)
            premium = q * M.unit_cost[m] * opt["price_factor"] * (M.exp_factor - 1)
            out.append(dict(material=m, supplier=opt["supplier"], qty=q, expedite=True, first_short=window[0], premium=round(premium, 2)))
    return out


def extra_delay(delay_facts, supplier, arrival):
    x = 0
    for f in delay_facts:
        if f["supplier"] == supplier and f["arr_from"] <= arrival <= f["arr_to"]:
            x = max(x, f["delay_days"])
    return x


def net_need(M, st, m, before_day):
    need = 0.0
    for o in st.orders.values():
        if not o["open"]:
            continue
        for mm, q, s in M.bom(o["product"], max(st.day, max((e["effective_day"] for e in st.ecns if e["product"] == o["product"]), default=0)), st.ecns):
            if mm == m:
                need += max(0, o["qty"] * 1.03 - o["done"][s]) * q
    have = st.stock.get(m, 0) + sum(p["qty"] for p in st.pos if p["material"] == m and p["arrival"] < before_day)
    return max(0.0, need - have)
