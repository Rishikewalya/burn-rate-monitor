import argparse
import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from src.config import load_config  # noqa: E402


def cmd_generate(args):
    from src.datagen import generate
    cfg = load_config(args.config)
    path = cfg["connector"].get("path", "data/company_finance.xlsx")
    _, truth = generate(xlsx_path=path)
    print("wrote %s and data/ground_truth.json (%d injected anomalies)" % (path, len(truth["anomalies"])))


def cmd_run(args):
    from src import pipeline
    cfg = load_config(args.config)
    res = pipeline.run(cfg, as_of=args.as_of, dry_run=args.dry_run, auto_approve=args.auto_approve)
    if args.json:
        print(json.dumps({k: res[k] for k in ("as_of", "severity", "findings", "dispatch", "llm", "seconds")}, indent=2, default=str))
        return
    llm = res["llm"]
    why = "" if llm["source"] == "llm" else " (reason: %s)" % llm["fallback_reason"]
    print("as_of=%s  severity=%s  findings=%d  explanation=%s%s  dispatch=%s  %.2fs"
          % (res["as_of"], res["severity"].upper(), len(res["findings"]), llm["source"], why,
             res["dispatch"]["status"], res["seconds"]))
    for w in res["warnings"]:
        print("warning:", w)
    if args.dry_run or res["dispatch"]["status"] != "sent":
        print("\n--- alert (%s) ---" % res["dispatch"]["status"])
        print(res["alert"]["text"])


def cmd_approve(args):
    from src import hooks as hooks_mod, state as state_mod
    from src.agents.notifier import approve_pending
    cfg = load_config(args.config)
    st = state_mod.load_state(cfg)
    sent = approve_pending(cfg, st, hooks_mod.load_hooks(cfg))
    state_mod.save_state(cfg, st)
    print("approved and sent %d pending alert(s)" % len(sent))


def main():
    ap = argparse.ArgumentParser(description="Burn Rate Monitor")
    ap.add_argument("--config", default=None, help="path to config.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("generate-data", help="create sample Excel data with injected anomalies").set_defaults(fn=cmd_generate)
    r = sub.add_parser("run", help="check the budget and alert if off track")
    r.add_argument("--as-of", default=None, help="month to check, e.g. 2025-12 (default: latest)")
    r.add_argument("--dry-run", action="store_true", help="show what would happen; send and save nothing")
    r.add_argument("--auto-approve", action="store_true", help="skip the approval step for critical alerts")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_run)
    sub.add_parser("approve", help="send alerts waiting for approval").set_defaults(fn=cmd_approve)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
