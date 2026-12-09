import math

BASE_SCRAP = {"S5": 0.01}
DEFAULT_SCRAP = 0.005


class State:
    __slots__ = ("day", "last_day", "orders", "stock", "pos", "last_prod", "loss", "yields", "ecns", "holds", "cost", "log", "shortages")

    def __init__(self):
        self.day = 1
        self.last_day = 25
        self.orders = {}
        self.stock = {}
        self.pos = []
        self.last_prod = {}
        self.loss = {}
        self.yields = []
        self.ecns = []
        self.holds = []
        self.cost = dict(late_penalty=0.0, overtime=0.0, expedite=0.0, holding=0.0, obsolete=0.0)
        self.log = None
        self.shortages = None

    def copy(self):
        n = State()
        n.day, n.last_day = self.day, self.last_day
        n.orders = {k: dict(v, done=dict(v["done"])) for k, v in self.orders.items()}
        n.stock = dict(self.stock)
        n.pos = [dict(p) for p in self.pos]
        n.last_prod = dict(self.last_prod)
        n.loss, n.yields, n.ecns, n.holds = self.loss, self.yields, self.ecns, self.holds
        n.cost = dict(self.cost)
        return n

    def total(self):
        return sum(self.cost.values())


def scrap_rate(st, s, product, d):
    base = BASE_SCRAP.get(s, DEFAULT_SCRAP)
    for e in st.yields:
        if e["station"] == s and d in e["days"] and e.get("product") in (None, product):
            base = max(base, e["scrap"])
    return base


def capacity(M, st, s, d, ot=0):
    return max(0, M.cap[s] + ot - st.loss.get((s, d), 0))


def step(M, st, plan, ignore_material=False, consumption=None):
    d = st.day
    for p in st.pos:
        if p.get("arrival") is not None and p["arrival"] <= d and not p.get("received"):
            st.stock[p["material"]] = st.stock.get(p["material"], 0) + p["qty"]
            p["received"] = True
    st.pos = [p for p in st.pos if not p.get("received")]
    for h in st.holds:
        if h["day"] == d:
            st.stock[h["material"]] = max(0, st.stock.get(h["material"], 0) - h["qty"])
    for pu in plan.get("purchases", []):
        o = M.option(pu["material"], pu["supplier"])
        if not o:
            continue
        q = M.round_qty(pu["material"], pu["supplier"], pu["qty"])
        lead = M.exp_lead if pu.get("expedite") else o["lead_days"]
        if pu.get("expedite"):
            st.cost["expedite"] += q * M.unit_cost[pu["material"]] * o["price_factor"] * (M.exp_factor - 1)
        st.pos.append(dict(id="plan", material=pu["material"], supplier=pu["supplier"], qty=q, arrival=d + lead))
    ot = {s: min(max(0, int(v)), M.ot_max) for s, v in plan.get("overtime", {}).items() if s in M.cap}
    st.cost["overtime"] += sum(ot.values()) * M.ot_cost
    cap = {s: capacity(M, st, s, d, ot.get(s, 0)) for s in M.stations}
    used = {s: 0.0 for s in M.stations}
    res = []
    runs = sorted(plan.get("runs", []), key=lambda r: M.stations.index(r["station"]) if r.get("station") in M.cap else 99)
    for r in runs:
        o = st.orders.get(r["order"])
        s, want = r["station"], int(r["qty"])
        if not o or not o["open"] or s not in M.ct[o["product"]] or want <= 0:
            continue
        prod = o["product"]; route = M.route[prod]; i = route.index(s); ct = M.ct[prod][s]
        avail = math.ceil(o["qty"] * 1.15) - o["done"][s] if i == 0 else o["done"][route[i - 1]] - o["done"][s]
        setup = 0 if st.last_prod.get(s) == prod else M.setup[s]
        left = cap[s] - used[s]
        capq = int((left - setup) // ct) if left > setup else 0
        lines = [l for l in M.bom(prod, d, st.ecns) if l[2] == s]
        matq = 10 ** 9 if ignore_material else min([int(st.stock.get(m, 0) // q) for m, q, _ in lines] or [10 ** 9])
        qty = min(want, max(avail, 0), capq, matq)
        if qty <= 0:
            continue
        used[s] += setup + qty * ct
        st.last_prod[s] = prod
        for m, q, _ in lines:
            st.stock[m] = st.stock.get(m, 0) - q * qty
            if consumption is not None:
                consumption.setdefault(m, {}).setdefault(d, 0)
                consumption[m][d] += q * qty
        good = int(round(qty * (1 - scrap_rate(st, s, prod, d))))
        o["done"][s] += good
        res.append((r["order"], s, qty, good))
    for o in st.orders.values():
        if o["open"] and o["done"][M.route[o["product"]][-1]] >= o["qty"]:
            o["open"] = False
            o["complete_day"] = d
    for o in st.orders.values():
        if o["open"] and d >= o["due"]:
            st.cost["late_penalty"] += o["penalty"]
    st.cost["holding"] += sum(max(v, 0) * M.unit_cost.get(m, 0) for m, v in st.stock.items()) * M.hold_rate
    st.day += 1
    if st.day > st.last_day:
        used_mats = {l[0] for p in M.products for l in M.bom(p, st.last_day, st.ecns)}
        st.cost["obsolete"] = sum(max(v, 0) * M.unit_cost.get(m, 0) for m, v in st.stock.items() if m not in used_mats)
    return res, cap, used
