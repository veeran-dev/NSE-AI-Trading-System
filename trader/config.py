from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import os


@dataclass(frozen=True)
class AppConfig:
    mode: str
    starting_capital: Decimal
    database_url: str

    @classmethod
    def load(cls) -> "AppConfig":
        mode = os.getenv("MODE", "paper").strip().lower()
        if mode not in {"backtest", "paper", "live"}:
            raise ValueError("MODE must be backtest, paper, or live")

        raw_capital = os.getenv("STARTING_CAPITAL", "200000")
        try:
            starting_capital = Decimal(raw_capital)
        except InvalidOperation as exc:
            raise ValueError("STARTING_CAPITAL must be a decimal") from exc
        if starting_capital <= 0:
            raise ValueError("STARTING_CAPITAL must be greater than zero")

        database_url = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://trader:change-me@localhost:5432/trading",
        )
        if not database_url:
            raise ValueError("DATABASE_URL is required")

        return cls(
            mode=mode,
            starting_capital=starting_capital,
            database_url=database_url,
        )
