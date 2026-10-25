class Connector:
    """Open hook for data sources. Subclass this, implement load(), and point
    config.yaml at it:  connector: {type: "my_pkg.my_module:MyConnector", ...}

    load() must return a dict of pandas DataFrames with these keys and columns:
      budget, actuals : month, department, category (headcount|vendors|other), amount
      headcount       : employee_id, department, role, start_date, end_date, monthly_cost
      cash            : month, cash_balance, revenue
    Connectors are READ-ONLY by design: the monitor never writes back to your systems.
    """

    def __init__(self, **cfg):
        self.cfg = cfg

    def load(self):
        raise NotImplementedError

    def fingerprint(self):
        """A short id of the input data, stored in the audit log."""
        return "n/a"
