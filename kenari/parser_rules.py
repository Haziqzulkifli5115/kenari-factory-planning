import math
import re

STATION_WORDS = {
    "S1": [r"\bs1\b", r"\bsmt\b", r"print(er)?", r"pick[- ]?and[- ]?place", r"placement", r"stencil", r"feeder", r"mounter"],
    "S2": [r"\bs2\b", r"reflow", r"\boven\b", r"\baoi\b"],
    "S3": [r"\bs3\b", r"manual insertion", r"\binsertion\b", r"\btht\b", r"through[- ]hole"],
    "S4": [r"\bs4\b", r"wave( solder)?", r"solder pot"],
    "S5": [r"\bs5\b", r"\btest(er|ing)?\b", r"\bict\b", r"\bfct\b"],
    "S6": [r"\bs6\b", r"final assembly", r"\bpack(ing)?\b", r"\bassembly line\b"],
}
SUPPLIER_WORDS = {"PACIFIC-ASIA": [r"pacific[ -]?asia", r"\boverseas\b"], "KLTRADE": [r"\bkl ?trade\b", r"\blocal distributor\b"]}
NUM_WORDS = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
             "satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5, "half": 0.5, "setengah": 0.5}
VAGUE = [r"\babout\b", r"\baround\b", r"\b~", r"\bmaybe\b", r"\bthinks?\b", r"\bestimate", r"\bmight\b", r"\bprobably\b", r"\bwaiting for\b",
         r"\bkot\b", r"\blebih kurang\b", r"\bmungkin\b", r"\broughly\b", r"\bwill update\b", r"\bnot sure\b", r"\bunclear\b"]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _num(tok):
    tok = tok.lower()
    if tok in NUM_WORDS:
        return NUM_WORDS[tok]
    try:
        return float(tok)
    except ValueError:
        return None


