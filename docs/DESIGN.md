# Kenari planning system: design document

## 1. Users and their jobs

| User | What they need | Where they get it |
| --- | --- | --- |
| Production planner (main user) | A plan for today that they trust, the reason for every change, and only the decisions that need a person | Planner screen: decisions, what changed, job queue, production line, materials |
| Purchasing | What to buy today, from whom, and which deliveries are really late | Materials panel, expedite approvals |
| Supervisor / manager (viewer) | Status at a glance, which orders will be late and why | Same screen, read-only role |
| Maintenance, QA, sales, engineering | Nothing new: they keep writing messages as today | Messages are read for them |

## 2. Daily flow

```
 messages (WhatsApp / email / MES)        order book, stock, POs (structured)
            │                                         │
            ▼                                         │
 ┌───────────────────────┐                            │
 │ 1. Screen             │  injection or odd text ──► held back, shown to planner
 │ 2. Extract facts      │  language model + rules, side by side
 │ 3. Validate + flag    │  hard limits, confidence, disagreement
 └──────────┬────────────┘                            │
            ▼                                         ▼
     fact store (persists) ──────────────► digital twin of the factory
                                                      │
                                     ┌────────────────┴────────────────┐
                                     │ 4. Optimiser (rollouts to day 25)│
                                     │   purchases, expedites, policy,  │
                                     │   overtime                       │
                                     └────────────────┬────────────────┘
                                                      ▼
                         5. Validate plan → 6. Explain + approval flags → 7. Planner screen
                                                      │
                               planner approves / rejects / submits (or autopilot submits)
                                                      ▼
                                              POST /plan to the simulator
```

Triggers: a new day (`day_started`), an injected event (`event_injected`), a planner pressing "Re-plan now", or a change seen by polling when the event stream is down. Triggers that arrive close together are coalesced into one re-plan.

## 3. Architecture

| Module | Job |
| --- | --- |
| `kenari/master.py` | Master data from `GET /master`, BOM with ECNs applied by day |
| `kenari/parser_rules.py` | Deterministic parser for all message types (English + Malay words), explicit assumptions for vague text |
| `kenari/parser_llm.py` | Language-model extractor: strict JSON contract, prompt version, cached system prompt, retries with the validation error fed back, tracing |
| `kenari/understand.py` | Screen → extract → reconcile (LLM vs rules) → validate → flag |
| `kenari/guard.py` | Injection screening, fact limits, plan validation |
| `kenari/facts.py` | Fact store kept across days; builds the twin state; applies supplier delays to the right POs |
| `kenari/twin.py` | Our model of the factory rules (verified to match the simulator exactly, see tests) |
| `kenari/policy.py` | Dispatching: priority rule, look-ahead, changeover grouping, overtime trigger, scrap-aware start quantities |
| `kenari/mrp.py`, `forecast.py` | Time-phased requirements, real arrival dates, history-based demand forecast and supplier slip |
| `kenari/optimizer.py` | Rollout optimiser: purchases, expedite selection, policy choice, overtime tuning |
| `kenari/explain.py` | Plain-language explanation, order risks with cause, approval flags |
| `kenari/planner.py` | Orchestrates one plan; builds the four views; keeps every snapshot (before/after, audit) |
| `kenari/service.py` | Simulator client, event listener, job queue, fallback plan, approvals, submission timing |
| `kenari/web.py` + `static/` | Planner screen and API with login, roles, CSRF header, security headers |

### How the optimiser decides

1. **Requirements.** Simulate the factory to the last day with a reference policy, *ignoring* material limits. That gives when each material is consumed (time-phased need). Add a forecast of orders not received yet (history: units per product per day, ramped in over the average order lead time of about 8 days).
2. **Normal purchases.** Project stock day by day with the *real* arrival dates (announced delays applied to the affected POs) plus a safety buffer from supplier history. Buy from the fastest reliable option when projected stock drops below a safety level within the delivery window. Quantities cover open orders, forecast and a buffer, rounded to MOQ and order multiple.
3. **Policy choice.** Each candidate policy (priority rule × look-ahead × changeover grouping × overtime trigger, 54 combinations) is simulated in the twin to the last day. Future days in a rollout also buy with a simple reorder rule, and open overseas POs are assumed 3 days later than promised (history p80 slip). The cheapest policy wins.
4. **Expedites.** Start from "air-freight every gap that a normal order cannot cover in time", then remove one expedite at a time whenever removing it does not raise projected cost. Then try smaller quantities. This backward elimination matters: SM900 needs both IC-WIFI and DISPLAY, so expediting either one alone shows no benefit. Planners can force an expedite by rejecting an "unresolved shortage" flag.
5. **Overtime.** For each station, try 0, 60 and 120 minutes today and keep any change that lowers projected cost.
6. **Plan.** Runs follow the simulator's own limits exactly (WIP from the previous station, capacity after setup, material, 115% start cap), so what we send is what runs. Extra "top-up" runs at the end of each station only use capacity left over if a breakdown turns out shorter than feared.

