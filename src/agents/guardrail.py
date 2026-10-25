"""Guardrail agent: nothing the LLM writes reaches a human unless it passes these checks."""
import re

FORBIDDEN_KEYS = {"employee_id", "employee", "employees", "name", "salary", "monthly_cost", "email", "role"}
DATE_RE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?\b")
NUM_RE = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")
PII_TEXT_RE = re.compile(r"EMP-\d+|[\w.+-]+@[\w-]+\.[\w.]+", re.IGNORECASE)


class PrivacyError(Exception):
    pass


def assert_no_pii(obj, path="payload"):
    """Called on everything we are about to send to the LLM. Aggregates only."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_KEYS:
                raise PrivacyError("forbidden field %r at %s.%s" % (k, path, k))
            assert_no_pii(v, "%s.%s" % (path, k))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            assert_no_pii(v, "%s[%d]" % (path, i))
    elif isinstance(obj, str) and PII_TEXT_RE.search(obj):
        raise PrivacyError("personal data pattern found at %s" % path)


def _numbers_in(obj, acc):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        acc.add(abs(float(obj)))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers_in(v, acc)


def allowed_numbers(payload):
    base = set()
    _numbers_in(payload, base)
    out = set(base)
    for v in base:                    # "1.2M" or "140k" are fair ways to write 1,234,567 / 140,250
        out.add(v / 1e3)
        out.add(v / 1e6)
    return out


def extract_numbers(text):
    text = DATE_RE.sub(" ", text)
    nums = []
    for tok in NUM_RE.findall(text):
        try:
            nums.append(abs(float(tok.replace(",", ""))))
        except ValueError:
            pass
    return nums


def _near(x, allowed, tol_pct):
    return any(abs(x - a) <= max(tol_pct / 100.0 * abs(a), 0.051) for a in allowed)


def validate(out, payload, tol_pct=1.0):
    """Returns (ok, problems). Checks structure, scopes, every number, and personal data."""
    if not isinstance(out, dict):
        return False, ["output is not a JSON object"]
    problems = []
    summary, drivers, recs = out.get("summary"), out.get("drivers"), out.get("recommendations")
    if not isinstance(summary, str) or not summary.strip():
        problems.append("'summary' must be a non-empty string")
    if not isinstance(drivers, list) or not all(
            isinstance(d, dict) and isinstance(d.get("scope"), str) and isinstance(d.get("explanation"), str)
            for d in drivers):
        problems.append("'drivers' must be a list of {scope, explanation}")
        drivers = []
    if not isinstance(recs, list) or not all(isinstance(r, str) for r in recs):
        problems.append("'recommendations' must be a list of strings")
        recs = []
    if problems:
        return False, problems

    if len(summary) > 700:
        problems.append("summary is too long (max 700 characters)")
    valid_scopes = {f["scope"] for f in payload.get("findings", [])}
    for d in drivers:
        if d["scope"] not in valid_scopes:
            problems.append("driver scope %r is not one of the flagged findings" % d["scope"])

    texts = [summary] + [d["explanation"] for d in drivers] + list(recs)
    allowed = allowed_numbers(payload)
    seen = set()
    for t in texts:
        if PII_TEXT_RE.search(t):
            problems.append("personal data pattern in text")
        for n in extract_numbers(t):
            if n not in seen and not _near(n, allowed, tol_pct):
                problems.append("number %s does not match any computed metric" % n)
            seen.add(n)
    return (not problems), problems
