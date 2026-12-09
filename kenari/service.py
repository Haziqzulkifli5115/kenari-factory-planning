import json
import math
import os
import queue
import threading
import time
import traceback
import urllib.request

from .facts import build_state
from .guard import validate_plan
from .mrp import reorder_rule
from .planner import Planner
from .policy import make_plan

FALLBACK_THETA = dict(rule="edd", L=7, group=0, ot_k=-1)


class SimClient:
    def __init__(self, base, timeout=10, retries=2, token=None):
        self.base = base.rstrip("/")
        self.timeout, self.retries, self.token = timeout, retries, token

    def call(self, path, body=None, method=None):
        last = None
        for i in range(self.retries + 1):
            try:
                req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                             headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + self.token} if self.token else {})},
                                             method=method)
                return json.load(urllib.request.urlopen(req, timeout=self.timeout))
            except urllib.error.HTTPError as e:
                try:
                    return dict(error=json.load(e), status=e.code)
                except Exception:
                    last = e
            except Exception as e:
                last = e
                time.sleep(0.5 * (i + 1))
        raise ConnectionError(f"simulator not reachable: {last}")

    def stream(self):
        req = urllib.request.Request(self.base + "/events/stream")
        with urllib.request.urlopen(req, timeout=60) as r:
            ev = None
            for raw in r:
                line = raw.decode().rstrip("\n")
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    try:
                        yield ev, json.loads(line[5:])
                    except ValueError:
                        yield ev, {}


