# Burn Rate Monitor

Reads budget, spending, headcount and cash data (Excel for now), works out burn rate and runway,
and alerts the right people when spending is off track, with a plain-language explanation of why.

## Quick start (no accounts or keys needed)
```bash
pip install -r requirements.txt
python src/main.py generate-data        # creates sample Excel data with known problems injected
python src/main.py run --dry-run        # shows the alert it would send; sends and saves nothing
python src/main.py run --as-of 2025-10 --dry-run   # check an earlier month
python evals/run_evals.py               # measure how well it works
python -m pytest -q                     # 25 tests
```
Without `CLAUDE_KEY` the explanation comes from a built-in template. With it, `claude -p` writes the explanation
(see "Reasoning layer" below).

## What it checks
| Check | Alert when |
|---|---|
| Department spend vs budget | 10% over = watch, 25% over = critical |
| Cash runway (cash / average net burn of last 3 months) | under 12 months = watch, under 6 = critical |
| Also reported | headcount cost and share of spend, month-over-month change, projected year-end spend, new hires per department |

All thresholds live in `config.yaml`.

## How it is built
See [docs/workflow.md](docs/workflow.md) for the diagram. In short: **code decides, the LLM explains.**
Metrics and severity are plain pandas and fixed rules. The LLM only writes the "why" and "what next", sees only
aggregates (never names or salaries), and everything it writes is checked before it is sent.

```
src/connectors/   where data comes from (excel, csv, or your own)
src/agents/       ingest, analyst (LLM), guardrail, notifier
src/metrics.py    burn, runway, variance        src/rules.py   severity
src/notifiers.py  stdout, file, slack, webhook, email (or your own)
src/hooks.py      on_alert / on_run_complete / on_error
evals/ tests/     how we know it works
```

## Your data
Excel workbook with four sheets (or four CSVs in a folder with `type: csv`):

| Sheet | Columns |
|---|---|
| Budget, Actuals | month, department, category (`headcount`/`vendors`/`other`), amount |
| Headcount | employee_id, department, role, start_date, end_date, monthly_cost |
| Cash | month, cash_balance, revenue |

Point `connector.path` in `config.yaml` at your file. If something is wrong, the first run lists every problem at once.

## Turn on alerts
Edit `notifiers` in `config.yaml` and set the secret as an environment variable (see `.env.example`):
```yaml
notifiers:
  - type: stdout
  - type: slack
    url_env: SLACK_WEBHOOK_URL
```
`python src/main.py run` sends for real. The same alert is never sent twice, and at most `max_per_day` go out.
To make a human approve critical alerts: set `approval.critical_requires_approval: true`, then run `python src/main.py approve`.

## Reasoning layer (`claude -p`)
Set `CLAUDE_KEY` and make sure the `claude` CLI is installed. The monitor passes the key to the CLI as
`CLAUDE_CODE_OAUTH_TOKEN` (see `llm.env_map` in `config.yaml`; change the mapping if your setup differs).
If the CLI is missing, the key is unset, the call fails, or the answer fails the guardrail twice, the template is used and the run still succeeds.

## Connect your own systems
- **Data source:** subclass `Connector` (`src/connectors/base.py`), then `connector: {type: "my_pkg.my_module:MyConnector"}`.
- **Alert channel:** subclass `Notifier` (`src/notifiers.py`), then `- type: "my_pkg.my_module:MyNotifier"`.
- **React to events:** `hooks: {on_alert: ["my_pkg.my_module:my_function"]}`; the function receives a dict.

## Deploy
- **Docker:** `docker build -t burn-monitor .` then
  `docker run --rm -e CLAUDE_KEY -e SLACK_WEBHOOK_URL -v $(pwd)/data:/app/data:ro -v monitor-state:/app/state burn-monitor`
  (add `--build-arg WITH_CLAUDE=1` to include the claude CLI).
- **Schedule:** `.github/workflows/schedule.yml` runs it every weekday morning; add `CLAUDE_KEY` and `SLACK_WEBHOOK_URL` as repository secrets.

## How we measure it (`python evals/run_evals.py`)
| Metric | What it tells you |
|---|---|
| Detection precision / recall | Do alerts match the anomalies injected in the data? |
| Numeric accuracy | Do the engine's numbers match an independent recomputation? |
| Guardrail tests | Are invented numbers, personal data and bad structure blocked, while honest rounding passes? |
| Fallback tests | If the LLM is down, lying or returns garbage, does the run still succeed? |
| Cost and latency | Seconds per run, LLM calls per run |
| `--live` (needs `claude`) | Does the real LLM pass the guardrail, and how fast? |

**Be aware of the limits.** The data is synthetic and its cash level was calibrated so the runway story plays out,
so precision 1.00 / recall 1.00 shows that the plumbing and guardrails work, not how well the thresholds suit your
company. The number check confirms every figure in the text exists in the computed metrics; it cannot prove a figure
is attached to the right metric. Run it on your own history and tune `config.yaml` before relying on it.

## What was and was not tested with the real `claude` CLI
- **Tested:** the failure path against the real CLI (bad token -> 2 attempts -> template used -> run still succeeds, about 7 s worst case),
  and the success path with mock LLM outputs (faithful, lying, malformed, personal data).
- **Not tested:** a successful answer from a live model passing the guardrail. My account had no API credit.
  If your key needs a different environment variable, change `llm.env_map` in `config.yaml`.

## Not done / next steps
Real connectors (QuickBooks, Google Sheets), per-department thresholds, seasonality-aware budgets, multi-currency,
and a test of the Docker image and the scheduled workflow (written but not executed in this repo's CI).
