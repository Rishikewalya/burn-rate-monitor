"""Synthetic company finance data with KNOWN, injected anomalies (the eval ground truth).

24 months x 8 departments x 3 categories, a roster of employees, and monthly cash/revenue.
Everything is seeded, so the same command always produces the same file.
"""
import json
import os

import numpy as np
import pandas as pd

from src.metrics import active_employees

# department: (starting headcount, avg monthly loaded cost per person, monthly vendors budget, monthly other budget)
DEPTS = {
    "Engineering": (14, 14000, 40000, 18000),
    "Product": (6, 13000, 8000, 6000),
    "Sales": (10, 11000, 15000, 20000),
    "Marketing": (6, 9500, 60000, 15000),
    "Operations": (8, 8000, 25000, 12000),
    "Finance": (4, 10000, 6000, 5000),
    "HR": (3, 8500, 5000, 4000),
    "Support": (9, 6500, 12000, 8000),
}
ROLES = {"Engineering": ["Engineer", "Senior Engineer", "Eng Manager"], "Product": ["PM", "Designer"],
         "Sales": ["AE", "SDR", "Sales Manager"], "Marketing": ["Marketer", "Content Lead"],
         "Operations": ["Ops Analyst", "Ops Manager"], "Finance": ["Accountant", "FP&A"],
         "HR": ["Recruiter", "HRBP"], "Support": ["Support Agent", "Team Lead"]}
MONTHS = [str(p) for p in pd.period_range("2024-01", "2025-12", freq="M")]
PLANNED_HIRES = [("Product", 1, "2024-06"), ("Support", 2, "2024-09"), ("Sales", 2, "2025-02")]   # in the budget
SPIKE_HIRES = [("Engineering", 4, "2025-09"), ("Engineering", 6, "2025-10")]                      # NOT in the budget
TARGET_CASH_2025_10 = 3_600_000   # opening cash is calibrated so the story below plays out


def generate(xlsx_path="data/company_finance.xlsx", truth_path="data/ground_truth.json", seed=42):
    rng = np.random.RandomState(seed)
    emps, n = [], 0

    def add(dept, start, planned):
        nonlocal n
        n += 1
        emps.append({"employee_id": "EMP-%04d" % n, "department": dept, "role": str(rng.choice(ROLES[dept])),
                     "start_date": start, "end_date": pd.NaT,
                     "monthly_cost": round(DEPTS[dept][1] * rng.uniform(0.85, 1.15), 2), "planned": planned})

    for dept, (cnt, _, _, _) in DEPTS.items():
        for _ in range(cnt):
            add(dept, pd.Timestamp("2022-01-01") + pd.Timedelta(days=int(rng.randint(0, 730))), True)
    for dept, cnt, month in PLANNED_HIRES:
        for _ in range(cnt):
            add(dept, pd.Timestamp(month + "-01"), True)
    for dept, cnt, month in SPIKE_HIRES:
        for _ in range(cnt):
            add(dept, pd.Timestamp(month + "-01"), False)
    for idx, end in [(30, "2024-11-30"), (45, "2025-03-31"), (60, "2025-06-30")]:   # three planned leavers
        emps[idx]["end_date"] = pd.Timestamp(end)
    hc = pd.DataFrame(emps)
    planned = hc[hc["planned"]]

    bud_rows, act_rows = [], []
    for i, m in enumerate(MONTHS):
        for dept, (_, _, vend, other) in DEPTS.items():
            b_hc = float(active_employees(planned[planned["department"] == dept], m)["monthly_cost"].sum())
            a_hc = float(active_employees(hc[hc["department"] == dept], m)["monthly_cost"].sum()) * rng.uniform(0.98, 1.02)
            b_v, b_o = vend * (1 + 0.004 * i), other
            a_v, a_o = b_v * rng.uniform(0.95, 1.05), b_o * rng.uniform(0.95, 1.05)
            if dept == "Marketing" and m == "2025-10":
                a_v *= 2.5                       # vendor overrun
            if dept == "Sales" and m == "2025-11":
                a_o *= 2.2                       # one-off other spend
            for cat, b, a in (("headcount", b_hc, a_hc), ("vendors", b_v, a_v), ("other", b_o, a_o)):
                bud_rows.append({"month": m, "department": dept, "category": cat, "amount": round(b, 2)})
                act_rows.append({"month": m, "department": dept, "category": cat, "amount": round(a, 2)})
    budget, actuals = pd.DataFrame(bud_rows), pd.DataFrame(act_rows)

    spend = actuals.groupby("month")["amount"].sum()
    revenue = []
    for i, m in enumerate(MONTHS):
        r = 700000 * (1.008 ** i) * rng.uniform(0.98, 1.02)
        revenue.append(round(r * (0.55 if m >= "2025-11" else 1.0), 2))     # revenue drop
    cash_raw = np.cumsum([revenue[i] - spend[m] for i, m in enumerate(MONTHS)])
    offset = TARGET_CASH_2025_10 - cash_raw[MONTHS.index("2025-10")]
    cash = pd.DataFrame({"month": MONTHS, "cash_balance": np.round(cash_raw + offset, 2), "revenue": revenue})

    os.makedirs(os.path.dirname(xlsx_path) or ".", exist_ok=True)
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as xw:
        budget.to_excel(xw, sheet_name="Budget", index=False)
        actuals.to_excel(xw, sheet_name="Actuals", index=False)
        hc.drop(columns=["planned"]).to_excel(xw, sheet_name="Headcount", index=False)
        cash.to_excel(xw, sheet_name="Cash", index=False)

    truth = {"anomalies": (
        [{"month": m, "scope": "Engineering", "type": "hiring_spike"} for m in ("2025-09", "2025-10", "2025-11", "2025-12")]
        + [{"month": "2025-10", "scope": "Marketing", "type": "vendor_overrun"},
           {"month": "2025-11", "scope": "Sales", "type": "other_spend_spike"}]
        + [{"month": m, "scope": "company:runway", "type": "revenue_drop"} for m in ("2025-11", "2025-12")]),
        "note": "Synthetic data. Everything not listed here is, by construction, normal (+-5% noise)."}
    with open(truth_path, "w") as f:
        json.dump(truth, f, indent=2)
    return {"budget": budget, "actuals": actuals, "headcount": hc, "cash": cash}, truth
