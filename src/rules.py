"""Deterministic severity rules. The LLM can explain a finding but can never create or change one."""

ORDER = {"ok": 0, "watch": 1, "critical": 2}


def _level(value, watch, critical, low_is_bad=False):
    if low_is_bad:
        return "critical" if value < critical else "watch" if value < watch else "ok"
    return "critical" if value >= critical else "watch" if value >= watch else "ok"


def evaluate(metrics, th):
    findings = []
    for d in metrics["departments"]:
        sev = _level(d["variance_pct"], th["dept_variance_watch_pct"], th["dept_variance_critical_pct"])
        if sev == "ok":
            continue
        cats = sorted(d["categories"].items(), key=lambda kv: kv[1]["variance_abs"], reverse=True)
        findings.append({
            "scope": d["department"], "type": "budget_variance", "severity": sev,
            "value": d["variance_pct"], "top_driver": cats[0][0],
        })
    runway = metrics["company"]["runway_months"]
    if runway is not None:
        sev = _level(runway, th["runway_watch_months"], th["runway_critical_months"], low_is_bad=True)
        if sev != "ok":
            findings.append({"scope": "company:runway", "type": "runway", "severity": sev,
                             "value": runway, "top_driver": "net_burn"})
    findings.sort(key=lambda f: (-ORDER[f["severity"]], -abs(f["value"])))
    overall = "ok"
    for f in findings:
        if ORDER[f["severity"]] > ORDER[overall]:
            overall = f["severity"]
    return findings, overall