class RuleParser:
    version = "rules-1.3"

    def __init__(self, M):
        self.M = M
        cal = {}
        for d, label in M.calendar.items():
            m = re.search(r"(\d{1,2}) (\w{3})", label)
            if m:
                cal[(int(m.group(1)), MONTHS.get(m.group(2).lower()[:3]))] = d
        self.cal = cal
        self.materials = sorted(M.unit_cost, key=len, reverse=True)

    def stations(self, t):
        found = []
        for s, pats in STATION_WORDS.items():
            if any(re.search(p, t, re.I) for p in pats):
                found.append(s)
        return found

    def supplier(self, t):
        for s, pats in SUPPLIER_WORDS.items():
            if any(re.search(p, t, re.I) for p in pats):
                return s
        return None

    def products(self, t):
        return [p for p in self.M.ct if re.search(r"\b" + p + r"\b", t, re.I)]

    def mats(self, t):
        out, rest = [], t
        for m in self.materials:
            if re.search(r"(?<![\w-])" + re.escape(m) + r"(?![\w-])", rest, re.I):
                out.append(m)
                rest = re.sub(r"(?<![\w-])" + re.escape(m) + r"(?![\w-])", " ", rest, flags=re.I)
        return sorted(out, key=lambda m: t.upper().find(m))

    def days(self, t, today):
        out = [int(x) for x in re.findall(r"\bday\s*(\d{1,2})\b", t, re.I)]
        out += [int(x) for x in re.findall(r"\bday\s*\d{1,2}\s*[-–]\s*(\d{1,2})\b", t, re.I)]
        out += [int(x) for x in re.findall(r"\bd(\d{1,2})\b", t, re.I)]
        for dd, mon in re.findall(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*", t, re.I):
            d = self.cal.get((int(dd), MONTHS[mon.lower()[:3]]))
            if d:
                out.append(d)
        return out

    def window(self, t, today):
        m = re.search(r"\bday\s*(\d{1,2})\s*(?:[-–]|to|until|sampai|hingga)\s*(?:day\s*)?(\d{1,2})\b", t, re.I)
        if m:
            return int(m.group(1)), int(m.group(2))
        m = re.search(r"day\s*(\d{1,2})\b.{0,40}?\bto\b.{0,8}?day\s*(\d{1,2})\b", t, re.I)
        if m:
            return int(m.group(1)), int(m.group(2))
        m = re.search(r"\b(?:from|after|starting|mulai|dari)\s+day\s*(\d{1,2})", t, re.I)
        if m:
            return int(m.group(1)), 999
        ds = self.days(t, today)
        if len(ds) >= 2:
            return min(ds), max(ds)
        if len(ds) == 1:
            return ds[0], ds[0]
        if re.search(r"\b(all|every|everything|semua)\b", t, re.I):
            return today, 999
        return None

    def duration_days(self, t):
        m = re.search(r"\(?\s*(\d+(?:\.\d+)?)\s*working days?\s*\)?", t, re.I)
        if m:
            return float(m.group(1))
        m = re.search(r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|a|an|half|satu|dua|tiga|empat|lima)\s*(?:\+\s*)?(?:working\s+|full\s+)?(days?|hari|shifts?|weeks?|minggu)\b", t, re.I)
        if m:
            n = _num(m.group(1)) or 1
            unit = m.group(2).lower()
            if unit.startswith(("week", "minggu")):
                return n * 5
            if unit.startswith("shift"):
                return n * 0.5
            return n
        if re.search(r"\bhalf[- ]?day\b|\bsetengah hari\b", t, re.I):
            return 0.5
        if re.search(r"today and tomorrow|hari ini dan besok", t, re.I):
            return 2
        if re.search(r"\b(back|ok|fixed|up|running)\b.{0,15}\btomorrow\b|\bbesok\b", t, re.I):
            return 1
        if re.search(r"\b(rest of (the )?day|today only|this shift)\b", t, re.I):
            return 1
        return None

    def hours(self, t):
        m = re.search(r"(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight)\s*(?:hours?|hrs?|jam)\b", t, re.I)
        return _num(m.group(1)) if m else None

    def vague(self, t):
        return any(re.search(p, t, re.I) for p in VAGUE)

    def parse(self, msg, today, last_day):
        t = msg["text"]
        low = t.lower()
        facts = []
        if re.search(r"\becn\b|\breplace\b.*\bwith\b|\bnow needs?\b|\bswitch(ed)? to\b|\binstead of\b|\bganti\b", low):
            f = self._ecn(t, today)
            if f:
                facts.append(f)
        if not facts and re.search(r"quarantin|failed inspection|on hold|\bhold\b|reject(ed)? lot|\bqa\b.*\b(fail|reject)", low):
            f = self._hold(t, today)
            if f:
                facts.append(f)
        if not facts and re.search(r"yield|scrap|reject rate|first pass", low):
            f = self._yield(t, today)
            if f:
                facts.append(f)
        if not facts and self.supplier(t) and re.search(r"delay|late|slip|push(ed)?|postpone|congest|hold|lewat|tertunda|omission|reschedul|\+\s*\d+\s*(working\s*)?days?|strike|typhoon|customs", low):
            f = self._delay(t, today)
            if f:
                facts.append(f)
        if not facts and self.stations(t) and re.search(r"down|broke|fault|fail|stop|offline|weak|half|capacity|lost|repair|maintenance|rosak|jammed|jam\b|error|alarm|leak|crack|slow|\d+\s*%|running at|trip|damaged", low):
            f = self._breakdown(t, today)
            if f:
                facts.append(f)
        if not facts and re.search(r"\bO\d{4}\b", t):
            facts.append(dict(kind="order_info", orders=re.findall(r"\bO\d{4}\b", t), rush=bool(re.search(r"urgent|rush|priority high|line down|angry", low)),
                              confidence=0.9, assumptions=["order book is updated automatically; message kept for context"]))
        for f in facts:
            f["src"] = msg.get("id")
            f["parser"] = self.version
        return facts

    def _breakdown(self, t, today):
        sts = self.stations(t)
        s = sts[0]
        cap = self.M.cap[s]
        low = t.lower()
        assumptions = []
        past = re.search(r"\byesterday\b|\bsemalam\b|\blast night\b", low) and re.search(r"\bfixed\b|\bnow ok\b|back (up|to normal)|resolved|running norma|\bnormal now\b|dah ok|sudah ok|\bok now\b|\brepaired\b", low)
        if past:
            return dict(kind="breakdown", station=s, losses={}, est_days=0, confidence=0.9,
                        assumptions=["loss was in the past and already fixed: no capacity removed for today or later"], past_only=True)
        frac = 1.0
        if re.search(r"half|50 ?%|separuh", low):
            frac = 0.5
        m = re.search(r"(\d{1,3})\s*%\s*(capacity|speed|output)", low)
        if m:
            frac = 1 - int(m.group(1)) / 100.0
        m = re.search(r"(?:running|at|only)\s*(?:at\s*)?(\d{1,3})\s*%", low)
        if m:
            frac = 1 - int(m.group(1)) / 100.0
        if re.search(r"weak|slow|degraded|reduced", low) and frac == 1.0:
            frac = 0.5; assumptions.append("'weak/slow' read as half capacity")
        start = today
        ds = [d for d in self.days(t, today) if d >= today]
        m = re.search(r"\b(?:from|starting|mulai|on)\s+day\s*(\d{1,2})", t, re.I)
        if m:
            start = int(m.group(1))
        dur = self.duration_days(t)
        hrs = self.hours(t)
        losses = {}
        if dur is None and hrs is not None:
            losses[start] = min(cap, int(hrs * 60 * frac))
            assumptions.append(f"{hrs:g} hours lost on {self.M.day_label(start)}")
        else:
            if dur is None:
                if len(ds) >= 2:
                    dur = max(ds) - start + 1
                else:
                    dur = 1; assumptions.append("no duration given: assumed rest of today only, flagged for confirmation")
            full = int(math.floor(dur)); rest = dur - full
            for i in range(full):
                losses[start + i] = int(cap * frac)
            if rest > 0:
                losses[start + full] = int(cap * frac * rest)
            if self.vague(t) and dur >= 1:
                extra = start + int(math.ceil(dur))
                losses[extra] = max(losses.get(extra, 0), int(cap * frac * 0.5))
                assumptions.append(f"estimate is uncertain: added half a day of buffer on {self.M.day_label(extra)}")
        conf = 0.85 if not self.vague(t) else 0.65
        if len(sts) > 1:
            conf -= 0.2; assumptions.append(f"several stations mentioned ({', '.join(sts)}); used {s}")
        return dict(kind="breakdown", station=s, losses=losses, est_days=dur, fraction=frac, confidence=round(conf, 2), assumptions=assumptions)

    def _delay(self, t, today):
        sup = self.supplier(t)
        w = self.window(t, today)
        assumptions = []
        if not w:
            w = (today, 999); assumptions.append("no arrival window given: applied to all open orders from this supplier")
        d = None
        m = re.search(r"\+\s*(\d+)\s*(?:working\s*)?days?", t, re.I)
        if m:
            d = int(m.group(1))
        if d is None:
            m = re.search(r"\((\d+)\s*working days?\)", t, re.I)
            if m:
                d = int(m.group(1))
        if d is None:
            m = re.search(r"(?:delay(?:ed)?|push(?:ed)?|slip|late|postponed?|tertunda|lewat)\D{0,25}?(\d+|one|two|three|four|five|a)\s*(?:more\s*)?(working\s*)?(days?|weeks?|hari|minggu)", t, re.I)
            if m:
                n = _num(m.group(1)) or 1
                d = int(n * 5) if m.group(3).lower().startswith(("week", "minggu")) else int(n)
        if d is None:
            dur = self.duration_days(t.replace(f"Day {w[0]}", "").replace(f"Day {w[1]}", ""))
            if dur:
                d = int(math.ceil(dur))
        if d is None:
            d = 3; assumptions.append("delay length not stated: assumed 3 working days, flagged")
        if self.vague(t):
            assumptions.append("supplier gave an approximate delay; planner uses it as stated plus the history buffer")
        conf = 0.85 if "flagged" not in " ".join(assumptions) else 0.5
        return dict(kind="supplier_delay", supplier=sup, arr_from=w[0], arr_to=w[1], delay_days=d, confidence=conf, assumptions=assumptions)

    def _ecn(self, t, today):
        prods = self.products(t)
        if not prods:
            return None
        p = prods[0]
        mats = self.mats(t)
        eff = None
        m = re.search(r"(?:effective|from|starting|mulai|berkuat ?kuasa)\D{0,20}day\s*(\d{1,2})", t, re.I)
        if m:
            eff = int(m.group(1))
        ds = self.days(t, today)
        if eff is None and ds:
            eff = ds[0]
        assumptions = []
        if eff is None:
            eff = today + 1; assumptions.append("no effective day: assumed tomorrow, flagged")
        bom = {l[0]: l for l in self.M.base_bom[p]}
        qm = re.search(r"(\d+(?:\.\d+)?)\s*(?:x|pcs|units?)?\s*(?:x\s*)?([A-Z][A-Z0-9]+-[A-Z0-9]+)\s+per unit", t)
        qm2 = re.search(r"needs?\s+(\d+(?:\.\d+)?)\s*x?\s*([A-Z][A-Z0-9]*-[A-Z0-9]+)", t)
        if (qm or qm2) and len(set(mats)) <= 1:
            g = qm or qm2
            mat = g.group(2).upper(); q = float(g.group(1))
            q = int(q) if q.is_integer() else q
            st = bom[mat][2] if mat in bom else self.M.route[p][0]
            return dict(kind="bom_change", product=p, effective_day=eff, remove=mat, add=mat, add_qty=q, add_station=st,
                        confidence=0.85, assumptions=assumptions + [f"{mat} quantity per {p} becomes {q}"])
        if len(mats) >= 2:
            if re.search(r"instead of", t, re.I):
                new, old = mats[0], mats[1]
            else:
                old, new = mats[0], mats[1]
                m2 = re.search(r"replace\s+([A-Z0-9-]+)\s+with\s+([A-Z0-9-]+)", t, re.I)
                if m2:
                    old, new = m2.group(1).upper(), m2.group(2).upper()
            if old not in bom and new in bom:
                old, new = new, old
            st = bom[old][2] if old in bom else self.M.route[p][0]
            q = bom[old][1] if old in bom else 1
            return dict(kind="bom_change", product=p, effective_day=eff, remove=old, add=new, add_qty=q, add_station=st,
                        confidence=0.85 if old in bom else 0.5, assumptions=assumptions)
        if len(mats) == 1:
            new = mats[0]
            fam = new.split("-")[0]
            olds = [m for m in bom if m.split("-")[0] == fam and m != new]
            if olds:
                old = olds[0]
                return dict(kind="bom_change", product=p, effective_day=eff, remove=old, add=new, add_qty=bom[old][1], add_station=bom[old][2],
                            confidence=0.7, assumptions=assumptions + [f"replaces {old} (same part family) with {new}"])
        return None

    def _hold(self, t, today):
        mats = self.mats(t)
        if not mats:
            return None
        m = re.search(r"(\d[\d,]*)\s*(?:pcs|pieces|units|unit|biji)", t, re.I)
        qty = int(m.group(1).replace(",", "")) if m else None
        assumptions = []
        if qty is None:
            qty = 10 ** 6; assumptions.append("quantity not given: whole stock of the material treated as on hold, flagged")
        ds = self.days(t, today)
        day = ds[0] if ds else today
        return dict(kind="quality_hold", material=mats[0], qty=qty, day=day, confidence=0.9 if m else 0.5, assumptions=assumptions)

    def _yield(self, t, today):
        sts = self.stations(t)
        prods = self.products(t)
        low = t.lower()
        scrap = None
        m = re.search(r"yield\D{0,30}?(\d{1,3}(?:\.\d+)?)\s*%", low)
        if m:
            scrap = 1 - float(m.group(1)) / 100
        m = re.search(r"(?:scrap|reject(?: rate)?)\D{0,25}?(\d{1,2}(?:\.\d+)?)\s*%", low)
        if m:
            scrap = float(m.group(1)) / 100
        assumptions = []
        if scrap is None:
            scrap = 0.05; assumptions.append("scrap level not given: assumed 5%, flagged")
        w = self.window(t, today)
        if w and w[1] != 999:
            days = list(range(w[0], w[1] + 1))
        else:
            dur = self.duration_days(t) or 3
            days = list(range(today, today + int(math.ceil(dur))))
            assumptions.append(f"no explicit days: assumed {self.M.day_label(days[0])} to {self.M.day_label(days[-1])}")
        st = sts[0] if sts else "S5"
        if not sts:
            assumptions.append("station not named: assumed test (S5)")
        prod = None if re.search(r"all (boards|products|units)|semua", low) or not prods else prods[0]
        return dict(kind="yield_drop", station=st, product=prod, scrap=round(scrap, 4), days=days,
                    confidence=0.85 if not assumptions else 0.6, assumptions=assumptions)
