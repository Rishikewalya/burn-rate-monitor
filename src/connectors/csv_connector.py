import hashlib
import os

import pandas as pd

from src.connectors.base import Connector


class CsvConnector(Connector):
    """Reads budget.csv, actuals.csv, headcount.csv and cash.csv from a directory."""

    NAMES = ("budget", "actuals", "headcount", "cash")

    def load(self):
        folder = self.cfg["path"]
        out = {}
        for name in self.NAMES:
            p = os.path.join(folder, name + ".csv")
            out[name] = pd.read_csv(p) if os.path.exists(p) else None
        return out

    def fingerprint(self):
        h = hashlib.sha256()
        for name in self.NAMES:
            p = os.path.join(self.cfg["path"], name + ".csv")
            if os.path.exists(p):
                with open(p, "rb") as f:
                    h.update(f.read())
        return h.hexdigest()[:16]
