import json
import os


def _p(cfg, name):
    return os.path.join(cfg["state_dir"], name)


def load_state(cfg):
    path = _p(cfg, "state.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            pass
    return {"sent": {}, "pending": []}


def save_state(cfg, state):
    os.makedirs(cfg["state_dir"], exist_ok=True)
    tmp = _p(cfg, "state.json.tmp")
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, _p(cfg, "state.json"))


def append_audit(cfg, record):
    os.makedirs(cfg["state_dir"], exist_ok=True)
    with open(_p(cfg, "audit.jsonl"), "a") as f:
        f.write(json.dumps(record, default=str) + "\n")
