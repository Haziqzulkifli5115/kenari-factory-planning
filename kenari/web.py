import argparse
import hmac
import json
import os
import queue
import secrets
import time

from flask import Flask, Response, jsonify, redirect, request, send_from_directory, session

from .service import Service

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")


def load_users():
    raw = os.getenv("KENARI_USERS", "").strip()
    users = {}
    if raw:
        for item in raw.split(","):
            name, role, tok = item.strip().split(":", 2)
            users[tok] = dict(name=name, role=role)
    else:
        for name, role in (("planner", "planner"), ("viewer", "viewer")):
            tok = secrets.token_urlsafe(16)
            users[tok] = dict(name=name, role=role)
            print(f"[kenari] generated {role} token: {tok}")
    return users


def create_app(svc, users):
    app = Flask(__name__, static_folder=None)
    app.secret_key = os.getenv("KENARI_SECRET") or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict", MAX_CONTENT_LENGTH=64 * 1024)
    rate = {}

    def user():
        u = session.get("user")
        return u if u and u.get("exp", 0) > time.time() else None

    def need(role=None):
        u = user()
        if not u:
            return None, (jsonify(error="login required"), 401)
        if role and u["role"] != role:
            return None, (jsonify(error="planner role required"), 403)
        if request.method == "POST" and request.headers.get("X-Kenari") != "1":
            return None, (jsonify(error="missing CSRF header"), 403)
        return u, None

    def limited(key, per_s):
        now = time.time()
        if now - rate.get(key, 0) < per_s:
            return True
        rate[key] = now
        return False

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["X-Frame-Options"] = "DENY"
        return r

    @app.get("/")
    def index():
        if not user():
            return redirect("/login")
        return send_from_directory(STATIC, "index.html")

    @app.get("/favicon.ico")
    def favicon():
        return Response(status=204)

    @app.get("/login")
    def login_page():
        return send_from_directory(STATIC, "login.html")

    @app.get("/static/<path:p>")
    def static_files(p):
        return send_from_directory(STATIC, p)

    @app.post("/api/login")
    def login():
        tok = (request.get_json(silent=True) or {}).get("token", "")
        ip = request.remote_addr or "?"
        if limited("login:" + ip, 1.0):
            return jsonify(error="too many attempts"), 429
        for t, u in users.items():
            if hmac.compare_digest(t, tok):
                session["user"] = dict(u, exp=time.time() + 12 * 3600)
                svc.trace(dict(type="login", user=u["name"], ip=ip))
                return jsonify(ok=True, user=u)
        svc.trace(dict(type="login_failed", ip=ip))
        return jsonify(error="invalid token"), 401

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, sim=svc.status["sim"], worker=svc.status["worker"])

    def summary(i, s):
        return dict(index=i, day=s["day"], reason=s["reason"], made_at=s["made_at"], ms=s["ms"], projected=s["projected_cost"],
                    submitted=s.get("submitted", False), late=sum(1 for r in s["risks"] if r["at_risk"]),
                    pending=sum(1 for a in s["approvals"] if a["status"] == "pending"))

    @app.get("/api/state")
    def state():
        u, err = need()
        if err:
            return err
        P = svc.planner
        snaps = P.snapshots if P else []
        ms = svc.metrics["plan_ms"]
        return jsonify(user=dict(name=u["name"], role=u["role"]), mode=svc.mode, status=svc.status,
                       products=(P.M.products if P else []), stations=({s: P.M.station_name[s] for s in P.M.stations} if P else {}),
                       metrics=dict(plans=svc.metrics["plans"], fallbacks=svc.metrics["fallbacks"], submit_ok=svc.metrics["submit_ok"],
                                    submit_fail=svc.metrics["submit_fail"], avg_ms=round(sum(ms) / len(ms)) if ms else None, max_ms=max(ms) if ms else None,
                                    llm=(P.U.llm.usage if P and P.U.llm else None), llm_enabled=bool(P and P.U.llm and P.U.llm.available)),
                       snapshots=[summary(i, s) for i, s in enumerate(snaps)], events=(P.events[-150:] if P else []),
                       latest=(len(snaps) - 1 if snaps else None))

    @app.get("/api/snapshot/<int:i>")
    def snapshot(i):
        u, err = need()
        if err:
            return err
        snaps = svc.planner.snapshots
        if not (0 <= i < len(snaps)):
            return jsonify(error="no such snapshot"), 404
        s = {k: v for k, v in snaps[i].items() if k not in ("briefing_orders",)}
        return Response(json.dumps(dict(s, index=i), default=list), mimetype="application/json")

    @app.get("/api/messages")
    def messages():
        u, err = need()
        if err:
            return err
        P = svc.planner
        return Response(json.dumps(list(reversed(P.facts.messages if P else []))[:300], default=list), mimetype="application/json")

    @app.post("/api/replan")
    def replan():
        u, err = need("planner")
        if err:
            return err
        if limited("replan:" + u["name"], 3.0):
            return jsonify(error="re-plan already requested a moment ago"), 429
        svc.trigger(f"re-plan requested by {u['name']}")
        return jsonify(ok=True)

    @app.post("/api/approve")
    def approve():
        u, err = need("planner")
        if err:
            return err
        b = request.get_json(silent=True) or {}
        if b.get("decision") not in ("approved", "rejected"):
            return jsonify(error="decision must be approved or rejected"), 400
        return jsonify(svc.apply_decision(int(b.get("index", -1)), str(b.get("id", ""))[:40], b["decision"], u["name"]))

    @app.post("/api/submit")
    def submit():
        u, err = need("planner")
        if err:
            return err
        i = int((request.get_json(silent=True) or {}).get("index", -1))
        snaps = svc.planner.snapshots
        if not (0 <= i < len(snaps)):
            return jsonify(error="no such plan"), 404
        return jsonify(svc.submit(snaps[i], u["name"]))

    @app.post("/api/inject")
    def inject():
        u, err = need("planner")
        if err:
            return err
        if os.getenv("KENARI_ALLOW_INJECT", "1") != "1":
            return jsonify(error="disabled"), 403
        e = request.get_json(silent=True) or {}
        if e.get("type") not in ("new_order", "change_order", "breakdown", "supplier_delay", "bom_change", "yield_drop", "quality_hold"):
            return jsonify(error="unsupported event type"), 400
        r = svc.sim.call("/inject", e)
        svc.trace(dict(type="inject", user=u["name"], event=e, result=r))
        return jsonify(r)

    @app.get("/api/stream")
    def stream():
        u, err = need()
        if err:
            return err
        q = queue.Queue(maxsize=100)
        svc.listeners.append(q)

        def gen():
            try:
                yield "event: hello\ndata: {}\n\n"
                while True:
                    try:
                        yield q.get(timeout=15)
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                if q in svc.listeners:
                    svc.listeners.remove(q)
        return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", default=os.getenv("SIM_URL", "http://localhost:8090"))
    ap.add_argument("--port", type=int, default=int(os.getenv("KENARI_PORT", "8095")))
    ap.add_argument("--host", default=os.getenv("KENARI_HOST", "127.0.0.1"))
    ap.add_argument("--mode", default=os.getenv("KENARI_MODE", "supervised"), choices=["supervised", "autopilot"])
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    root = os.path.dirname(HERE)
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    svc = Service(args.sim, os.path.join(root, "history"), mode=args.mode, use_llm=not args.no_llm,
                  trace_path=os.path.join(root, "logs", "trace.jsonl"))
    svc.start()
    app = create_app(svc, load_users())
    print(f"[kenari] planner screen on http://{args.host}:{args.port}  (simulator {args.sim}, mode {args.mode})")
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()
