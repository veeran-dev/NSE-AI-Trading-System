"""Run one backtest and save every decision, order, fill and result."""
from trader.brokers.simulated import SimulatedBroker
from trader.engine import BacktestEngine
from trader.portfolio import Portfolio, RiskGate
from trader.store import RunStore, load_settings, sync_instruments


def run_backtest(db_engine, candles, signal_for, sectors, costs, starting_capital,
                 code_version, entry_allowed=None, notes=None):
    """candles: iterable in time order. Returns (run_id, portfolio)."""
    with db_engine.connect() as connection:
        sync_instruments(connection, sectors)
        settings = load_settings(connection)
        store = RunStore(connection, "backtest", starting_capital, code_version, notes)
        try:
            portfolio = Portfolio(starting_capital, settings["daily_loss_limit_pct"])
            engine = BacktestEngine(
                SimulatedBroker(costs, order_id_prefix=store.order_id_prefix),
                signal_for=signal_for,
                check_signal=RiskGate(portfolio, settings, sectors, costs),
                entry_allowed=entry_allowed,
                portfolio=portfolio,
                store=store,
                order_id_prefix=store.order_id_prefix,
            )
            engine.run(candles)
        except Exception as error:
            store.finish(error)
            raise
        store.finish()
        return store.run_id, portfolio
