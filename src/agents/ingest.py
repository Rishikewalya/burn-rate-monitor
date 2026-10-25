"""Ingest agent: validates the raw tables and returns clean, normalised data.

It collects ALL problems before failing, so one run tells you everything that is wrong.
"""
import pandas as pd

CATEGORIES = {"headcount", "vendors", "other"}
SCHEMA = {
    "budget": ["month", "department", "category", "amount"],
    "actuals": ["month", "department", "category", "amount"],
    "headcount": ["employee_id", "department", "role", "start_date", "end_date", "monthly_cost"],
    "cash": ["month", "cash_balance", "revenue"],
}


class DataValidationError(Exception):
    def __init__(self, problems):
        self.problems = problems
        super().__init__("Data validation failed:\n  - " + "\n  - ".join(problems))


def _month(series):
    return pd.to_datetime(series.astype(str)).dt.strftime("%Y-%m")


def _clean_ledger(name, df, problems):
    if df[["month", "department", "category", "amount"]].isna().any().any():
        problems.append("%s: blank cells in month/department/category/amount" % name)
        return df
    df = df.copy()
    try:
        df["month"] = _month(df["month"])
    except Exception:
        problems.append("%s: 'month' contains values that are not dates" % name)
        return df
    df["department"] = df["department"].astype(str).str.strip()
    df["category"] = df["category"].astype(str).str.strip().str.lower()
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    if df["amount"].isna().any():
        problems.append("%s: 'amount' has non-numeric values" % name)
    elif (df["amount"] < 0).any():
        problems.append("%s: negative amounts found (%d rows)" % (name, int((df["amount"] < 0).sum())))
    bad = sorted(set(df["category"]) - CATEGORIES)
    if bad:
        problems.append("%s: unknown categories %s (allowed: %s)" % (name, bad, sorted(CATEGORIES)))
    dups = int(df.duplicated(["month", "department", "category"]).sum())
    if dups:
        problems.append("%s: %d duplicate month/department/category rows" % (name, dups))
    return df


def run(raw):
    """raw: dict of DataFrames from a connector. Returns (data, warnings)."""
    problems, warnings, data = [], [], {}

    for name, cols in SCHEMA.items():
        df = raw.get(name)
        if df is None:
            problems.append("%s: table/sheet is missing" % name)
            continue
        df = df.copy()
        df.columns = [str(c).strip().lower() for c in df.columns]
        missing = [c for c in cols if c not in df.columns]
        if missing:
            problems.append("%s: missing columns %s" % (name, missing))
            continue
        data[name] = df[cols]
    if problems:
        raise DataValidationError(problems)

    data["budget"] = _clean_ledger("budget", data["budget"], problems)
    data["actuals"] = _clean_ledger("actuals", data["actuals"], problems)

    hc = data["headcount"].copy()
    hc["start_date"] = pd.to_datetime(hc["start_date"], errors="coerce")
    hc["end_date"] = pd.to_datetime(hc["end_date"], errors="coerce")
    hc["monthly_cost"] = pd.to_numeric(hc["monthly_cost"], errors="coerce")
    if hc["start_date"].isna().any():
        problems.append("headcount: start_date missing or not a date")
    if hc["monthly_cost"].isna().any() or (hc["monthly_cost"] < 0).any():
        problems.append("headcount: monthly_cost must be a non-negative number")
    if hc["employee_id"].duplicated().any():
        problems.append("headcount: duplicate employee_id values")
    data["headcount"] = hc

    cash = data["cash"].copy()
    try:
        cash["month"] = _month(cash["month"])
    except Exception:
        problems.append("cash: 'month' contains values that are not dates")
    for col in ("cash_balance", "revenue"):
        cash[col] = pd.to_numeric(cash[col], errors="coerce")
        if cash[col].isna().any():
            problems.append("cash: '%s' has blank or non-numeric values" % col)
    if cash["month"].duplicated().any():
        problems.append("cash: duplicate months")
    data["cash"] = cash.sort_values("month").reset_index(drop=True)

    if problems:
        raise DataValidationError(problems)

    act_months, cash_months = set(data["actuals"]["month"]), set(data["cash"]["month"])
    gap = sorted(act_months - cash_months)
    if gap:
        raise DataValidationError(["cash: no cash/revenue row for months %s" % gap])
    extra = sorted(set(data["actuals"]["department"]) - set(data["budget"]["department"]))
    if extra:
        raise DataValidationError(["actuals: departments with no budget: %s" % extra])
    no_actuals = sorted(set(data["budget"]["department"]) - set(data["actuals"]["department"]))
    if no_actuals:
        warnings.append("budget has departments with no actuals: %s" % no_actuals)

    # reconcile the headcount sheet with headcount spend in the ledger (last 3 months)
    from src.metrics import active_employees
    for m in sorted(act_months)[-3:]:
        ledger = data["actuals"][(data["actuals"]["month"] == m)
                                 & (data["actuals"]["category"] == "headcount")]["amount"].sum()
        roster = active_employees(data["headcount"], m)["monthly_cost"].sum()
        if ledger > 0 and abs(roster - ledger) / ledger > 0.10:
            warnings.append("headcount roster (%.0f) differs from ledger headcount spend (%.0f) by more than 10%% in %s"
                            % (roster, ledger, m))
    return data, warnings
