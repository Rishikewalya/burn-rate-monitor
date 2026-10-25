import copy
import json
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import pipeline, rules  # noqa: E402
from src.agents import analyst, guardrail, ingest, notifier  # noqa: E402
from src.config import load_config  # noqa: E402
from src.datagen import generate  # noqa: E402
from src.metrics import compute_metrics  # noqa: E402


def tiny():
    """3 months, 2 departments, numbers small enough to check by hand."""
    months = ["2025-01", "2025-02", "2025-03"]
    bud, act = [], []
    for m in months:
        for d, b in (("A", 1000), ("B", 500)):
            bud.append({"month": m, "department": d, "category": "headcount", "amount": b})
            act.append({"month": m, "department": d, "category": "headcount",
                        "amount": b * (1.5 if (d == "A" and m == "2025-03") else 1.0)})
    hc = pd.DataFrame([{"employee_id": "E1", "department": "A", "role": "x", "start_date": "2024-01-01",
                        "end_date": None, "monthly_cost": 1000},
                       {"employee_id": "E2", "department": "B", "role": "x", "start_date": "2024-01-01",
                        "end_date": None, "monthly_cost": 500}])
    cash = pd.DataFrame({"month": months, "cash_balance": [10000, 9000, 7500], "revenue": [900, 900, 900]})
    return {"budget": pd.DataFrame(bud), "actuals": pd.DataFrame(act), "headcount": hc, "cash": cash}


@pytest.fixture
def cfg(tmp_path):
    c = load_config()
    c["llm"]["enabled"] = False
    c["state_dir"] = str(tmp_path / "state")
    c["notifiers"] = [{"type": "file", "path": str(tmp_path / "alerts.jsonl")}]
    return c


@pytest.fixture
def tiny_data():
    data, _ = ingest.run(tiny())
    return data


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    frames, truth = generate(str(d / "f.xlsx"), str(d / "t.json"))
    data, _ = ingest.run(frames)
    return data, truth


# ---------- metrics ----------
def test_metrics_hand_computed(tiny_data):
    m = compute_metrics(tiny_data, "2025-03")["company"]
    assert m["gross_burn"] == 2000                      # 1500 + 500
    assert m["net_burn"] == 1100                        # 2000 - 900
    assert m["avg_net_burn_3m"] == pytest.approx((600 + 600 + 1100) / 3, abs=1)   # 767
    assert m["runway_months"] == pytest.approx(7500 / 766.7, abs=0.1)             # 9.8
    assert m["headcount_share_pct"] == 100.0


def test_department_variance(tiny_data):
    depts = {d["department"]: d for d in compute_metrics(tiny_data, "2025-03")["departments"]}
    assert depts["A"]["variance_pct"] == 50.0 and depts["B"]["variance_pct"] == 0.0


def test_needs_three_months_history(tiny_data):
    with pytest.raises(ValueError):
        compute_metrics(tiny_data, "2025-02")


def test_not_burning_cash_has_no_runway(tiny_data):
    tiny_data["cash"]["revenue"] = 5000
    assert compute_metrics(tiny_data, "2025-03")["company"]["runway_months"] is None


# ---------- rules ----------
def test_rules_thresholds(tiny_data, cfg):
    findings, sev = rules.evaluate(compute_metrics(tiny_data, "2025-03"), cfg["thresholds"])
    # dept A is 50% over (critical); runway is ~9.8 months (between 6 and 12 -> watch)
    assert [(f["scope"], f["severity"]) for f in findings] == [("A", "critical"), ("company:runway", "watch")]
    assert sev == "critical"


def test_rules_ok_when_thresholds_not_reached(tiny_data, cfg):
    loose = dict(cfg["thresholds"], dept_variance_watch_pct=60, dept_variance_critical_pct=80,
                 runway_watch_months=5, runway_critical_months=2)
    findings, sev = rules.evaluate(compute_metrics(tiny_data, "2025-03"), loose)
    assert findings == [] and sev == "ok"


# ---------- ingest ----------
def test_ingest_reports_all_problems_at_once():
    raw = tiny()
    raw["budget"].loc[0, "amount"] = -5
    raw["actuals"] = raw["actuals"].drop(columns=["category"])
    with pytest.raises(ingest.DataValidationError) as e:
        ingest.run(raw)
    assert len(e.value.problems) >= 1 and "category" in str(e.value)


def test_ingest_missing_sheet():
    raw = tiny()
    raw["cash"] = None
    with pytest.raises(ingest.DataValidationError):
        ingest.run(raw)


def test_ingest_duplicates_and_unknown_category():
    raw = tiny()
    raw["budget"] = pd.concat([raw["budget"], raw["budget"].iloc[:1]])
    raw["actuals"].loc[0, "category"] = "snacks"
    with pytest.raises(ingest.DataValidationError) as e:
        ingest.run(raw)
    assert any("duplicate" in p for p in e.value.problems) and any("unknown categories" in p for p in e.value.problems)


# ---------- guardrails ----------
def _payload(data, cfg, month="2025-12"):
    m = compute_metrics(data, month)
    f, _ = rules.evaluate(m, cfg["thresholds"])
    return analyst.build_payload(m, f, cfg["thresholds"]), f


def test_guardrail_accepts_template_and_blocks_lies(synth, cfg):
    payload, _ = _payload(synth[0], cfg)
    good = analyst.template_explanation(payload)
    assert guardrail.validate(good, payload)[0]
    lie = dict(good, summary="Spend is 87.3% over plan.")
    ok, problems = guardrail.validate(lie, payload)
    assert not ok and any("87.3" in p for p in problems)


