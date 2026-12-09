import copy
import json
from concurrent.futures import ThreadPoolExecutor
import os
import time

from .explain import describe_fact, explain, order_risks
from .facts import FactStore, build_state
from .forecast import History
from .guard import validate_plan
from .master import Master
from .optimizer import optimise
from .twin import capacity
from .understand import Understander


class Planner:
    def __init__(self, master_json, history_dir, cfg=None, use_llm=True, tracer=None, approval_limits=None):
        self.M = Master(master_json)
        self.hist = History(history_dir) if history_dir and os.path.isdir(history_dir) else None
        self.cfg = cfg or {}
        self.tracer = tracer or (lambda e: None)
        self.U = Understander(self.M, tracer=self.tracer, use_llm=use_llm)
        self.facts = FactStore()
        self.seen = set()
        self.snapshots = []
        self.events = []
        self.limits = approval_limits or {}
        self.decisions = {}
        self.force_expedite = set()
        self.store_path = None
        self.store_key = None

    def read_inbox(self, b):
        out = []
        new = []
        for msg in b.get("inbox", []):
            mid = msg.get("id") or f"{b['day']}:{hash(msg.get('text'))}"
            if mid in self.seen:
                continue
            self.seen.add(mid)
            new.append((mid, msg))
        if len(new) > 1:
            with ThreadPoolExecutor(max_workers=min(6, len(new))) as pool:
                results = list(pool.map(lambda x: self.U.process(x[1], b["day"], b["last_day"]), new))
        else:
            results = [self.U.process(m, b["day"], b["last_day"]) for _, m in new]
        for (mid, msg), r in zip(new, results):
            for f in r["facts"]:
                self.facts.add(f, b)
            rec = dict(day=b["day"], id=mid, sender=msg.get("from_") or msg.get("from"), channel=msg.get("channel"), text=msg.get("text"),
                       method=r["method"], quarantined=r["quarantined"], facts=r["facts"], flags=r["flags"], ms=r["ms"],
                       summary=[describe_fact(self.M, f) for f in r["facts"]])
            self.facts.messages.append(rec)
            self.events.append(dict(day=b["day"], t=time.time(), type="message", text=(rec["summary"] or [msg.get("text", "")[:120]])[0],
                                    detail=rec))
            self.tracer(dict(type="message", id=mid, method=r["method"], quarantined=r["quarantined"], n_facts=len(r["facts"]), ms=r["ms"]))
            out.append(rec)
        self.facts.seen = self.seen
        self.known_orders = getattr(self, "known_orders", set()) | {o["id"] for o in b["orders"]}
        if self.store_path:
            self.facts.meta = dict(day=b["day"], orders=sorted(self.known_orders))
            self.facts.save(self.store_path, self.store_key)
        return out

    def attach_store(self, path, b):
        self.store_path = path
        self.store_key = f"{self.M.calendar.get(1, '')}|{b['last_day']}"
        fs = FactStore.load(path, self.store_key)
        meta = getattr(fs, "meta", {}) or {}
        known, saved_day = set(meta.get("orders", [])), meta.get("day", 10 ** 6)
        old_orders = {o["id"] for o in b["orders"] if o.get("received_day", 0) <= saved_day}
        if fs.seen and saved_day <= b["day"] and old_orders <= known:
            self.facts, self.seen = fs, set(fs.seen)
            self.known_orders = known
            self.events.append(dict(day=b["day"], t=time.time(), type="message", text=f"Restored {len(fs.messages)} earlier messages and their facts after a restart"))

    def order_changes(self, b):
        if not self.snapshots:
            return []
        prev = {o["id"]: o for o in self.snapshots[-1]["briefing_orders"]}
        cur = {o["id"]: o for o in b["orders"]}
        ch = []
        for oid, o in cur.items():
            p = prev.get(oid)
            if not p:
                ch.append(dict(type="new_order", order=oid, text=f"New {'RUSH ' if o.get('rush') else ''}order {oid}: {o['qty']} x {o['product']} due Day {o['due']} ({o['penalty_per_day']}/day late)"))
            elif (p["qty"], p["due"]) != (o["qty"], o["due"]):
                ch.append(dict(type="changed_order", order=oid, text=f"Order {oid} changed: qty {p['qty']}->{o['qty']}, due Day {p['due']}->{o['due']}"))
        for oid in prev:
            if oid not in cur and self.snapshots[-1]["day"] == b["day"]:
                ch.append(dict(type="closed_order", order=oid, text=f"Order {oid} no longer open (cancelled)"))
        return ch

    def plan(self, b, reason="daily plan"):
        t0 = time.time()
        msgs = self.read_inbox(b)
        new_facts = [f for m in msgs for f in m["facts"]]
        ochanges = self.order_changes(b)
        for c in ochanges:
            self.events.append(dict(day=b["day"], t=time.time(), type=c["type"], text=c["text"]))
        st = build_state(self.M, b, self.facts)
        r = optimise(self.M, st, self.hist, self.facts.delays, self.cfg, force_expedite=sorted(self.force_expedite))
        r["risks"] = order_risks(self.M, st, r["end_state"], r["shortages"])
        plan = dict(day=b["day"], **r["plan"])
        clean, problems = validate_plan(plan, self.M, b, max_purchase_value=self.limits.get("hard_purchase_value", 250000))
        prev = self.snapshots[-1] if self.snapshots else None
        lines, approvals = explain(self.M, st, r, new_facts, prev if prev and prev["day"] == b["day"] else None, self.limits)
        for m in msgs:
            for fl in m["flags"]:
                if fl["level"] == "human":
                    approvals.append(dict(kind="message", text=f"Message {m['id']} from {m['sender']}: {fl['reason']}", msg=m["id"], quote=m["text"][:300]))
        for p in problems:
            approvals.append(dict(kind="validation", text=p))
        for i, a in enumerate(approvals):
            a["id"] = f"D{b['day']}-{len(self.snapshots)}-{i}"
            a["status"] = "pending"
        ms = int(1000 * (time.time() - t0))
        snap = dict(day=b["day"], date=self.M.calendar.get(b["day"], ""), last_day=b["last_day"], reason=reason, made_at=time.time(), ms=ms,
                    plan=clean, explanation=lines, approvals=approvals, risks=r["risks"], projected_cost=r["projected_cost"],
                    cost_so_far=b.get("cost_so_far"), theta=r["theta"], n_rollouts=r["n_rollouts"],
                    materials=self.material_view(st, r, clean), stations=self.station_view(st, b, clean),
                    messages=msgs, order_changes=ochanges, facts=self.facts.to_json(), briefing_orders=copy.deepcopy(b["orders"]),
                    expedite=[{k: v for k, v in e.items()} for e in r["expedite"]], trace=r["trace"])
        self.snapshots.append(snap)
        self.events.append(dict(day=b["day"], t=time.time(), type="plan", text=f"{reason}: plan ready in {ms} ms, projected cost RM {r['projected_cost']:,.0f}"))
        self.tracer(dict(type="plan", day=b["day"], reason=reason, ms=ms, projected=r["projected_cost"], theta=r["theta"],
                         runs=len(clean["runs"]), purchases=len(clean["purchases"]), approvals=len(approvals)))
        return snap

    def material_view(self, st, r, plan):
        M = self.M
        d = st.day
        horizon = min(st.last_day, d + 9)
        cons, fc, proj = r["consumption"], r["forecast"], r["projection"]
        used_by = {}
        for oid, o in st.orders.items():
            for m, q, s in M.bom(o["product"], d, st.ecns) + M.bom(o["product"], st.last_day, st.ecns):
                used_by.setdefault(m, set()).add(oid)
        buys = {}
        for p in plan["purchases"]:
            buys.setdefault(p["material"], []).append(p)
        rows = []
        for m in M.materials:
            pos = [dict(id=p["id"], qty=p["qty"], supplier=p["supplier"], promised=p.get("promised", p["arrival"]), expected=p["arrival"],
                        delayed=p["arrival"] - p.get("promised", p["arrival"])) for p in st.pos if p["material"] == m]
            need = {t: round(cons.get(m, {}).get(t, 0)) for t in range(d, horizon + 1)}
            fct = {t: round(fc.get(m, {}).get(t, 0)) for t in range(d, horizon + 1)}
            row = proj.get(m, {})
            level = {t: round(row.get(t, 0)) for t in range(d, horizon + 1) if t in row}
            short = next((t for t in sorted(level) if level[t] < 0), None)
            if not (need and any(need.values())) and not st.stock.get(m) and not pos and m not in buys:
                continue
            holds = [h for h in st.holds if h["material"] == m]
            rows.append(dict(material=m, name=M.material_name[m], stock=round(st.stock.get(m, 0), 2), on_order=pos, need=need, forecast=fct,
                             projected=level, first_shortage=short, buy=buys.get(m, []), holds=holds,
                             used_by=sorted(used_by.get(m, []))[:12], ecn=[e for e in st.ecns if m in (e["remove"], e["add"])]))
        rows.sort(key=lambda x: (x["first_shortage"] is None, x["first_shortage"] or 99, x["material"]))
        return rows

    def station_view(self, st, b, plan):
        M = self.M
        d = st.day
        out = []
        load = {s: 0.0 for s in M.stations}
        last = dict(st.last_prod)
        for rr in plan["runs"]:
            o = st.orders.get(rr["order"])
            if not o or rr.get("fill"):
                continue
            s = rr["station"]
            setup = 0 if last.get(s) == o["product"] else M.setup[s]
            load[s] += setup + rr["qty"] * M.ct[o["product"]][s]
            last[s] = o["product"]
        timeline = {s: [] for s in M.stations}
        last2 = dict(st.last_prod)
        clock = {s: 0.0 for s in M.stations}
        for rr in plan["runs"]:
            o = st.orders.get(rr["order"])
            if not o or rr.get("fill"):
                continue
            s = rr["station"]
            setup = 0 if last2.get(s) == o["product"] else M.setup[s]
            dur = rr["qty"] * M.ct[o["product"]][s]
            timeline[s].append(dict(order=rr["order"], product=o["product"], qty=rr["qty"], start=round(clock[s], 1), setup=setup,
                                    end=round(clock[s] + setup + dur, 1), rush=o.get("rush", False)))
            clock[s] += setup + dur
            last2[s] = o["product"]
        for s in M.stations:
            caps = {t: capacity(M, st, s, t) for t in range(d, min(st.last_day, d + 6) + 1)}
            lost_future = [t for t in caps if caps[t] < M.cap[s]]
            ret = None
            if lost_future:
                t = d
                while caps.get(t, M.cap[s]) < M.cap[s] and t <= st.last_day:
                    t += 1
                ret = t
            status = b.get("station_status", {}).get(s, "UP")
            if caps[d] == 0:
                status = "DOWN"
            elif caps[d] < M.cap[s] and status == "UP":
                status = "DEGRADED"
            src = [f for f in self.facts.breakdowns if f["station"] == s and any(int(k) >= d for k in f["losses"])]
            ot = plan["overtime"].get(s, 0)
            out.append(dict(station=s, name=M.station_name[s], status=status, capacity_today=caps[d], nominal=M.cap[s], overtime=ot,
                            planned_load=round(min(load[s], caps[d] + ot), 1), requested_load=round(load[s], 1),
                            utilisation=round(100 * load[s] / max(1, caps[d] + ot)), capacity_next=caps, return_day=ret,
                            last_product=st.last_prod.get(s), cause=[describe_fact(M, f) for f in src][:2],
                            runs=[rr for rr in plan["runs"] if rr["station"] == s], timeline=timeline[s],
                            setups=sum(1 for x in timeline[s] if x["setup"]), setup_min=sum(x["setup"] for x in timeline[s])))
        return out

    def export(self):
        return json.loads(json.dumps(dict(snapshots=self.snapshots, events=self.events, facts=self.facts.to_json()), default=list))
