import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def cfg():
    from insight_engine.config import Config
    return Config.load(ROOT / "config" / "insight.yaml")


@pytest.fixture(scope="session")
def engine(cfg):
    from insight_engine.analysis.engine import Engine
    return Engine(cfg, demo=True).load()