### What we learned while building it (and why the design looks like this)

* With unlimited material the scheduler is almost perfect: late penalties are RM 250 on practice1 and RM 300 on practice2. **The score is decided by material**, especially the overseas-only parts (IC-WIFI, IC-WIFI2, DISPLAY) when supplier delays pile up. So most of the effort went into purchasing and expedite logic, not sequencing.
* Purchase price is **not** part of the score (only expedite premium and holding are). The optimiser therefore prefers the 3-day local supplier. In a real factory we would add price to the objective; `mrp.plan_purchases` is the one place to change.
* POs arriving on day *d* arrive *after* the day-*d* briefing but before production. The planner counts them as available for today's runs.

## 4. AI versus code: the split and why

| Task | Done by | Why |
| --- | --- | --- |
| Reading free-text messages | Language model **and** rule parser, reconciled | Text is varied and mixed-language. The model generalises; the rules are fast, free, deterministic and still work when the model is down. Disagreement is itself a useful signal for a human. |
| Deciding what is a planning fact vs. an instruction | Code (injection screen) first, then the model (flags "suspicious") | Messages are untrusted. Code cannot be talked out of its rules. |
| Production sequencing, overtime, purchases, expedites | Code (twin + rollout optimiser) | Needs exact arithmetic over 25 days and 60+ orders. It must be reproducible, auditable and fast (0.2–0.6 s). A language model would be slower, costlier and not verifiable. |
| Forecast of future demand and supplier slip | Code (statistics on `history/`) | Small, structured data: averages and quantiles are enough and are explainable. |
| Explanations | Code templates filled with optimiser numbers | Every sentence traces to a number, so there is nothing to hallucinate. An optional model pass could rephrase but may not add facts. |
| Approval decisions | People | Spending money (expedites, overtime above guideline), accepting uncertain facts and suspicious messages stay with a person. |

## 5. Human approval

The system flags; people decide. Flags appear in "Decisions for you":

| Flag | When | Effect of "Reject" |
| --- | --- | --- |
| Expedite | A single expedite premium above RM 2,000 | That expedite is removed from the plan |
| Expedite budget | Total premium today above RM 5,000 | All expedites removed |
| Overtime | More than 240 minutes of overtime in total today | Overtime removed |
| Unresolved shortage | A material runs out within 10 days, no purchase can arrive in time, and the optimiser judged expediting not worth it | The material is force-expedited on the next re-plan |
| Rush order late | A rush order is projected late | Recorded; tell the customer |
| Check message | Message held back as suspicious, or a low-confidence / disputed reading | Recorded; the reading stays conservative |
| Purchase value / plan check | Value above limit, validation dropped a line | Recorded |

Modes: **supervised** (the planner presses "Submit plan") and **autopilot** (submit automatically, flags stay visible for review). In the simulator's auto-clock mode only one plan per day is accepted, so autopilot keeps re-planning on new messages and submits late in the day (at about 80% of the simulated day).

## 6. Planner screen (section 4b)

One page, so a planner never hunts through tabs. The top bar always shows day, cost so far, projected cost, change versus the compared plan, orders at risk, re-plan time and the Submit button.

| Element | Why a planner needs it |
| --- | --- |
| **Plan / compared with** selectors | Before/after of any re-plan: projected cost delta, struck-through old values on orders and stations |
| **Decisions for you** (copper) | The only things that need a person, with the original message quoted when it was held back |
| **What changed** | New, rush and changed orders, messages (breakdowns, ECNs, delays, holds) and decisions since the compared plan, as plain sentences |
| **Why this plan** | The explanation: effect of each change, risks with cause, each expedite and overtime with its money reason |
| **Job queue** | Orders by rush/due date, progress bars per station (only the stations that product uses), projected finish versus due, cause when late (material name or bottleneck), what runs today |
| **Production line** | S1→S6 in routing order: up/reduced/down, capacity today versus planned load with overtime hatched, the next 7 days of capacity as bars, return-to-service day and the message it came from |
| **Materials** | Stock, POs with *real* arrival (promised day struck through when a delay message moved it), need for the next 10 days, projected stock (red below zero), what we decided to buy (expedites highlighted), which orders use it, holds and ECNs |

The screen updates live through server-sent events: a toast and a highlight appear when a new plan arrives.

## 7. Replan speed

Target: **under 2 seconds** from a message arriving to a new plan on screen with rules-only parsing, and **under 15 seconds** with the language model (its timeout is 12 s, then the rules are used). Measured: average 0.16–0.28 s and maximum 0.56 s per full re-plan on the practice and generated scenarios (see `docs/EVALUATION.md`). A demo injection showed 0.44 s.
