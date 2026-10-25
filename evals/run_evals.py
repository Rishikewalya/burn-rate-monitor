"""Evaluation harness. Run:  python evals/run_evals.py            (offline, no LLM needed)
                           python evals/run_evals.py --live      (also test the real `claude -p`)

What it measures
  1. Detection      precision / recall of alerts vs the anomalies injected into the synthetic data
  2. Numeric        engine metrics vs an independent pure-python recomputation
  3. Guardrail      bad LLM outputs must be blocked, good ones must pass (tested with mock LLMs)
  4. Fallback       if the LLM fails or lies, the run still succeeds with the template
  5. Cost/latency   seconds per run, LLM calls
Caveat: the data is synthetic, so this proves the plumbing and the guardrails work,
not how well the rules fit YOUR company. Tune thresholds on your own history.
"""
import argparse
import copy
import json
import os
import sys
import time
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from src import pipeline, rules  # noqa: E402
from src.agents import analyst, guardrail  # noqa: E402
from src.config import load_config  # noqa: E402
from src.datagen import generate  # noqa: E402
from src.metrics import compute_metrics  # noqa: E402


def detection(data, cfg, truth):
    months = sorted(data["cash"]["month"])[2:]
    expected = {(a["month"], a["scope"]) for a in truth["anomalies"]}
    got = set()
    for m in months:
        findings, _ = rules.evaluate(compute_metrics(data, m), cfg["thresholds"])
        got |= {(m, f["scope"]) for f in findings}
    tp, fp, fn = len(got & expected), len(got - expected), len(expected - got)
    return {"months_checked": len(months), "injected": len(expected), "alerts_raised": len(got),
            "true_positives": tp, "false_positives": fp, "false_negatives": fn,
            "precision": round(tp / len(got), 3) if got else 1.0,
            "recall": round(tp / len(expected), 3) if expected else 1.0,
            "false_positive_list": sorted(got - expected), "missed_list": sorted(expected - got)}


def numeric_accuracy(data, cfg):
    """Independent re-computation with plain dict loops (a different code path from the engine)."""
    worst, checks = 0.0, 0
    months = sorted(data["cash"]["month"])
    spend, rev, cash = {}, {}, {}
    for r in data["actuals"].itertuples():
        spend[r.month] = spend.get(r.month, 0.0) + r.amount
    for r in data["cash"].itertuples():
        rev[r.month], cash[r.month] = r.revenue, r.cash_balance
    for m in months[2:]:
        i = months.index(m)
        avg = sum(spend[x] - rev[x] for x in months[i - 2:i + 1]) / 3
        want_runway = round(cash[m] / avg, 1) if avg > 0 else None
        got = compute_metrics(data, m)["company"]
        for a, b in ((got["gross_burn"], round(spend[m])), (got["net_burn"], round(spend[m] - rev[m])),
                     (got["runway_months"], want_runway)):
            if a is None and b is None:
                continue
            worst, checks = max(worst, abs(a - b)), checks + 1
    return {"values_checked": checks, "max_abs_difference": round(worst, 3)}


def guardrail_tests(data, cfg):
    metrics = compute_metrics(data, "2025-12")
    findings, _ = rules.evaluate(metrics, cfg["thresholds"])
    payload = analyst.build_payload(metrics, findings, cfg["thresholds"])
    good = analyst.template_explanation(payload)

    def variant(**changes):
        v = copy.deepcopy(good)
        v.update(changes)
        return v

    bad_cases = {
        "invented number": variant(summary="Spend jumped 87.3% above plan, costing 4,200,000 extra."),
        "personal data (employee id)": variant(summary="EMP-0007 caused the overrun."),
        "personal data (email)": variant(recommendations=["Ask jane.doe@example.com to review."]),
        "unknown scope": variant(drivers=[{"scope": "Narnia", "explanation": "x"}]),
        "missing summary": {"drivers": [], "recommendations": []},
        "not an object": ["nope"],
    }
    blocked = {name: (not guardrail.validate(out, payload, 1.0)[0]) for name, out in bad_cases.items()}
    good_ok = guardrail.validate(good, payload, 1.0)[0]
    rounded = variant(summary="Runway is down to about 4.9 months and burn is near 0.5M a month.")
    rounded_ok = guardrail.validate(rounded, payload, 1.0)[0]

    privacy_blocked = False
    try:
        guardrail.assert_no_pii({"department": "X", "salary": 1})
    except guardrail.PrivacyError:
        privacy_blocked = True
    return {"bad_outputs_blocked": "%d/%d" % (sum(blocked.values()), len(blocked)), "detail": blocked,
            "good_output_passes": good_ok, "fairly_rounded_output_passes": rounded_ok,
            "pii_in_payload_blocked": privacy_blocked}


