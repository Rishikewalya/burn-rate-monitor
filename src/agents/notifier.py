"""Notifier agent (the action layer): builds the alert, applies dedupe / rate limit / approval,
then sends through every configured channel."""
import hashlib
import json
import time

from src import hooks as hooks_mod
from src.notifiers import build_notifiers


def build_alert(metrics, findings, severity, explanation):
    lines = ["[%s] Burn rate alert for %s" % (severity.upper(), metrics["as_of"]), "", explanation["summary"], ""]
    for f in findings:
        what = "%s months of runway" % f["value"] if f["type"] == "runway" else "%s%% over budget" % f["value"]
        lines.append("- %s: %s (%s)" % (f["scope"], what, f["severity"]))
    if explanation["drivers"]:
        lines += ["", "Why:"] + ["- %s" % d["explanation"] for d in explanation["drivers"]]
    if explanation["recommendations"]:
        lines += ["", "Suggested next steps:"] + ["- %s" % r for r in explanation["recommendations"]]
    return {
        "as_of": metrics["as_of"], "severity": severity,
        "title": "[%s] Burn rate alert %s" % (severity.upper(), metrics["as_of"]),
        "text": "\n".join(lines), "findings": findings, "explanation": explanation,
    }


def dedupe_key(alert):
    basis = json.dumps([alert["as_of"], sorted((f["scope"], f["severity"]) for f in alert["findings"])])
    return hashlib.sha256(basis.encode()).hexdigest()[:16]


def _send_all(alert, cfg, hooks):
    results = []
    for kind, n in build_notifiers(cfg):
        ok, why = n.ready()
        if not ok:
            results.append({"channel": kind, "ok": False, "skipped": why})
            continue
        try:
            results.append(dict(channel=kind, **n.send(alert)))
        except Exception as e:                       # one broken channel must not block the others
            results.append({"channel": kind, "ok": False, "error": str(e)[:200]})
    hooks_mod.fire(hooks, "on_alert", alert)
    return results


def dispatch(alert, cfg, state, hooks, dry_run=False, auto_approve=False, now=None):
    """Returns {'status': ..., 'channels': [...]}. Mutates `state` only when not dry_run."""
    now = now or time.time()
    res = {"status": "", "channels": []}
    if alert["severity"] == "ok" and not cfg["alerts"].get("notify_on_ok", False):
        res["status"] = "no_alert"
        return res

    key = dedupe_key(alert)
    if cfg["alerts"].get("dedupe", True) and key in state["sent"]:
        res["status"] = "suppressed_duplicate"
        return res
    recent = [t for t in state["sent"].values() if now - t < 86400]
    if len(recent) >= cfg["alerts"].get("max_per_day", 5):
        res["status"] = "suppressed_rate_limit"
        return res
    if (alert["severity"] == "critical" and cfg["approval"].get("critical_requires_approval")
            and not auto_approve):
        res["status"] = "pending_approval"
        if not dry_run:
            state["pending"].append(alert)
        return res
    if dry_run:
        res["status"] = "dry_run"
        return res

    res["channels"] = _send_all(alert, cfg, hooks)
    state["sent"][key] = now
    res["status"] = "sent"
    return res


def approve_pending(cfg, state, hooks):
    sent = []
    for alert in list(state["pending"]):
        sent.append({"title": alert["title"], "channels": _send_all(alert, cfg, hooks)})
        state["sent"][dedupe_key(alert)] = time.time()
    state["pending"] = []
    return sent
