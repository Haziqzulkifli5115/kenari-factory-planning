import math

from .twin import capacity, scrap_rate


def chain_yield(M, st, o, d, from_idx=0):
    y = 1.0
    for s in M.route[o["product"]][from_idx:]:
        y *= 1 - scrap_rate(st, s, o["product"], d)
    return y


def start_need(M, st, o, done, d):
    route = M.route[o["product"]]
    exp_final = done[route[-1]]
    for i in range(len(route) - 1):
        buf = done[route[i]] - done[route[i + 1]]
        if buf > 0:
            exp_final += buf * chain_yield(M, st, o, d, i + 1)
    short = o["qty"] - exp_final
    if short <= 0:
        return 0
    need = math.ceil(short / chain_yield(M, st, o, d, 0)) + 1
    return max(0, min(need, math.ceil(o["qty"] * 1.15) - done[route[0]]))


def stock_at_start(st):
    stock = dict(st.stock)
    for p in st.pos:
        if p.get("arrival") is not None and p["arrival"] <= st.day and not p.get("received"):
            stock[p["material"]] = stock.get(p["material"], 0) + p["qty"]
    for h in st.holds:
        if h["day"] == st.day:
            stock[h["material"]] = max(0, stock.get(h["material"], 0) - h["qty"])
    return stock


def est_days(M, o):
    worst = 0.0
    for s in M.route[o["product"]]:
        worst = max(worst, max(0, o["qty"] - o["done"][s]) * M.ct[o["product"]][s] / M.cap[s])
    return worst


def priority(M, st, th):
    d = st.day
    keys = {}
    for oid, o in st.orders.items():
        if not o["open"]:
            continue
        slack = o["due"] - d - est_days(M, o)
        pen = o["penalty"] * (1.5 if o.get("rush") else 1.0)
        if th["rule"] == "edd":
            k = (o["due"], -pen)
        elif th["rule"] == "slack":
            k = (slack, -pen)
        else:
            k = (-pen / max(0.5, 1 + slack),)
        keys[oid] = k
    return sorted(keys, key=lambda x: (keys[x], x))


def _allocate(M, st, th, order_rank, ot, fill, ignore_material=False):
    d = st.day
    done = {oid: dict(o["done"]) for oid, o in st.orders.items() if o["open"]}
    stock = stock_at_start(st)
    last = dict(st.last_prod)
    runs, fills, blocked = [], [], {}
    used = {}
    for s in M.stations:
        cap = capacity(M, st, s, d, ot.get(s, 0))
        u = 0.0
        cands = []
        for oid in order_rank:
            o = st.orders[oid]
            if s not in M.ct[o["product"]]:
                continue
            route = M.route[o["product"]]; i = route.index(s)
            if i == 0:
                if not o.get("rush") and o["due"] > d + th["L"]:
                    continue
                av = start_need(M, st, o, done[oid], d)
            else:
                av = done[oid][route[i - 1]] - done[oid][s]
            if av > 0:
                cands.append([oid, av])
        rank = {c[0]: n for n, c in enumerate(cands)}
        while cands:
            pick = 0
            top_rank = rank[cands[0][0]]
            for n, (oid, _) in enumerate(cands):
                if rank[oid] > top_rank + th["group"]:
                    break
                if st.orders[oid]["product"] == last.get(s):
                    pick = n
                    break
            oid, av = cands.pop(pick)
            o = st.orders[oid]; prod = o["product"]; ct = M.ct[prod][s]
            setup = 0 if last.get(s) == prod else M.setup[s]
            left = cap - u
            capq = int((left - setup) // ct) if left > setup else 0
            lines = [l for l in M.bom(prod, d, st.ecns) if l[2] == s]
            matq = 10 ** 9 if ignore_material else min([int(stock.get(m, 0) // q) for m, q, _ in lines] or [10 ** 9])
            qty = min(av, capq, matq)
            if st.shortages is not None and matq < min(av, capq):
                short = [m for m, q, _ in lines if stock.get(m, 0) < q * min(av, capq)]
                st.shortages.append((d, oid, s, min(av, capq) - max(matq, 0), tuple(short)))
            urgent = o.get("rush") or o["due"] <= d + th["ot_k"]
            if capq < min(av, matq) and urgent:
                blocked[s] = blocked.get(s, 0) + (min(av, matq) - max(capq, 0)) * ct + (setup if capq <= 0 else 0)
            if qty <= 0:
                if fill and av > 0:
                    fills.append(dict(order=oid, station=s, qty=int(av), fill=True))
                continue
            u += setup + qty * ct
            last[s] = prod
            for m, q, _ in lines:
                stock[m] = stock.get(m, 0) - q * qty
            done[oid][s] += int(round(qty * (1 - scrap_rate(st, s, prod, d))))
            runs.append(dict(order=oid, station=s, qty=int(qty)))
            if fill and av - qty > 0:
                fills.append(dict(order=oid, station=s, qty=int(av - qty), fill=True))
        used[s] = u
    return runs, fills, blocked, used


def make_plan(M, st, th, ot=None, fill=False, ignore_material=False):
    order_rank = priority(M, st, th)
    if ot is None:
        ot = {}
        if th["ot_k"] >= 0:
            for _ in range(3):
                _, _, blocked, _ = _allocate(M, st, th, order_rank, ot, False, ignore_material)
                changed = False
                for s, mins in blocked.items():
                    want = min(M.ot_max, max(ot.get(s, 0), int(math.ceil(mins / 10.0) * 10)))
                    if want > ot.get(s, 0):
                        ot[s] = want; changed = True
                if not changed:
                    break
    runs, fills, _, used = _allocate(M, st, th, order_rank, ot, fill, ignore_material)
    ot2 = {}
    for s, v in ot.items():
        need = used[s] - capacity(M, st, s, st.day, 0)
        if need > 0:
            ot2[s] = int(min(v, math.ceil(need / 10.0) * 10))
    return dict(runs=runs + fills, overtime=ot2), order_rank
