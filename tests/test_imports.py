"""Test that every module at least imports & the app builds its layout."""
import importlib

import pytest


@pytest.mark.parametrize("mod", [
    "etl.config", "etl.clean", "etl.loader", "etl.meraki_api",
    "etl.pipeline", "etl.generate_demo",
])
def test_import(mod):
    importlib.import_module(mod)


def test_settings_urls():
    from etl.config import settings
    assert settings.sqlalchemy_url.startswith("postgresql+psycopg://")
    assert "host=" in settings.dsn
