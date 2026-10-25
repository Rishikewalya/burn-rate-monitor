import copy
import os

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULTS = {
    "connector": {"type": "excel", "path": "data/company_finance.xlsx"},
    "thresholds": {
        "dept_variance_watch_pct": 10,
        "dept_variance_critical_pct": 25,
        "runway_watch_months": 12,
        "runway_critical_months": 6,
    },
    "llm": {
        "enabled": True,
        "command": "claude",
        "timeout_s": 90,
        "retries": 1,
        "env_map": {"CLAUDE_KEY": "CLAUDE_CODE_OAUTH_TOKEN"},
    },
    "guardrails": {"number_tolerance_pct": 1.0},
    "alerts": {"dedupe": True, "max_per_day": 5, "notify_on_ok": False},
    "approval": {"critical_requires_approval": False},
    "notifiers": [{"type": "stdout"}],
    "hooks": {"on_alert": [], "on_run_complete": [], "on_error": []},
    "state_dir": "state",
}


def deep_merge(base, extra):
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path=None):
    """Defaults, overridden by config.yaml. Secrets never live here: they come from env vars."""
    path = path or os.path.join(ROOT, "config.yaml")
    cfg = copy.deepcopy(DEFAULTS)
    if os.path.exists(path):
        with open(path) as f:
            cfg = deep_merge(cfg, yaml.safe_load(f) or {})
    return cfg
