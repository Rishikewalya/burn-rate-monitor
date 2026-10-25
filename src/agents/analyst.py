"""Analyst agent (the reasoning layer).

The metrics engine and rules decide WHAT is wrong. This agent explains WHY in plain language by
calling `claude -p`. It only ever sees aggregates. If the CLI is missing, the key is unset, the call
fails, or the answer breaks a guardrail, we fall back to a deterministic template, so a run never fails
because of the LLM.
"""
import json
import os
import shutil
import subprocess
import time

from src.agents import guardrail


# ---------- payload (what the LLM is allowed to see) ----------
def build_payload(metrics, findings, thresholds):
    flagged = {f["scope"] for f in findings}
    payload = {
        "as_of": metrics["as_of"],
        "window_months": metrics["window_months"],
        "thresholds": dict(thresholds),
        "company": metrics["company"],
        "findings": findings,
        "departments": [d for d in metrics["departments"] if d["department"] in flagged],
    }
    guardrail.assert_no_pii(payload)
    return payload


def build_prompt(payload):
    return (
        "You are a finance analyst assistant. Below is DATA about a company's budget and burn rate, "
        "already computed and verified. Explain WHY the flagged findings happened and what to do.\n"
        "Rules:\n"
        "- Reply with ONLY a JSON object, no markdown, with keys: "
        '"summary" (string, max 3 sentences), '
        '"drivers" (list of {"scope": <a finding scope exactly as given>, "explanation": string}), '
        '"recommendations" (list of at most 4 short strings).\n'
        "- Use ONLY numbers that appear in DATA (you may round, or write 1,234,567 as 1.2M). "
        "Never calculate new numbers.\n"
        "- Do not state or change any severity. Do not mention individual people.\n\n"
        "DATA:\n" + json.dumps(payload, indent=1)
    )


# ---------- calling claude -p ----------
def llm_available(cfg):
    llm = cfg["llm"]
    if not llm.get("enabled", True):
        return False, "LLM disabled in config"
    if shutil.which(llm["command"]) is None:
        return False, "'%s' CLI not found" % llm["command"]
    if not os.environ.get("CLAUDE_KEY"):
        return False, "CLAUDE_KEY is not set"
    return True, ""


def call_claude(prompt, cfg):
    llm = cfg["llm"]
    env = dict(os.environ)
    for src, dst in (llm.get("env_map") or {}).items():       # CLAUDE_KEY -> the variable the CLI reads
        if os.environ.get(src) and not env.get(dst):
            env[dst] = os.environ[src]
    r = subprocess.run([llm["command"], "-p", prompt], capture_output=True, text=True,
                       timeout=llm["timeout_s"], env=env)
    if r.returncode != 0:
        raise RuntimeError("claude exited with code %d: %s"
                           % (r.returncode, (r.stderr or r.stdout or "").strip()[:200]))
    return r.stdout


def parse_json(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in LLM output")
    return json.loads(text[start:end + 1])


# ---------- deterministic fallback ----------
def _m(x):
    return "{:,.0f}".format(x)


DRIVER_ADVICE = {
    "headcount": "Review open requisitions and hiring approvals in %s.",
    "vendors": "Review vendor contracts and recent invoices in %s.",
    "other": "Review one-off and miscellaneous spend in %s.",
}


def template_explanation(payload):
    c = payload["company"]
    depts = {d["department"]: d for d in payload["departments"]}
    drivers, recs, parts = [], [], []
    for f in payload["findings"]:
        if f["type"] == "budget_variance":
            d = depts[f["scope"]]
            top = d["categories"][f["top_driver"]]
            text = ("%s is %.1f%% over budget (actual %s vs budget %s). The largest driver is %s, "
                    "%s above plan." % (d["department"], d["variance_pct"], _m(d["actual"]), _m(d["budget"]),
                                         f["top_driver"], _m(top["variance_abs"])))
            if f["top_driver"] == "headcount" and d["new_hires_3m"] > 0:
                text += " Headcount rose from %d to %d." % (d["headcount_3m_ago"], d["headcount_now"])
            drivers.append({"scope": f["scope"], "explanation": text})
            recs.append(DRIVER_ADVICE[f["top_driver"]] % d["department"])
            parts.append("%s %.1f%% over budget" % (d["department"], d["variance_pct"]))
        elif f["type"] == "runway":
            text = ("Cash runway is %.1f months at the recent average net burn of %s per month "
                    "(cash balance %s)." % (c["runway_months"], _m(c["avg_net_burn_3m"]), _m(c["cash_balance"])))
            drivers.append({"scope": f["scope"], "explanation": text})
            recs.append("Review the hiring plan and revenue forecast, and model a cost-reduction scenario.")
            parts.append("runway %.1f months" % c["runway_months"])
    summary = ("Budget is off track: " + "; ".join(parts) + ".") if parts else "All departments and runway are within thresholds."
    return {"summary": summary, "drivers": drivers, "recommendations": recs[:4]}


# ---------- orchestration ----------
def analyze(metrics, findings, cfg, llm_fn=None):
    """Returns (explanation, info, payload). llm_fn(prompt)->str can be injected (tests, evals, other LLMs)."""
    payload = build_payload(metrics, findings, cfg["thresholds"])
    tol = cfg["guardrails"]["number_tolerance_pct"]
    info = {"source": "template", "llm_calls": 0, "guardrail_problems": [], "fallback_reason": None, "llm_seconds": 0.0}
    explanation = None

    if not findings:
        info["fallback_reason"] = "nothing to explain"
    else:
        fn = llm_fn
        if fn is None:
            ok, why = llm_available(cfg)
            if ok:
                fn = lambda p: call_claude(p, cfg)
            else:
                info["fallback_reason"] = why
        if fn is not None:
            prompt, feedback = build_prompt(payload), ""
            for _ in range(1 + int(cfg["llm"].get("retries", 1))):
                try:
                    t0 = time.time()
                    info["llm_calls"] += 1                      # count attempts, even failed ones
                    try:
                        raw = fn(prompt + feedback)
                    finally:
                        info["llm_seconds"] += time.time() - t0
                    out = parse_json(raw)
                    ok, problems = guardrail.validate(out, payload, tol)
                    if ok:
                        explanation, info["source"] = out, "llm"
                        break
                    info["guardrail_problems"] += problems
                    feedback = "\n\nYour previous answer was rejected: %s. Return corrected JSON only." % "; ".join(problems[:5])
                except Exception as e:
                    info["guardrail_problems"].append("llm error: %s" % str(e)[:150])
                    feedback = ""
            if explanation is None:
                info["fallback_reason"] = "LLM output rejected or failed; used template"

    if explanation is None:
        explanation = template_explanation(payload)
        ok, problems = guardrail.validate(explanation, payload, tol)
        if not ok and findings:           # should never happen; fail loudly in tests, degrade safely in prod
            info["guardrail_problems"] += ["template: " + p for p in problems]
    return explanation, info, payload
