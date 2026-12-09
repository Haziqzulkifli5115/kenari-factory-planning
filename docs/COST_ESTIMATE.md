# Cost estimate per run (language model)

Only message reading uses a language model. Scheduling, purchasing and explanations are code, so they cost CPU only (one re-plan takes 0.2–0.6 s on one core).

## Measured (9 Dec 2026, GPT-6 Luna, prompt extract-v4)

61 calls on 76 test messages (duplicates hit the cache and injections never reach the model): 152,178 input tokens and 10,754 output tokens, so about **2,500 in / 180 out per call**. At USD 0.10 / 0.50 per million tokens that is **USD 0.00034 per message** (USD 0.021 for the whole test). Latency was 2.7 s on average and 5.9 s at most, with 0 failures and 0 retries. GPT-6 Luna has the same list price as Claude Haiku 5.5, so the table below holds for either model.

## Prices used (Anthropic list prices, USD per million tokens, checked Dec 2026)

| Model | Input | Output | Cache read | Cache write (5 min) |
| --- | --- | --- | --- | --- |
| Claude Haiku 5.5 (default, prompts ≤100K tokens) | 0.10 | 0.50 | 0.01 | 0.125 |
| Claude Sonnet 5.5 (if more accuracy is needed) | 2.00 | 10.00 | 0.10 | – |

Our prompts are about 2,000 tokens, far below Haiku's 100K price step.

## Tokens per message

| Part | Tokens | Note |
| --- | --- | --- |
| System prompt + reference data | ≈1,700 (measured total input ≈2,500 per call with GPT-6 Luna's tokenizer) | Same on every call; cached on Anthropic, automatic prefix caching on OpenAI |
| Message + today | ≈120–180 | |
| Output (JSON facts) | ≈150–250 | |
| Retries | +10% of calls | Only when validation rejects an answer |

Messages usually arrive hours apart, so the estimate assumes **no cache hits** (worst case). If they come in bursts, the cached part costs 10× less.

Cost per message with Haiku 5.5: 1,850 × 0.10/1M + 220 × 0.50/1M = **USD 0.0003**.

## Per day, per 25-day scenario, per month

| Volume | Calls | Haiku 5.5 | Sonnet 5.5 |
| --- | --- | --- | --- |
| Practice day (≈0.7 free-text messages) | ≈0.8 | USD 0.0002 | USD 0.005 |
| One 25-day scenario (14–19 messages + retries) | ≈20 | **USD 0.006** | USD 0.12 |
| Production day (assumed 8 messages, 10% retries) | ≈9 | USD 0.003 | USD 0.06 |
| Production month (22 working days, one factory) | ≈195 | **USD 0.06** | USD 1.20 |
| Optional: model rewrites each explanation (≈5 plans/day, 2.5K in / 400 out) | +110/month | +USD 0.05 | +USD 1.00 |

At an assumed RM 4.4 per USD (update with the day's rate), that is less than RM 1 per factory per month on Haiku, and about RM 5–10 on Sonnet. Hosting (a small VM running the simulator client, solver and screen) will cost far more than the model.

## How to measure the real numbers

Each LLM call writes `input_tokens` and `output_tokens` to `logs/trace.jsonl`, and the totals appear in `/api/state` (`metrics.llm`). Run one scenario with `USE_LLM=1 LLM_API_KEY=... python eval/run_eval.py scenarios/practice1.json --no-baseline`, then sum the trace lines.
