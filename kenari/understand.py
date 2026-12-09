import time

from .guard import injection_score, validate_fact
from .parser_llm import LLMParser
from .parser_rules import RuleParser


def _key(f):
    k = f["kind"]
    if k == "breakdown":
        return (k, f["station"])
    if k == "supplier_delay":
        return (k, f["supplier"])
    if k == "bom_change":
        return (k, f["product"], f["remove"])
    if k == "quality_hold":
        return (k, f["material"])
    if k == "yield_drop":
        return (k, f["station"], f.get("product"))
    return (k,)


def _more_conservative(a, b):
    k = a["kind"]
    if k == "breakdown":
        return a if sum(a["losses"].values()) >= sum(b["losses"].values()) else b
    if k == "supplier_delay":
        u = dict(a if a["delay_days"] >= b["delay_days"] else b)
        u.update(arr_from=min(a["arr_from"], b["arr_from"]), arr_to=max(a["arr_to"], b["arr_to"]), delay_days=max(a["delay_days"], b["delay_days"]))
        return u
    if k == "quality_hold":
        return a if a["qty"] >= b["qty"] else b
    if k == "yield_drop":
        return a if a["scrap"] * len(a["days"]) >= b["scrap"] * len(b["days"]) else b
    if k == "bom_change":
        return a if a["effective_day"] <= b["effective_day"] else b
    return a


def _agree(a, b):
    k = a["kind"]
    if k == "breakdown":
        return abs(sum(a["losses"].values()) - sum(b["losses"].values())) <= 240
    if k == "supplier_delay":
        return a["delay_days"] == b["delay_days"] and a["arr_from"] == b["arr_from"]
    if k == "bom_change":
        return (a["add"], a["add_qty"], a["effective_day"]) == (b["add"], b["add_qty"], b["effective_day"])
    if k == "quality_hold":
        return a["qty"] == b["qty"]
    if k == "yield_drop":
        return abs(a["scrap"] - b["scrap"]) < 0.015 and a["days"] == b["days"]
    return True


class Understander:
    def __init__(self, M, tracer=None, use_llm=True):
        self.M = M
        self.rules = RuleParser(M)
        self.llm = LLMParser(M, tracer) if use_llm else None
        self.tracer = tracer

    def process(self, msg, today, last_day):
        t0 = time.time()
        out = dict(msg=msg, facts=[], flags=[], quarantined=False, method="rules")
        score, hits = injection_score(msg.get("text", ""))
        if score > 0:
            out.update(quarantined=True, method="guard")
            out["flags"].append(dict(level="human", reason="message contains instruction-like or suspicious text; not used for planning until a planner reviews it",
                                     detail=hits[:3]))
            out["ms"] = int(1000 * (time.time() - t0))
            return out
        validate = lambda f: validate_fact(f, self.M, today, last_day)
        rule_facts = self.rules.parse(msg, today, last_day)
        llm_facts = None
        if self.llm and self.llm.available:
            llm_facts, info = self.llm.parse(msg, today, last_day, validate)
            if llm_facts is None:
                out["flags"].append(dict(level="info", reason=f"language model unavailable ({info.get('error')}); rule parser used"))
        facts = rule_facts
        if llm_facts is not None:
            if any(f.get("kind") == "suspicious" for f in llm_facts):
                reason = "; ".join(f.get("reason", "") for f in llm_facts if f.get("kind") == "suspicious")
                out["flags"].append(dict(level="human", reason=f"language model thinks this message may be an instruction attempt ({reason}); "
                                         "only the rule parser's reading is used - please check", detail=[msg.get("text", "")[:200]]))
                llm_facts = None
                out["method"] = "rules (llm-suspicious)"
        if llm_facts is not None:
            merged, rk = [], {_key(f): f for f in rule_facts}
            for f in llm_facts:
                r = rk.pop(_key(f), None)
                if r is None:
                    f["confidence"] = min(f.get("confidence", 0.7), 0.7)
                    merged.append(f)
                elif _agree(f, r):
                    f["confidence"] = max(f.get("confidence", 0.8), r.get("confidence", 0.8), 0.9)
                    merged.append(f)
                else:
                    c = dict(_more_conservative(f, r))
                    c["confidence"] = 0.5
                    c.setdefault("assumptions", []).append("language model and rule parser disagree; kept the more cautious reading")
                    merged.append(c)
            for r in rk.values():
                r["confidence"] = min(r.get("confidence", 0.7), 0.6)
                merged.append(r)
            facts, out["method"] = merged, "llm+rules"
        for f in facts:
            errs = validate(f)
            if errs:
                out["flags"].append(dict(level="human", reason=f"extracted {f['kind']} rejected by validation: {'; '.join(errs)}"))
                continue
            out["facts"].append(f)
            if f.get("confidence", 1) < 0.7 or any("flagged" in a for a in f.get("assumptions", [])):
                out["flags"].append(dict(level="human", reason=f"uncertain {f['kind']} reading (confidence {f.get('confidence')}); please confirm",
                                         detail=f.get("assumptions")))
        if not facts and not out["flags"]:
            out["flags"].append(dict(level="info", reason="no planning fact found in this message"))
        out["ms"] = int(1000 * (time.time() - t0))
        return out
