import csv
import math
import os
from collections import defaultdict


class History:
    def __init__(self, folder):
        self.orders = list(csv.DictReader(open(os.path.join(folder, "orders_history.csv"))))
        self.supplier = list(csv.DictReader(open(os.path.join(folder, "supplier_history.csv"))))
        self.maint = list(csv.DictReader(open(os.path.join(folder, "maintenance_history.csv"))))
        days = {int(r["order_day"]) for r in self.orders}
        self.span = max(1, max(days) - min(days) + 1)
        units = defaultdict(float)
        for r in self.orders:
            units[r["product"]] += int(r["qty"])
        self.units_per_day = {p: u / self.span for p, u in units.items()}
        self.avg_lead = sum(int(r["requested_lead_days"]) for r in self.orders) / len(self.orders)
        self.rush_share = sum(r["rush"] == "Y" for r in self.orders) / len(self.orders)
        slips = defaultdict(list)
        for r in self.supplier:
            slips[r["supplier"]].append(int(r["actual_lead_days"]) - int(r["promised_lead_days"]))
        self.slip = {}
        for s, v in slips.items():
            v = sorted(v)
            self.slip[s] = dict(n=len(v), late_share=sum(x > 0 for x in v) / len(v), mean=sum(v) / len(v),
                                p80=v[min(len(v) - 1, int(0.8 * len(v)))], max=max(v))
        dt = defaultdict(float)
        for r in self.maint:
            dt[r["station"]] += float(r["downtime_hours"])
        self.downtime_hours_per_day = {s: h / 60 for s, h in dt.items()}

    def arrival_buffer(self, quantile="p80"):
        return {s: int(v[quantile]) for s, v in self.slip.items()}

    def material_forecast(self, M, st, weight=1.0):
        d = st.day
        rate = defaultdict(float)
        for p, u in self.units_per_day.items():
            for m, q, _ in M.bom(p, d + 7, st.ecns):
                rate[m] += u * q
        out = {}
        for m, r in rate.items():
            out[m] = {t: weight * r * min(1.0, (t - d) / max(1.0, self.avg_lead)) for t in range(d + 1, st.last_day + 1)}
        return out
