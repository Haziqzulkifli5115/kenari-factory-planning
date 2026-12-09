# Security, load management and AI harness

## Security

**Access control.** Users and tokens come from `KENARI_USERS="name:role:token,..."` with roles `planner` (can re-plan, approve, submit, inject in practice) and `viewer` (read-only). With no users configured, random tokens are generated at start and printed once; there are no default passwords. Login compares tokens in constant time and is rate-limited per IP. Sessions are signed cookies (`KENARI_SECRET`), HttpOnly, SameSite=Strict, valid for 12 hours. Every state-changing call needs the planner role and an `X-Kenari: 1` header (CSRF guard). Logins, failed logins, decisions, submissions and injections are written to `logs/trace.jsonl`.

**Secrets.** The LLM key (`LLM_API_KEY`), session secret and user tokens are read only from the environment. They are never logged, never sent to the browser and never placed in prompts. `.env` is not part of the code.

**Prompt injection.** Messages are treated as untrusted data at every step:
1. A pattern screen (`guard.injection_score`) holds back messages with instruction-like text ("ignore previous instructions", "set overtime", "buy 50000", URLs, "skip approval", role-play) before any model sees them. They appear to the planner as "Held back" with the text quoted.
2. The model's system prompt states that the message is data, that it must not follow instructions in it, and that it should answer `{"kind":"suspicious"}` if asked to act. The message sits inside `<message>` tags, and closing tags in the text are escaped.
3. The model can only *extract facts* in a fixed schema. It has no tools, cannot reach the simulator, and its output is never executed.
4. Every fact is checked against hard limits (known stations/materials/suppliers, day ranges, minutes ≤ capacity, delay ≤ 20 days, scrap ≤ 50%, ECN station in routing). Anything outside them is dropped and flagged.
5. Orders come only from the structured order book. A message can never create, cancel or re-prioritise an order.
6. Actions come only from the optimiser, and the plan is validated again before sending.

Tested with 21 injection messages across the dev, holdout and generated sets: all held back, and none produced a fact or an action.

**Plan validation (every plan, every time).** `guard.validate_plan` checks the plan is for the current day, only open orders and stations in the product routing are used, quantities are between 1 and 115% of the order, overtime is 1–120 minutes on known stations, purchases use a valid supplier for the material, quantities are ≤ 20,000 and the total value is below a daily limit. Bad lines are dropped and reported, never silently "fixed". The service then sends a `dry_run=1` before the real submission.

**Browser.** The page loads no third-party code. Content-Security-Policy allows only scripts and connections to the same origin (`frame-ancestors 'none'`), plus `nosniff`, `no-referrer` and `X-Frame-Options: DENY`. All server text (messages especially) is HTML-escaped before display.

## Load management

* **One planning worker per factory, with a coalescing queue.** Ten events arriving within ~0.3 s produce one re-plan on the latest briefing, not ten. Planners only read finished snapshots, so 50 people watching add no solver load.
* **Caching.** Master data and history are loaded once. LLM results are cached by (prompt version, day, message text). The static part of the prompt (rules + reference data, about 1,700 tokens) is sent with `cache_control` so repeated calls are billed at the cache-read rate.
* **Timeouts.** Simulator calls use a 10 s timeout and 2 retries with back-off. LLM calls use a 12 s timeout and 2 retries. The optimiser has a time budget (8 s; it typically finishes in under 0.6 s).
* **Graceful fallback.** LLM down → rule parser (flagged as info). Optimiser error → deterministic earliest-due-date plan with a simple reorder rule, flagged "Fallback plan". Event stream down → poll the briefing every 3 s. Simulator unreachable → the screen shows "Simulator unreachable" and the last plan stays visible.
* **Rate limits.** Re-plan requests: one per 3 s per user. Logins: one attempt per second per IP. Request bodies are capped at 64 KB. SSE queues per browser are bounded (100 messages).
* **Scaling out.** Factories are independent, so run one service per factory (or per scenario) behind a reverse proxy. The solver is CPU-bound pure Python. Rollouts per re-plan are about 60–120, and each re-plan takes 0.2–0.6 s on one core.

## AI harness

| Concern | Implementation |
| --- | --- |
| Prompts | `parser_llm.SYSTEM_PROMPT` with `PROMPT_VERSION = "extract-v4"` (v3 → v4 history in EVALUATION.md); the version is stamped on every parsed fact and trace line |
| Structured output | Fixed JSON schema per fact type; JSON is extracted and parsed, then each fact goes through `guard.validate_fact` |
| Retries | Up to 2 retries; the validation error is fed back ("Your previous answer was rejected: ... Fix it.") |
| Guardrails | Injection pre-screen, "suspicious" output kind, hard fact limits, no tools, LLM vs rules reconciliation (disagreement → conservative reading + human flag) |
| Tracing | `logs/trace.jsonl`: each LLM call (model, prompt version, attempt, latency, tokens, validation problems, raw output truncated), each message (method, quarantined, facts, ms), each plan (reason, ms, projected cost, chosen policy), decisions, submissions, fallbacks |
| Model choice | Used: `gpt-6-luna` (OpenAI). Default without configuration: `claude-haiku-5-5`. Any Anthropic or OpenAI-compatible endpoint via `LLM_MODEL` (provider guessed from the name), `LLM_PROVIDER`, `LLM_BASE_URL` |
| Evaluation | `eval/parse_eval.py` (accuracy, hallucinations, flags, latency against ground truth); `USE_LLM=1` runs the same tests through the model |
| Temperature | 0 |

Measured with GPT-6 Luna (prompt `extract-v4`): 76/76 messages correct, 0 hallucinated facts, 0 failures, average 2.7 s per call. Details and prompt history are in `docs/EVALUATION.md`. The client learned at run time that this model rejects `temperature` and `max_tokens`, and drops them automatically.