def fallback_tests(data, cfg):
    cfg = copy.deepcopy(cfg)
    metrics = compute_metrics(data, "2025-12")
    findings, _ = rules.evaluate(metrics, cfg["thresholds"])
    payload = analyst.build_payload(metrics, findings, cfg["thresholds"])
    good_json = json.dumps(analyst.template_explanation(payload))
    liar = json.dumps({"summary": "Burn is 91.4% over plan.", "drivers": [], "recommendations": []})

    def boom(prompt):
        raise RuntimeError("LLM down")

    out = {}
    for name, fn in (("llm_down", boom), ("llm_lies_twice", lambda p: liar), ("llm_returns_garbage", lambda p: "sorry"),
                     ("llm_faithful", lambda p: good_json)):
        res = pipeline.run(cfg, dry_run=True, llm_fn=fn, data=data)
        out[name] = {"run_succeeded": True, "explanation_source": res["llm"]["source"], "llm_calls": res["llm"]["llm_calls"]}
    out["pass"] = (out["llm_down"]["explanation_source"] == "template"
                   and out["llm_lies_twice"]["explanation_source"] == "template"
                   and out["llm_returns_garbage"]["explanation_source"] == "template"
                   and out["llm_faithful"]["explanation_source"] == "llm")
    return out


def cost_latency(data, cfg):
    t = []
    for _ in range(5):
        t0 = time.time()
        pipeline.run(cfg, dry_run=True, data=data, llm_fn=None)
        t.append(time.time() - t0)
    return {"seconds_per_run_no_llm_median": round(sorted(t)[2], 3), "llm_calls_per_run_no_llm": 0}


def live_test(data, cfg):
    ok, why = analyst.llm_available(cfg)
    if not ok:
        return {"skipped": why}
    rows = []
    for m in ("2025-10", "2025-11", "2025-12"):
        res = pipeline.run(cfg, as_of=m, dry_run=True, data=data)
        rows.append({"as_of": m, "source": res["llm"]["source"], "llm_calls": res["llm"]["llm_calls"],
                     "llm_seconds": round(res["llm"]["llm_seconds"], 1), "problems": res["llm"]["guardrail_problems"][:2]})
    ok_n = sum(1 for r in rows if r["source"] == "llm")
    return {"runs": rows, "faithful_first_pass_or_retry": "%d/%d" % (ok_n, len(rows))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="also call the real claude -p")
    args = ap.parse_args()

    cfg = load_config()
    cfg["llm"]["enabled"] = False            # offline by default: deterministic and free
    cfg["state_dir"] = "results/eval_state"
    data_frames, truth = generate(xlsx_path="results/eval_data.xlsx", truth_path="results/eval_truth.json")
    from src.agents import ingest
    data, _ = ingest.run(data_frames)

    report = {"detection": detection(data, cfg, truth), "numeric_accuracy": numeric_accuracy(data, cfg),
              "guardrails": guardrail_tests(data, cfg), "fallback": fallback_tests(data, cfg),
              "cost_latency": cost_latency(data, cfg)}
    if args.live:
        live_cfg = copy.deepcopy(cfg)
        live_cfg["llm"]["enabled"] = True
        report["live_llm"] = live_test(data, live_cfg)

    os.makedirs("results", exist_ok=True)
    with open("results/eval_report.json", "w") as f:
        json.dump(report, f, indent=2, default=str)

    d, n, g, fb, cl = (report[k] for k in ("detection", "numeric_accuracy", "guardrails", "fallback", "cost_latency"))
    print("== Burn Rate Monitor evals (synthetic data) ==")
    print("Detection    precision %.2f  recall %.2f  (TP %d, FP %d, FN %d over %d months, %d injected anomalies)"
          % (d["precision"], d["recall"], d["true_positives"], d["false_positives"], d["false_negatives"],
             d["months_checked"], d["injected"]))
    if d["false_positive_list"] or d["missed_list"]:
        print("             false positives:", d["false_positive_list"], " missed:", d["missed_list"])
    print("Numeric      %d values checked, max difference %s" % (n["values_checked"], n["max_abs_difference"]))
    print("Guardrails   bad outputs blocked %s | good output passes: %s | rounded-but-honest passes: %s | PII in payload blocked: %s"
          % (g["bad_outputs_blocked"], g["good_output_passes"], g["fairly_rounded_output_passes"], g["pii_in_payload_blocked"]))
    print("Fallback     %s  (LLM down / lying / garbage -> template; faithful -> llm)" % ("PASS" if fb["pass"] else "FAIL"))
    print("Cost         %ss per run without LLM, 0 LLM calls" % cl["seconds_per_run_no_llm_median"])
    if args.live:
        print("Live LLM    ", report["live_llm"])
    print("full report: results/eval_report.json")
    ok = (d["recall"] == 1.0 and d["precision"] == 1.0 and n["max_abs_difference"] < 1.0
          and g["bad_outputs_blocked"].split("/")[0] == g["bad_outputs_blocked"].split("/")[1]
          and g["good_output_passes"] and fb["pass"])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
