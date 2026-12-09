import math


class Master:
    def __init__(self, m):
        self.raw = m
        self.stations = sorted(m["stations"])
        self.cap = {s: m["stations"][s]["capacity_min_per_day"] for s in self.stations}
        self.setup = {s: m["stations"][s]["setup_min"] for s in self.stations}
        self.station_name = {s: m["stations"][s]["name"] for s in self.stations}
        self.ot_max = m["overtime"]["max_min_per_station_per_day"]
        self.ot_cost = m["overtime"]["cost_per_min"]
        self.products = sorted(m["products"])
        self.route = {p: sorted(m["products"][p]["routing_min_per_unit"]) for p in self.products}
        self.ct = {p: dict(m["products"][p]["routing_min_per_unit"]) for p in self.products}
        self.base_bom = {p: [(l["material"], l["qty"], l["station"]) for l in m["products"][p]["bom"]] for p in self.products}
        self.product_name = {p: m["products"][p]["name"] for p in self.products}
        self.materials = sorted(m["materials"])
        self.unit_cost = {k: v["unit_cost"] for k, v in m["materials"].items()}
        self.material_name = {k: v["name"] for k, v in m["materials"].items()}
        self.options = {k: [dict(o) for o in v["supplier_options"]] for k, v in m["materials"].items()}
        self.suppliers = dict(m["suppliers"])
        self.exp_lead = m["expedite"]["lead_days"]
        self.exp_factor = m["expedite"]["price_factor"]
        self.hold_rate = m["costs"]["holding_rate_per_day"]
        self.calendar = {int(k): v for k, v in (m.get("calendar") or {}).items()}

    def bom(self, product, day, ecns):
        lines = [list(x) for x in self.base_bom[product]]
        for e in sorted(ecns, key=lambda x: x["effective_day"]):
            if e["product"] == product and day >= e["effective_day"]:
                lines = [l for l in lines if l[0] != e["remove"]]
                lines.append([e["add"], e["add_qty"], e["add_station"]])
        return [tuple(l) for l in lines]

    def round_qty(self, material, supplier, qty):
        o = self.option(material, supplier)
        q = max(int(math.ceil(qty)), o["moq"])
        return int(math.ceil(q / o["order_multiple"]) * o["order_multiple"])

    def option(self, material, supplier):
        for o in self.options.get(material, []):
            if o["supplier"] == supplier:
                return o
        return None

    def day_label(self, d):
        return f"Day {d} ({self.calendar[d]})" if d in self.calendar else f"Day {d}"
