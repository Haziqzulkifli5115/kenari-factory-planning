import itertools
import time

from . import mrp
from .policy import make_plan
from .twin import step

DEFAULT_GRID = dict(rule=["atc", "edd", "slack"], L=[4, 7, 30], group=[0, 2], ot_k=[-1, 1, 3])
DEFAULT_CFG = dict(arrival_buffer=None, rollout_buffer={"PACIFIC-ASIA": 3, "KLTRADE": 0}, cover_local=8, cover_overseas=20, safety_days=2.0, beyond_days=0,
                   exp_cover=2, forecast_weight=1.0, time_budget_s=8.0, horizon_cap=25, allow_expedite=True)


def rollout(M, st, th, today_purchases=None, today_plan=None, horizon=None, keep=False, record_shortages=False):
    s = st.copy()
    if record_shortages:
        s.shortages = []
    end = min(st.last_day, horizon or st.last_day)
    trace = []
    while s.day <= end:
        if s.day == st.day:
            plan = dict(today_plan) if today_plan else make_plan(M, s, th)[0]
            plan["purchases"] = list(today_purchases or [])
        else:
            plan = make_plan(M, s, th)[0]
            plan["purchases"] = mrp.reorder_rule(M, s)
        step(M, s, plan)
        if keep:
            trace.append(dict(day=s.day - 1, late=s.cost["late_penalty"]))
    return s.total(), s, trace


def consumption_profile(M, st, th):
    s = st.copy()
    cons = {}
    while s.day <= st.last_day:
        plan = make_plan(M, s, th, ignore_material=True)[0]
        step(M, s, plan, ignore_material=True, consumption=cons)
    return cons


