"""Metrics engine: plain pandas, no LLM. Every number an alert shows comes from here."""
import pandas as pd

WINDOW = 3  # months used for "recent average" burn


def active_employees(hc, month):
    """Employees on the payroll at any point during `month`."""
    p = pd.Period(month, "M")
    start, end = p.start_time, p.end_time
    mask = (hc["start_date"] <= end) & (hc["end_date"].isna() | (hc["end_date"] >= start))
    return hc[mask]


def _r(x, nd=0):
    return round(float(x), nd)


def compute_metrics(data, as_of):
    actuals, budget = data["actuals"], data["budget"]
    cash = data["cash"].set_index("month").sort_index()
    months = list(cash.index)
    if as_of not in months:
        raise ValueError("as_of %s not in data (available %s .. %s)" % (as_of, months[0], months[-1]))
    i = months.index(as_of)
    if i < WINDOW - 1:
        raise ValueError("need at least %d months of history up to %s" % (WINDOW, as_of))
    last = months[i - WINDOW + 1: i + 1]
    prev = months[i - 1] if i > 0 else None

    exp = actuals.groupby("month")["amount"].sum().reindex(months).fillna(0.0)
    bud = budget.groupby("month")["amount"].sum().reindex(months).fillna(0.0)
    revenue = cash["revenue"]
    net_burn = exp - revenue

    gross = exp[as_of]
    avg_net = net_burn[last].mean()
    cash_now = cash.loc[as_of, "cash_balance"]
    runway = (cash_now / avg_net) if avg_net > 0 else None   # None = not burning cash

    hc_cost = actuals[(actuals["month"] == as_of) & (actuals["category"] == "headcount")]["amount"].sum()

    year = as_of[:4]
    ytd = [m for m in months if m.startswith(year) and m <= as_of]
    remaining = 12 - int(as_of[5:7])
    proj_actual = exp[ytd].sum() + remaining * exp[last].mean()
    proj_budget = bud[ytd].sum() + remaining * bud[last].mean()

    company = {
        "gross_burn": _r(gross),
        "revenue": _r(revenue[as_of]),
        "net_burn": _r(net_burn[as_of]),
        "avg_net_burn_3m": _r(avg_net),
        "cash_balance": _r(cash_now),
        "runway_months": None if runway is None else _r(runway, 1),
        "budget_total": _r(bud[as_of]),
        "budget_variance_pct": _r((gross - bud[as_of]) / bud[as_of] * 100, 1) if bud[as_of] else 0.0,
        "headcount_cost": _r(hc_cost),
        "headcount_share_pct": _r(hc_cost / gross * 100, 1) if gross else 0.0,
        "mom_spend_change_pct": _r((gross / exp[prev] - 1) * 100, 1) if prev and exp[prev] else 0.0,
        "projected_year_end_spend": _r(proj_actual),
        "projected_year_end_budget": _r(proj_budget),
        "projected_year_end_variance_pct": _r((proj_actual - proj_budget) / proj_budget * 100, 1) if proj_budget else 0.0,
    }

    cur_a = actuals[actuals["month"] == as_of].groupby(["department", "category"])["amount"].sum()
    cur_b = budget[budget["month"] == as_of].groupby(["department", "category"])["amount"].sum()
    hc_now = active_employees(data["headcount"], as_of)
    hc_old = active_employees(data["headcount"], months[i - WINDOW])  if i >= WINDOW else hc_now.iloc[0:0]

    departments = []
    for dept in sorted(set(budget["department"]) | set(actuals["department"])):
        cats, tot_a, tot_b = {}, 0.0, 0.0
        for cat in ("headcount", "vendors", "other"):
            a, b = float(cur_a.get((dept, cat), 0.0)), float(cur_b.get((dept, cat), 0.0))
            tot_a, tot_b = tot_a + a, tot_b + b
            cats[cat] = {"budget": _r(b), "actual": _r(a), "variance_abs": _r(a - b),
                         "variance_pct": _r((a - b) / b * 100, 1) if b else 0.0}
        n_now = int((hc_now["department"] == dept).sum())
        n_old = int((hc_old["department"] == dept).sum())
        departments.append({
            "department": dept,
            "budget": _r(tot_b), "actual": _r(tot_a), "variance_abs": _r(tot_a - tot_b),
            "variance_pct": _r((tot_a - tot_b) / tot_b * 100, 1) if tot_b else 0.0,
            "categories": cats,
            "headcount_now": n_now, "headcount_3m_ago": n_old,
            "new_hires_3m": max(n_now - n_old, 0),
        })
    return {"as_of": as_of, "window_months": WINDOW, "company": company, "departments": departments}