def test_guardrail_blocks_pii_and_bad_scope(synth, cfg):
    payload, _ = _payload(synth[0], cfg)
    good = analyst.template_explanation(payload)
    assert not guardrail.validate(dict(good, summary="EMP-0001 overspent."), payload)[0]
    assert not guardrail.validate(dict(good, drivers=[{"scope": "Nowhere", "explanation": "x"}]), payload)[0]


def test_payload_never_contains_employee_data(synth, cfg):
    payload, _ = _payload(synth[0], cfg)
    text = json.dumps(payload)
    assert "EMP-" not in text and "monthly_cost" not in text and "salary" not in text
    with pytest.raises(guardrail.PrivacyError):
        guardrail.assert_no_pii({"employee_id": "x"})


# ---------- analyst fallback ----------
def test_llm_failure_falls_back_to_template(synth, cfg):
    def boom(p):
        raise RuntimeError("down")
    res = pipeline.run(cfg, dry_run=True, llm_fn=boom, data=synth[0])
    assert res["llm"]["source"] == "template" and res["severity"] == "critical"


def test_llm_retry_then_accept(synth, cfg):
    payload, _ = _payload(synth[0], cfg)
    good = json.dumps(analyst.template_explanation(payload))
    calls = []

    def flaky(prompt):
        calls.append(prompt)
        return "not json" if len(calls) == 1 else good
    res = pipeline.run(cfg, dry_run=True, llm_fn=flaky, data=synth[0])
    assert res["llm"]["source"] == "llm" and res["llm"]["llm_calls"] == 2 and len(calls) == 2


def test_prompt_contains_only_aggregates(synth, cfg):
    payload, _ = _payload(synth[0], cfg)
    assert "EMP-" not in analyst.build_prompt(payload)


# ---------- detection on synthetic data ----------
def test_detects_all_injected_anomalies(synth, cfg):
    data, truth = synth
    expected = {(a["month"], a["scope"]) for a in truth["anomalies"]}
    got = set()
    for m in sorted(data["cash"]["month"])[2:]:
        f, _ = rules.evaluate(compute_metrics(data, m), cfg["thresholds"])
        got |= {(m, x["scope"]) for x in f}
    assert got == expected


# ---------- actions: dedupe, rate limit, approval, dry run ----------
def test_dry_run_has_no_side_effects(synth, cfg):
    pipeline.run(cfg, dry_run=True, data=synth[0])
    assert not os.path.exists(cfg["state_dir"])


def test_sends_once_then_dedupes(synth, cfg):
    first = pipeline.run(cfg, data=synth[0])
    second = pipeline.run(cfg, data=synth[0])
    assert first["dispatch"]["status"] == "sent" and second["dispatch"]["status"] == "suppressed_duplicate"
    with open(cfg["notifiers"][0]["path"]) as f:
        assert len(f.readlines()) == 1


def test_rate_limit(synth, cfg):
    cfg["alerts"]["max_per_day"] = 1
    assert pipeline.run(cfg, as_of="2025-11", data=synth[0])["dispatch"]["status"] == "sent"
    assert pipeline.run(cfg, as_of="2025-12", data=synth[0])["dispatch"]["status"] == "suppressed_rate_limit"


def test_critical_waits_for_approval(synth, cfg):
    cfg["approval"]["critical_requires_approval"] = True
    res = pipeline.run(cfg, data=synth[0])
    assert res["dispatch"]["status"] == "pending_approval"
    from src import hooks, state
    st = state.load_state(cfg)
    assert len(st["pending"]) == 1
    sent = notifier.approve_pending(cfg, st, hooks.load_hooks(cfg))
    assert len(sent) == 1 and st["pending"] == []


def test_clean_month_sends_nothing(synth, cfg):
    res = pipeline.run(cfg, as_of="2025-08", data=synth[0])
    assert res["severity"] == "ok" and res["dispatch"]["status"] == "no_alert"


def test_unconfigured_channel_is_skipped_not_fatal(synth, cfg):
    cfg["notifiers"] = [{"type": "slack", "url_env": "NO_SUCH_VAR"}] + cfg["notifiers"]
    res = pipeline.run(cfg, data=synth[0])
    assert res["dispatch"]["status"] == "sent"
    assert res["dispatch"]["channels"][0].get("skipped") and res["dispatch"]["channels"][1]["ok"]


def test_hooks_fire_and_cannot_break_run(synth, cfg, tmp_path, monkeypatch):
    sys.path.insert(0, str(tmp_path))
    (tmp_path / "myhooks.py").write_text(
        "seen = []\n"
        "def good(p): seen.append(p['severity'])\n"
        "def bad(p): raise RuntimeError('boom')\n")
    cfg["hooks"]["on_alert"] = ["myhooks:bad", "myhooks:good"]
    pipeline.run(cfg, data=synth[0])
    import myhooks
    assert myhooks.seen == ["critical"]


def test_custom_connector_plugin(tmp_path, cfg):
    sys.path.insert(0, str(tmp_path))
    (tmp_path / "myconn.py").write_text(
        "from src.connectors.base import Connector\n"
        "class Mine(Connector):\n"
        "    def load(self):\n"
        "        from tests.test_all import tiny\n"
        "        return tiny()\n")
    cfg["connector"] = {"type": "myconn:Mine"}
    res = pipeline.run(cfg, dry_run=True)
    assert res["as_of"] == "2025-03"


def test_excel_roundtrip(tmp_path, cfg):
    generate(str(tmp_path / "f.xlsx"), str(tmp_path / "t.json"))
    cfg["connector"] = {"type": "excel", "path": str(tmp_path / "f.xlsx")}
    res = pipeline.run(cfg, dry_run=True)
    assert res["as_of"] == "2025-12" and res["severity"] == "critical"