def optimise(M, st, hist, delay_facts, cfg=None, grid=None, log=None, force_expedite=()):
    cfg = dict(DEFAULT_CFG, **(cfg or {}))
    grid = grid or DEFAULT_GRID
    t0 = time.time()
    if cfg["arrival_buffer"] is None:
        cfg["arrival_buffer"] = hist.arrival_buffer() if hist else {}
    horizon = min(st.last_day, st.day + cfg["horizon_cap"])
    rb = {}
    if isinstance(cfg["rollout_buffer"], dict):
        rb = dict(cfg["rollout_buffer"])
    elif hist and cfg["rollout_buffer"] == "mean":
        rb = {k: int(round(v["mean"] + 0.49)) for k, v in hist.slip.items()}
    elif hist and cfg["rollout_buffer"] == "p80":
        rb = hist.arrival_buffer()
    real_st = st
    st = st.copy()
    for p in st.pos:
        p["arrival"] = p["arrival"] + rb.get(p["supplier"], 0)
    thetas = [dict(zip(grid, v)) for v in itertools.product(*grid.values())]
    base_th = dict(rule="atc", L=7, group=0, ot_k=1)
    cons = consumption_profile(M, real_st, base_th)
    fc = hist.material_forecast(M, real_st, cfg["forecast_weight"]) if hist else {}
    buys, proj, buy_notes = mrp.plan_purchases(M, real_st, cons, fc, cfg, delay_facts)
    scored = []
    for th in thetas:
        c, _, _ = rollout(M, st, th, buys, horizon=horizon)
        scored.append((c, th))
        if time.time() - t0 > cfg["time_budget_s"] * 0.6:
            break
    scored.sort(key=lambda x: x[0])
    best_cost, best_th = scored[0]
    exp_notes = []
    st_after = st.copy()
    for b in buys:
        st_after.pos.append(dict(id="new", material=b["material"], supplier=b["supplier"], qty=b["qty"],
                                 arrival=st.day + M.option(b["material"], b["supplier"])["lead_days"]))
    proj2 = mrp.projected_position(M, st_after, cons, {}, {}, st.last_day)
    cands = mrp.expedite_candidates(M, st_after, proj2, cfg, delay_facts) if cfg["allow_expedite"] else []
    strip = lambda c: {k: c[k] for k in ("material", "supplier", "qty", "expedite")}

    def scaled(group, f):
        out = []
        for x in group:
            q = M.round_qty(x["material"], x["supplier"], x["qty"] * f)
            o = M.option(x["material"], x["supplier"])
            out.append(dict(x, qty=q, premium=round(q * M.unit_cost[x["material"]] * o["price_factor"] * (M.exp_factor - 1), 2)))
        return out

    def best_scale(group, base_cost):
        best = (None, base_cost)
        for f in (1.0, 0.67, 0.5, 0.34, 0.2):
            g = scaled(group, f)
            if best[0] is not None and all(a["qty"] == b["qty"] for a, b in zip(g, best[0])):
                continue
            c, _, _ = rollout(M, st, best_th, buys + [strip(x) for x in chosen + g], horizon=horizon)
            if c < best[1] - 1:
                best = (g, c)
            if time.time() - t0 > cfg["time_budget_s"]:
                break
        return best
    per_mat = {}
    for x in cands:
        if x["material"] not in per_mat or x["qty"] < per_mat[x["material"]]["qty"]:
            per_mat[x["material"]] = x
    chosen = sorted(per_mat.values(), key=lambda x: -x["premium"])
    no_exp_cost = best_cost
    if chosen:
        c_all, _, _ = rollout(M, st, best_th, buys + [strip(x) for x in chosen], horizon=horizon)
        cur = c_all
        for x in list(chosen):
            if time.time() - t0 > cfg["time_budget_s"]:
                break
            trial = [y for y in chosen if y is not x]
            c2, _, _ = rollout(M, st, best_th, buys + [strip(y) for y in trial], horizon=horizon)
            x.update(cost_without=round(c2, 2), cost_with=round(cur, 2))
            if c2 <= cur:
                chosen, cur = trial, c2
        for x in list(chosen):
            if time.time() - t0 > cfg["time_budget_s"]:
                break
            for f in (0.67, 0.5, 0.34):
                q = M.round_qty(x["material"], x["supplier"], x["qty"] * f)
                if q >= x["qty"]:
                    continue
                y = dict(x, qty=q)
                trial = [y if z is x else z for z in chosen]
                c2, _, _ = rollout(M, st, best_th, buys + [strip(z) for z in trial], horizon=horizon)
                if c2 < cur:
                    o = M.option(x["material"], x["supplier"])
                    x.update(qty=q, premium=round(q * M.unit_cost[x["material"]] * o["price_factor"] * (M.exp_factor - 1), 2))
                    cur = c2
                else:
                    break
        if cur < no_exp_cost - 1:
            best_cost = cur
        else:
            chosen = []
    for m in force_expedite:
        if not any(x["material"] == m for x in chosen):
            pool = [x for x in cands if x["material"] == m]
            if pool:
                x = max(pool, key=lambda x: x["qty"]); x["forced"] = True
                chosen.append(x)
                best_cost, _, _ = rollout(M, st, best_th, buys + [strip(y) for y in chosen], horizon=horizon)
    for cand in cands:
        cand["accepted"] = cand in chosen
        exp_notes.append(cand)
    buys = buys + [strip(x) for x in chosen]
    plan, rank = make_plan(M, st, best_th)
    ot = dict(plan["overtime"])
    for s in M.stations:
        if time.time() - t0 > cfg["time_budget_s"]:
            break
        for v in (0, 60, 120):
            if v == ot.get(s, 0):
                continue
            trial = dict(ot); trial[s] = v
            tp, _ = make_plan(M, st, best_th, ot=trial)
            tp["overtime"] = {k: x for k, x in trial.items() if x}
            c, _, _ = rollout(M, st, best_th, buys, today_plan=tp, horizon=horizon)
            if c < best_cost - 1:
                best_cost, ot = c, {k: x for k, x in trial.items() if x}
    final, rank = make_plan(M, st, best_th, ot=ot, fill=True)
    final["overtime"] = {k: v for k, v in ot.items() if v}
    final["purchases"] = buys
    end_cost, end_state, trace = rollout(M, st, best_th, buys, today_plan=make_plan(M, st, best_th, ot=ot)[0] | {"overtime": final["overtime"]},
                                         keep=True, record_shortages=True)
    return dict(plan=final, theta=best_th, projected_cost=round(end_cost, 2), candidates=[(round(c, 2), th) for c, th in scored[:5]],
                buy_notes=buy_notes, expedite=exp_notes, projection=proj, consumption=cons, forecast=fc, rank=rank, end_state=end_state,
                shortages=end_state.shortages or [], trace=trace, seconds=round(time.time() - t0, 2), n_rollouts=len(scored),
                eval_state=st)
