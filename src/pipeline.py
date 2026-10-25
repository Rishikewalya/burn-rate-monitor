"""The workflow, end to end:

  connector -> ingest agent -> metrics engine -> rules -> analyst agent (LLM) -> guardrail -> notifier agent -> audit
"""
import time
from datetime import datetime, timezone

from src import hooks as hooks_mod
from src import rules, state as state_mod
from src.agents import analyst, ingest, notifier
from src.connectors import build_connector
from src.metrics import compute_metrics


def load_data(cfg):
    connector = build_connector(cfg)
    data, warnings = ingest.run(connector.load())
    return data, warnings, connector.fingerprint()


def run(cfg, as_of=None, dry_run=False, llm_fn=None, auto_approve=False, data=None):
    t0 = time.time()
    hooks = hooks_mod.load_hooks(cfg)
    try:
        if data is None:
            data, warnings, fingerprint = load_data(cfg)
        else:
            warnings, fingerprint = [], "in-memory"
        as_of = as_of or max(data["cash"]["month"])
        metrics = compute_metrics(data, as_of)
        findings, severity = rules.evaluate(metrics, cfg["thresholds"])
        explanation, llm_info, payload = analyst.analyze(metrics, findings, cfg, llm_fn)
        alert = notifier.build_alert(metrics, findings, severity, explanation)

        st = state_mod.load_state(cfg)
        dispatch = notifier.dispatch(alert, cfg, st, hooks, dry_run=dry_run, auto_approve=auto_approve)
        if not dry_run:
            state_mod.save_state(cfg, st)

        result = {
            "as_of": as_of, "severity": severity, "findings": findings, "metrics": metrics,
            "explanation": explanation, "llm": llm_info, "alert": alert, "dispatch": dispatch,
            "warnings": warnings, "seconds": round(time.time() - t0, 3),
        }
        audit = {
            "ts": datetime.now(timezone.utc).isoformat(), "as_of": as_of, "input": fingerprint,
            "severity": severity, "n_findings": len(findings), "explanation_source": llm_info["source"],
            "llm_calls": llm_info["llm_calls"], "guardrail_problems": llm_info["guardrail_problems"][:5],
            "dispatch": dispatch["status"], "channels": [(c["channel"], c.get("ok")) for c in dispatch["channels"]],
            "dry_run": dry_run,
        }
        if not dry_run:
            state_mod.append_audit(cfg, audit)
        hooks_mod.fire(hooks, "on_run_complete", {"audit": audit, "severity": severity})
        return result
    except Exception as e:
        hooks_mod.fire(hooks, "on_error", {"error": str(e), "type": type(e).__name__})
        raise
