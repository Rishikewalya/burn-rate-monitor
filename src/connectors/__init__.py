from src.connectors.base import Connector
from src.connectors.csv_connector import CsvConnector
from src.connectors.excel import ExcelConnector
from src.plugins import resolve

REGISTRY = {"excel": ExcelConnector, "csv": CsvConnector}


def build_connector(cfg):
    spec = dict(cfg["connector"])
    kind = spec.pop("type")
    return resolve(REGISTRY, kind)(**spec)
