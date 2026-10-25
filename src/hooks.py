import importlib

EVENTS = ("on_alert", "on_run_complete", "on_error")


def load_hooks(cfg):
    out = {e: [] for e in EVENTS}
    configured = cfg.get("hooks") or {}
    for event in EVENTS:
        for spec in configured.get(event) or []:
            module, fn = spec.split(":", 1)
            out[event].append(getattr(importlib.import_module(module), fn))
    return out


def fire(hooks, event, payload):
    """Run every hook for an event. A broken hook never breaks the run."""
    errors = []
    for fn in hooks.get(event, []):
        try:
            fn(payload)
        except Exception as e:
            errors.append("%s: %s" % (getattr(fn, "__name__", "hook"), e))
    return errors