class Service:
    def __init__(self, sim_url, history_dir, mode="autopilot", use_llm=True, trace_path=None, cfg=None, limits=None):
        self.sim = SimClient(sim_url)
        self.history_dir = history_dir
        self.mode = mode
        self.use_llm = use_llm
        self.cfg = cfg or {}
        self.limits = limits or {}
        self.trace_path = trace_path
        self.q = queue.Queue()
        self.listeners = []
        self.lock = threading.RLock()
        self.status = dict(sim="unknown", last_error=None, submitted_day=None, worker="idle", clock=None)
        self.metrics = dict(plans=0, fallbacks=0, replans=0, submit_ok=0, submit_fail=0, plan_ms=[])
        self.planner = None
        self._init_planner()

    def trace(self, e):
        e = dict(e, ts=round(time.time(), 3))
        if self.trace_path:
            with open(self.trace_path, "a") as f:
                f.write(json.dumps(e, default=str) + "\n")

    def publish(self, event, data):
        msg = f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
        for q in list(self.listeners):
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    def _init_planner(self):
        try:
            m = self.sim.call("/master")
            self.planner = Planner(m, self.history_dir, cfg=self.cfg, use_llm=self.use_llm, tracer=self.trace, approval_limits=self.limits)
            self.status["sim"] = "connected"
        except Exception as ex:
            self.status.update(sim="unreachable", last_error=str(ex))

    def start(self):
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._listen, daemon=True).start()
        self.trigger("startup")

    def trigger(self, reason):
        self.q.put((time.time(), reason))

    def _listen(self):
        last_day, last_inbox = None, None
        while True:
            try:
                for ev, data in self.sim.stream():
                    if ev in ("day_started", "event_injected", "reset"):
                        if ev == "reset":
                            if self.trace_path:
                                try:
                                    os.remove(os.path.join(os.path.dirname(self.trace_path), "facts_store.json"))
                                except OSError:
                                    pass
                            self._init_planner()
                        self.trigger(f"{ev}" + (f" ({data.get('type')})" if ev == "event_injected" else ""))
                    if ev == "clock":
                        self.status["clock"] = data
                        self.publish("clock", data)
            except Exception:
                try:
                    b = self.sim.call("/briefing")
                    sig = (b["day"], len(b.get("inbox", [])))
                    if (last_day, last_inbox) != sig and last_day is not None:
                        self.trigger("poll: briefing changed")
                    last_day, last_inbox = sig
                    self.status["clock"] = b.get("clock")
                except Exception as ex:
                    self.status.update(sim="unreachable", last_error=str(ex))
                time.sleep(3)

    def _worker(self):
        while True:
            t, reason = self.q.get()
            reasons = [reason]
            time.sleep(0.3)
            while not self.q.empty():
                reasons.append(self.q.get()[1])
            try:
                self.status["worker"] = "planning"
                self.run_once(", ".join(dict.fromkeys(reasons)))
            except Exception as ex:
                self.status["last_error"] = f"{type(ex).__name__}: {ex}"
                self.trace(dict(type="worker_error", error=traceback.format_exc()[-2000:]))
            finally:
                self.status["worker"] = "idle"

    def run_once(self, reason):
        if self.planner is None:
            self._init_planner()
            if self.planner is None:
                return None
        b = self.sim.call("/briefing")
        self.status["sim"] = "connected"; self.status["clock"] = b.get("clock")
        if b.get("finished"):
            self.publish("finished", self.sim.call("/report"))
            return None
        with self.lock:
            t0 = time.time()
            if self.planner.store_path is None and self.trace_path:
                self.planner.attach_store(os.path.join(os.path.dirname(self.trace_path), "facts_store.json"), b)
            try:
                snap = self.planner.plan(b, reason=reason)
            except Exception as ex:
                snap = self.fallback(b, reason, ex)
            self.metrics["plans"] += 1
            self.metrics["replans"] += 1 if len([s for s in self.planner.snapshots if s["day"] == b["day"]]) > 1 else 0
            self.metrics["plan_ms"] = (self.metrics["plan_ms"] + [snap["ms"]])[-200:]
            snap["submitted"] = False
            snap["index"] = len(self.planner.snapshots) - 1
        self.publish("plan", dict(index=snap["index"], day=snap["day"], reason=reason, ms=snap["ms"], projected=snap["projected_cost"],
                                  approvals=sum(1 for a in snap["approvals"] if a["status"] == "pending")))
        if self.mode == "autopilot":
            self.maybe_submit(snap, b)
        return snap

    def fallback(self, b, reason, ex):
        self.metrics["fallbacks"] += 1
        self.trace(dict(type="fallback", error=f"{type(ex).__name__}: {ex}"))
        P = self.planner
        st = build_state(P.M, b, P.facts)
        plan, _ = make_plan(P.M, st, FALLBACK_THETA)
        plan["purchases"] = [dict(p, qty=int(math.ceil(p["qty"]))) for p in reorder_rule(P.M, st)]
        clean, problems = validate_plan(dict(day=b["day"], **plan), P.M, b)
        snap = dict(day=b["day"], date=P.M.calendar.get(b["day"], ""), last_day=b["last_day"], reason=reason + " [FALLBACK]", made_at=time.time(), ms=0,
                    plan=clean, explanation=[f"Optimiser failed ({type(ex).__name__}); a simple earliest-due-date plan was produced instead. Please review."],
                    approvals=[dict(id=f"F{b['day']}", kind="fallback", status="pending", text="Fallback plan in use - review before submitting.")],
                    risks=[], projected_cost=None, cost_so_far=b.get("cost_so_far"), theta=FALLBACK_THETA, n_rollouts=0, materials=[], stations=[],
                    messages=[], order_changes=[], facts=P.facts.to_json(), briefing_orders=b["orders"], expedite=[], trace=[])
        P.snapshots.append(snap)
        return snap

    def apply_decision(self, index, approval_id, decision, user):
        with self.lock:
            snap = self.planner.snapshots[index]
            a = next((x for x in snap["approvals"] if x["id"] == approval_id), None)
            if not a:
                return dict(error="unknown approval")
            if snap.get("submitted"):
                return dict(error="plan already submitted")
            a["status"], a["by"], a["at"] = decision, user, time.time()
            if decision == "rejected":
                if a["kind"] == "expedite":
                    snap["plan"]["purchases"] = [p for p in snap["plan"]["purchases"] if not (p["expedite"] and p["material"] == a.get("material"))]
                elif a["kind"] in ("overtime",):
                    snap["plan"]["overtime"] = {}
                elif a["kind"] == "shortage" and a.get("material"):
                    self.planner.force_expedite.add(a["material"])
                    threading.Timer(0.2, self.trigger, args=(f"planner asked to expedite {a['material']}",)).start()
                elif a["kind"] == "expedite_total":
                    snap["plan"]["purchases"] = [p for p in snap["plan"]["purchases"] if not p["expedite"]]
            self.planner.events.append(dict(day=snap["day"], t=time.time(), type="decision", text=f"{user} {decision}: {a['text'][:120]}"))
            self.trace(dict(type="decision", approval=approval_id, decision=decision, user=user))
        self.publish("decision", dict(index=index, id=approval_id, decision=decision))
        return dict(ok=True)

    def maybe_submit(self, snap, b=None, force=False, user="autopilot"):
        clock = (b or {}).get("clock") or self.status.get("clock") or {}
        if clock.get("mode") == "auto" and not force:
            left = clock.get("seconds_left_in_day")
            if left is not None and left > max(2.0, 0.25 * clock.get("day_seconds", 60)):
                threading.Timer(max(0.5, left - 0.2 * clock.get("day_seconds", 60)), self._deadline_submit, args=(snap["day"],)).start()
                return dict(deferred=True)
        return self.submit(snap, user)

    def _deadline_submit(self, day):
        with self.lock:
            snaps = [s for s in self.planner.snapshots if s["day"] == day]
            if snaps and not any(s.get("submitted") for s in snaps):
                self.submit(snaps[-1], "autopilot (deadline)")

    def submit(self, snap, user):
        with self.lock:
            b = self.sim.call("/briefing")
            if b["day"] != snap["day"]:
                return dict(error=f"plan is for day {snap['day']} but simulator is on day {b['day']}")
            clean, problems = validate_plan(snap["plan"], self.planner.M, b)
            dry = self.sim.call("/plan?dry_run=1", clean)
            if dry.get("error"):
                self.metrics["submit_fail"] += 1
                return dict(error=dry["error"])
            res = self.sim.call("/plan", clean)
            if res.get("error"):
                self.metrics["submit_fail"] += 1
                self.status["last_error"] = res["error"]
                return res
            snap["submitted"], snap["submitted_by"], snap["submit_result"] = True, user, {k: res.get(k) for k in ("day", "cost_so_far", "warnings", "accepted")}
            self.status["submitted_day"] = snap["day"]
            self.metrics["submit_ok"] += 1
            self.planner.events.append(dict(day=snap["day"], t=time.time(), type="submitted", text=f"Plan for {self.planner.M.day_label(snap['day'])} submitted by {user}"))
            self.trace(dict(type="submit", day=snap["day"], user=user, runs=len(clean["runs"]), purchases=len(clean["purchases"]), validation=problems))
        self.publish("submitted", dict(day=snap["day"], user=user))
        return dict(ok=True, result=snap["submit_result"])
