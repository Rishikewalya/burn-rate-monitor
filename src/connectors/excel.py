import hashlib
import os

import pandas as pd

from src.connectors.base import Connector

SHEETS = {"budget": "Budget", "actuals": "Actuals", "headcount": "Headcount", "cash": "Cash"}


class ExcelConnector(Connector):
    def load(self):
        path = self.cfg["path"]
        if not os.path.exists(path):
            raise FileNotFoundError(
                "Excel file not found: %s  (create sample data with: python src/main.py generate-data)" % path)
        sheets = pd.read_excel(path, sheet_name=None, engine="openpyxl")
        lowered = {name.lower(): df for name, df in sheets.items()}
        return {key: lowered.get(name.lower()) for key, name in SHEETS.items()}

    def fingerprint(self):
        h = hashlib.sha256()
        with open(self.cfg["path"], "rb") as f:
            h.update(f.read())
        return h.hexdigest()[:16]
