# Burn Rate Monitor: summary (DRAFT, rewrite in your own words)

## 1. The business problem
Finance wants to know early when spending is off track: departments over budget, hiring ahead of plan, and
shrinking cash runway. Today that means someone opening Excel each month. This monitor reads the same Excel
data, works out burn, headcount cost and runway, and alerts people with a short explanation of why.

## 2. The workflow: code decides, the LLM explains
Excel -> ingest agent -> metrics engine -> rules -> analyst agent (`claude -p`) -> guardrail -> notifier agent -> audit log.

- **Ingest agent (action):** reads the four tables through a read-only connector and checks them. It reports all
  data problems at once (missing columns, negative amounts, duplicates, unknown categories).
- **Metrics engine and rules (deterministic):** gross and net burn, runway (cash / average net burn of the last 3
  months), department variance, headcount cost and share, projected year-end spend. Fixed thresholds set severity
  (department 10% over = watch, 25% = critical; runway under 12 months = watch, under 6 = critical).
  I kept arithmetic and severity out of the LLM on purpose: they must be correct and repeatable.
- **Analyst agent (reasoning):** `claude -p` receives only aggregated numbers and returns JSON: why it happened and
  what to do next. It cannot create, change or hide an alert.
- **Guardrail:** every number in the LLM text must match a computed metric (1% tolerance); no personal data; valid
  structure; scopes must be real findings. One retry with the rejection reasons, then a template explanation.
- **Notifier agent (action):** dedupes, rate-limits (default 5 a day), optionally holds critical alerts for human
  approval, and sends to every configured channel. A broken channel is skipped, never fatal.

## 3. Connecting to other systems securely
- Connectors are read-only. Excel, CSV and a stub for your own source (`package.module:Class` in `config.yaml`).
- Channels: stdout, file, Slack, generic webhook, email, or your own `Notifier` class.
- Hooks: `on_alert`, `on_run_complete`, `on_error` call your function; an exception in a hook is reported, not raised.
- Secrets only from environment variables (`.env.example`); none in config, logs or the image.
- Deploy: Dockerfile (non-root, optional claude CLI) and a scheduled GitHub Action with cached state for dedupe.
- Every real run appends to `state/audit.jsonl` (input fingerprint, severity, explanation source, delivery result).

## 4. Guardrails (what can go wrong, and what stops it)
| Risk | Control |
|---|---|
| LLM invents a number | Every number checked against computed metrics; rejected, retried, then template |
| Personal data leaks | Only aggregates are built into the prompt; code rejects employee fields; output scanned for IDs and emails |
| LLM down, slow, or returns garbage | 90 s timeout, one retry, template fallback; the run always completes |
| Same alert every morning | Dedupe key per month and findings; daily rate limit |
| Alert sent by mistake | `--dry-run` writes and sends nothing; optional approval for critical alerts |
| Bad input data | Ingest lists every problem and refuses to compute |

## 5. Evaluation
Run `python evals/run_evals.py` (offline, no key). On 22 months of synthetic data with 8 injected anomalies:
| Metric | Result |
|---|---|
| Detection precision / recall | 1.00 / 1.00 (8 true positives, 0 false positives, 0 missed) |
| Numeric accuracy vs independent recomputation | 66 values, max difference 0.0 |
| Bad LLM outputs blocked | 6 of 6 (invented number, employee ID, email, unknown scope, missing field, wrong type) |
| Honest rounding ("about 4.9 months", "0.5M") | passes |
| Fallback when LLM is down / lying / garbage | run succeeds with template in all three |
| Cost | about 0.01 s per run without the LLM; at most 2 LLM calls per run |
Plus 25 unit and integration tests.

## 6. Limits I want to be upfront about
- The data is synthetic and I calibrated the cash level so the runway story plays out, so 1.00 precision and recall
  show the plumbing and guardrails work. They say nothing about how well these thresholds fit a real company.
- The number check proves a figure exists in the metrics, not that it is attached to the right metric.
- I could not run a successful live `claude -p` call (my account had no credit). I verified the failure path against
  the real CLI (two attempts, then template, about 7 s) and the success path with mock outputs. This is the untested part.
- The rules are simple thresholds: no seasonality, per-department tuning or forecasting.
- The Docker image and the GitHub Action are written but not executed.

## 7. Next steps
Real connectors (QuickBooks, Google Sheets), per-department thresholds, seasonality-aware budgets, a live LLM
evaluation (`--live`) with a real key, tuning thresholds on real history.
