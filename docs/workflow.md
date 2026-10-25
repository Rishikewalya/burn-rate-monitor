# How the Burn Rate Monitor works

```mermaid
flowchart LR
    X[(Excel / CSV / your system)] --> C[Connector<br/>read-only]
    C --> I[Ingest agent<br/>validate data]
    I --> M[Metrics engine<br/>pandas, no LLM]
    M --> R[Rules<br/>decide severity]
    R --> A[Analyst agent<br/>claude -p explains WHY]
    A --> G{Guardrail<br/>numbers match? no personal data?}
    G -- pass --> N[Notifier agent]
    G -- fail twice / LLM down --> T[Template explanation] --> N
    N --> D{dedupe, rate limit,<br/>approval?}
    D --> S[Slack / email / webhook / file]
    N --> L[(audit log)]
    N -. hooks .-> H[your code]
```

## The idea in one paragraph
Code decides, the LLM explains. Spend, runway and variance are plain pandas. Fixed rules turn them into
"ok / watch / critical". Only then does the LLM write a short "why this happened and what to do",
using only aggregated numbers. A guardrail re-checks every number in that text against the real
metrics before anyone sees it. If anything about the LLM goes wrong, a template writes the explanation
instead, so the alert always goes out.

## The agents
| Agent | Job | Acts or reasons? |
|---|---|---|
| Ingest | Reads the data, checks it, lists every problem at once | Action |
| Metrics + rules | Burn, runway, variance, severity | Deterministic |
| Analyst | Explains the cause, suggests next steps (`claude -p`) | **Reasoning** |
| Guardrail | Blocks invented numbers, personal data, bad structure | Safety |
| Notifier | Dedupes, rate-limits, asks approval, sends | **Action** |

## What the LLM can and cannot do
- It sees only company and department totals. Employee names, IDs and salaries are never sent (code enforces this).
- It cannot change a severity or raise or hide an alert.
- Any number in its text must match a computed metric (1% tolerance, so "1.2M" for 1,234,567 is fine).
- It gets one retry with the reasons it was rejected, then the template takes over.

## Where you plug in your own systems
| To add... | Do this |
|---|---|
| A data source (QuickBooks, Sheets, a database) | Subclass `Connector`, return 4 DataFrames, set `connector.type: "pkg.module:Class"` |
| An alert channel (Teams, PagerDuty...) | Subclass `Notifier`, set `type: "pkg.module:Class"` in `notifiers` |
| A reaction to events (open a ticket, post to a dashboard) | Write `def fn(payload)`, list it under `hooks.on_alert` / `on_run_complete` / `on_error` |
| A different LLM | Pass any `llm_fn(prompt) -> str` to `pipeline.run`; the guardrail still applies |

## Safety checklist
- Read-only access to data; no connector writes anywhere.
- Secrets only in environment variables (see `.env.example`); nothing secret in config or logs.
- `--dry-run` shows what would be sent and writes nothing.
- Critical alerts can wait for a human: `approval.critical_requires_approval: true`, then `python src/main.py approve`.
- Duplicate alerts are suppressed; at most `alerts.max_per_day` are sent.
- Every real run appends a line to `state/audit.jsonl` (input fingerprint, severity, explanation source, delivery).
- A broken notifier or hook is reported and skipped; it never stops the others.
