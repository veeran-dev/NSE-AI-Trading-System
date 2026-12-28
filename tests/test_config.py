from decimal import Decimal

import pytest

from trader.config import AppConfig


def test_config_rejects_unknown_mode(monkeypatch):
    monkeypatch.setenv("MODE", "unknown")
    with pytest.raises(ValueError):
        AppConfig.load()


def test_config_rejects_negative_starting_capital(monkeypatch):
    monkeypatch.setenv("MODE", "paper")
    monkeypatch.setenv("STARTING_CAPITAL", "-1")
    with pytest.raises(ValueError):
        AppConfig.load()


def test_config_loads_decimal_capital(monkeypatch):
    monkeypatch.setenv("MODE", "paper")
    monkeypatch.setenv("STARTING_CAPITAL", "200000")
    monkeypatch.setenv("DATABASE_URL", "postgresql://trader:test@localhost/trading")
    config = AppConfig.load()
    assert config.starting_capital == Decimal("200000")
