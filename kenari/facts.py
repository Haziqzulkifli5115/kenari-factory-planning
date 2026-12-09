import json
import os

from .twin import State


class FactStore:
    def __init__(self):
        self.breakdowns = []
        self.delays = []
        self.ecns = []
        self.holds = []
        self.yields = []
        self.po_extra = {}
        self.messages = []
        self.seen = set()

    def add(self, fact, briefing):
        k = fact["kind"]
        if k == "breakdown":
            self.breakdowns.append(fact)
        elif k == "supplier_delay":
            aff = {}
            for p in briefing.get("purchase_orders", []):
                exp = p["promised_arrival"] + self.po_extra.get(p["id"], 0)
                if p["supplier"] == fact["supplier"] and fact["arr_from"] <= exp <= fact["arr_to"]:
                    self.po_extra[p["id"]] = self.po_extra.get(p["id"], 0) + fact["delay_days"]
                    aff[p["id"]] = fact["delay_days"]
            fact["affected"] = aff
            self.delays.append(fact)
        elif k == "bom_change":
            self.ecns.append(fact)
        elif k == "quality_hold":
            self.holds.append(fact)
        elif k == "yield_drop":
            self.yields.append(fact)

    def loss_map(self):
        loss = {}
        for b in self.breakdowns:
            for d, m in b["losses"].items():
                k = (b["station"], int(d))
                loss[k] = max(loss.get(k, 0), m)
        return loss

    def save(self, path, key):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(dict(key=key, meta=getattr(self, "meta", {}), breakdowns=self.breakdowns, delays=self.delays, ecns=self.ecns, holds=self.holds, yields=self.yields,
                           po_extra=self.po_extra, messages=self.messages, seen=sorted(self.seen)), f, default=list)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path, key):
        fs = cls()
        try:
            d = json.load(open(path))
        except (OSError, ValueError):
            return fs
        if d.get("key") != key:
            return fs
        fs.breakdowns, fs.delays, fs.ecns, fs.holds, fs.yields = d["breakdowns"], d["delays"], d["ecns"], d["holds"], d["yields"]
        for b in fs.breakdowns:
            b["losses"] = {int(k): v for k, v in b["losses"].items()}
        fs.po_extra, fs.messages, fs.seen = d["po_extra"], d["messages"], set(d["seen"])
        fs.meta = d.get("meta", {})
        return fs

    def to_json(self):
        return json.loads(json.dumps(dict(breakdowns=self.breakdowns, delays=self.delays, ecns=self.ecns, holds=self.holds,
                                          yields=self.yields, po_extra=self.po_extra), default=list))


def build_state(M, b, facts):
    st = State()
    st.day, st.last_day = b["day"], b["last_day"]
    for o in b["orders"]:
        st.orders[o["id"]] = dict(product=o["product"], qty=o["qty"], due=o["due"], penalty=o["penalty_per_day"],
                                  rush=o.get("rush", False), done=dict(o["wip"]), open=True)
    st.stock = dict(b["stock"])
    st.pos = [dict(id=p["id"], material=p["material"], supplier=p["supplier"], qty=p["qty"],
                   arrival=p["promised_arrival"] + facts.po_extra.get(p["id"], 0), promised=p["promised_arrival"])
              for p in b["purchase_orders"]]
    st.last_prod = dict(b["last_product_on_station"])
    st.loss = facts.loss_map()
    for s, status in b.get("station_status", {}).items():
        if status == "DOWN":
            st.loss[(s, st.day)] = max(st.loss.get((s, st.day), 0), M.cap[s])
        elif status == "DEGRADED" and (s, st.day) not in st.loss:
            st.loss[(s, st.day)] = M.cap[s] // 2
    st.yields = [dict(station=y["station"], product=y.get("product"), scrap=y["scrap"], days=set(y["days"])) for y in facts.yields]
    st.ecns = [dict(product=e["product"], effective_day=e["effective_day"], remove=e["remove"], add=e["add"],
                    add_qty=e["add_qty"], add_station=e["add_station"]) for e in facts.ecns]
    st.holds = [dict(material=h["material"], qty=h["qty"], day=h["day"]) for h in facts.holds if h["day"] >= st.day]
    return st
