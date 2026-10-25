"""Alert channels. Secrets are read from environment variables, never from config files."""
import json
import os
import smtplib
import urllib.request
from email.message import EmailMessage

from src.plugins import resolve


class Notifier:
    """Open hook for alert channels. Subclass, implement send(), reference it in config.yaml as
    type: "my_pkg.my_module:MyNotifier"."""

    def __init__(self, **cfg):
        self.cfg = cfg

    def ready(self):
        """(True, '') if configured; (False, reason) to skip this channel without failing the run."""
        return True, ""

    def send(self, alert):
        raise NotImplementedError


class StdoutNotifier(Notifier):
    def send(self, alert):
        print(alert["text"])
        return {"ok": True}


class FileNotifier(Notifier):
    def send(self, alert):
        path = self.cfg.get("path", "state/alerts.jsonl")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(alert, default=str) + "\n")
        return {"ok": True, "path": path}


class WebhookNotifier(Notifier):
    def _url(self):
        return self.cfg.get("url") or os.environ.get(self.cfg.get("url_env", ""), "")

    def ready(self):
        return (True, "") if self._url() else (False, "no URL (set %s)" % self.cfg.get("url_env", "url"))

    def body(self, alert):
        return alert

    def send(self, alert):
        req = urllib.request.Request(self._url(), data=json.dumps(self.body(alert), default=str).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            return {"ok": 200 <= r.status < 300, "status": r.status}


class SlackNotifier(WebhookNotifier):
    def body(self, alert):
        return {"text": alert["text"]}


class EmailNotifier(Notifier):
    def ready(self):
        need = ["SMTP_HOST"]
        miss = [k for k in need if not os.environ.get(k)]
        if miss or not self.cfg.get("to"):
            return False, "needs SMTP_HOST env var and 'to' in config"
        return True, ""

    def send(self, alert):
        msg = EmailMessage()
        msg["Subject"] = alert["title"]
        msg["From"] = self.cfg.get("from", "burn-monitor@localhost")
        msg["To"] = self.cfg["to"]
        msg.set_content(alert["text"])
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
            if os.environ.get("SMTP_USER"):
                s.starttls()
                s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            s.send_message(msg)
        return {"ok": True}


REGISTRY = {"stdout": StdoutNotifier, "file": FileNotifier, "webhook": WebhookNotifier,
            "slack": SlackNotifier, "email": EmailNotifier}


def build_notifiers(cfg):
    out = []
    for spec in cfg.get("notifiers") or []:
        spec = dict(spec)
        kind = spec.pop("type")
        out.append((kind, resolve(REGISTRY, kind)(**spec)))
    return out
