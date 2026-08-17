"""
Shared pytest fixtures.

Every test runs against a throwaway data directory. ``DATA_DIR`` is set before
``config`` is imported anywhere, so the whole application resolves its paths
into the temp folder and no test can touch real inventory data.
"""

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def app_modules(tmp_path, monkeypatch):
    """Reload config + logic against an isolated temp data directory.

    Returns ``(config, logic)`` with all data files pointing into ``tmp_path``.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ENVIRONMENT", "test")

    # Copy the bundled reference data so recipe/costing tests have real input.
    repo_data = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"
    )
    import shutil

    for name in (
        "recipe_db.csv",
        "ingredient_mapping_final.csv",
        "ingredient_price_db.csv",
        "prep_price_db.csv",
    ):
        source = os.path.join(repo_data, name)
        if os.path.exists(source):
            shutil.copy2(source, tmp_path / name)

    import config as config_module

    config_module = importlib.reload(config_module)

    import core.storage as storage_module

    importlib.reload(storage_module)

    import core.logic as logic_module

    logic_module = importlib.reload(logic_module)

    return config_module, logic_module


@pytest.fixture
def logic(app_modules):
    """Just the reloaded logic module."""
    return app_modules[1]


@pytest.fixture
def cfg(app_modules):
    """Just the reloaded config module."""
    return app_modules[0]


@pytest.fixture
def seeded(logic, cfg):
    """A branch with three stock lines covering the interesting unit cases."""
    import pandas as pd

    rows = [
        # kg-tracked item: 20 kg of chicken on hand
        ["동대문", "닭가슴살 (정육)", "육류", "kg", 20.0, 5.0, "", "2026-08-01"],
        # g-tracked item
        ["동대문", "BESAN(SUNNY)", "곡물·밀가루", "g", 5000.0, 1000.0, "", "2026-08-01"],
        # count-tracked item -- cannot be deducted from a gram recipe
        ["동대문", "양파", "채소", "box", 4.0, 1.0, "", "2026-08-01"],
    ]
    df = pd.DataFrame(rows, columns=cfg.INVENTORY_COLUMNS)
    logic.save_inventory(df)
    return df
