"""PostgreSQL persistence for one run. No trading decisions are made here."""
from decimal import Decimal

from sqlalchemy import text


def _money(value):
    return value.quantize(Decimal("0.01"))


def load_settings(connection):
    return {name: value for name, value in connection.execute(text("SELECT name, value FROM settings"))}


def sync_instruments(connection, sectors):
    """Make sure every symbol exists with its sector. sectors: {symbol: sector name}."""
    for sector in sorted(set(sectors.values())):
        connection.execute(
            text("INSERT INTO sectors (name) VALUES (:name) ON CONFLICT (name) DO NOTHING"),
            {"name": sector},
        )
    for symbol, sector in sorted(sectors.items()):
        connection.execute(
            text("""
                INSERT INTO instruments (symbol, kind, sector_id)
                SELECT :symbol, 'stock', sector_id FROM sectors WHERE name = :sector
                ON CONFLICT (symbol) DO UPDATE SET sector_id = EXCLUDED.sector_id
            """),
            {"symbol": symbol, "sector": sector},
        )


class RunStore:
    """Writes one run's events as the engine produces them.

    With commit_each_event=True (paper) an order is on disk before the broker
    sees it. With False (backtest) each trading day is one transaction.
    """

    def __init__(self, connection, mode, starting_capital, code_version, notes=None,
                 commit_each_event=None):
        self.connection = connection
        self.commit_each_event = (mode != "backtest") if commit_each_event is None else commit_each_event
        self.run_id = self._one(
            """INSERT INTO runs (mode, code_version, starting_capital, notes)
               VALUES (:mode, :version, :capital, :notes) RETURNING run_id""",
            mode=mode, version=code_version, capital=starting_capital, notes=notes,
        )
        connection.commit()
        self._instruments = dict(self._rows("SELECT symbol, instrument_id FROM instruments"))
        self._strategies = dict(self._rows("SELECT name, strategy_id FROM strategies"))
        self._signals = {}       # entry client_order_id -> (signal_id, risk_check_id)
        self._latest = None      # ids for the decision just recorded
        self._positions = {}     # engine position id -> (position_id, signal_id)
        self._orders = {}        # client_order_id -> order_id

    @property
    def order_id_prefix(self):
        """Order IDs must stay unique across runs."""
        return "{}".format(self.run_id)

    def _rows(self, sql, **values):
        return [tuple(row) for row in self.connection.execute(text(sql), values)]

    def _one(self, sql, **values):
        return self.connection.execute(text(sql), values).scalar_one()

    def _run(self, sql, **values):
        self.connection.execute(text(sql), values)

    def _event_done(self):
        if self.commit_each_event:
            self.connection.commit()

    def decision(self, signal, result, at):
        signal_id = self._one(
            """INSERT INTO signals (run_id, instrument_id, strategy_id, horizon, side,
                                    entry_price, stop_price, target_price, created_at)
               VALUES (:run, :instrument, :strategy, :horizon, :side, :entry, :stop, :target, :at)
               RETURNING signal_id""",
            run=self.run_id, instrument=self._instruments[signal.symbol],
            strategy=self._strategies[signal.strategy], horizon=signal.horizon, side=signal.side,
            entry=signal.entry_price, stop=signal.stop_price, target=signal.target_price, at=at,
        )
        risk_check_id = self._one(
            """INSERT INTO risk_checks (signal_id, risk_pct, quantity, amount_at_risk, est_cost,
                                        approved, failed_rules, checked_at)
               VALUES (:signal, :risk, :quantity, :amount, :cost, :approved, :failed, :at)
               RETURNING risk_check_id""",
            signal=signal_id, risk=result.risk_pct, quantity=result.quantity,
            amount=result.amount_at_risk, cost=result.estimated_cost, approved=result.approved,
            failed=list(result.failed_rules), at=at,
        )
        self._latest = (signal_id, risk_check_id)
        self._event_done()

    def order_created(self, order, at):
        """Called before the order goes to the broker."""
        position_id = risk_check_id = None
        if order.purpose == "entry":
            signal_id, risk_check_id = self._latest
            self._signals[order.client_order_id] = self._latest
        else:
            position_id, signal_id = self._positions[order.position_id]
        self._orders[order.client_order_id] = self._one(
            """INSERT INTO orders (client_order_id, run_id, signal_id, position_id, purpose, side,
                                   order_type, quantity, limit_price, trigger_price, status,
                                   risk_check_id, created_at, updated_at)
               VALUES (:client, :run, :signal, :position, :purpose, :side, :type, :quantity,
                       :limit, :trigger, 'created', :risk, :at, :at)
               RETURNING order_id""",
            client=order.client_order_id, run=self.run_id, signal=signal_id, position=position_id,
            purpose=order.purpose, side=order.side, type=order.order_type, quantity=order.quantity,
            limit=order.limit_price, trigger=order.trigger_price, risk=risk_check_id, at=at,
        )
        self._event_done()

    def order_changed(self, item, at):
        if item.client_order_id not in self._orders:      # created inside the broker: square-off
            self.order_created(item.order, at)
        self._run(
            """UPDATE orders SET status = :status, status_message = :message, broker_order_id = :broker,
                      quantity = :quantity, limit_price = :limit, trigger_price = :trigger,
                      updated_at = :at
               WHERE order_id = :id""",
            status=item.status, message=item.status_message,
            broker="{}-{}".format(self.run_id, item.broker_order_id),
            quantity=item.quantity, limit=item.limit_price, trigger=item.trigger_price,
            at=at, id=self._orders[item.client_order_id],
        )
        self._event_done()

    def fill(self, fill, book):
        """Record a fill with its position, and the journal once it is closed."""
        order_id = self._orders[fill.client_order_id]
        if fill.purpose == "entry":
            signal_id, _ = self._signals[fill.client_order_id]
            position_id = self._one(
                """INSERT INTO positions (run_id, signal_id, instrument_id, side, open_quantity,
                                          avg_entry, current_stop, opened_at)
                   VALUES (:run, :signal, :instrument, :side, :quantity, :entry, :stop, :at)
                   RETURNING position_id""",
                run=self.run_id, signal=signal_id, instrument=self._instruments[fill.symbol],
                side=book.signal.side, quantity=fill.quantity, entry=fill.price,
                stop=book.stop, at=fill.timestamp,
            )
            self._positions[fill.position_id] = (position_id, signal_id)
            self._run("UPDATE orders SET position_id = :p WHERE order_id = :o", p=position_id, o=order_id)
        else:
            position_id, _ = self._positions[fill.position_id]
            self._run(
                """UPDATE positions SET open_quantity = :quantity, current_stop = :stop, closed_at = :closed
                   WHERE position_id = :id""",
                quantity=book.open_quantity, stop=book.stop, closed=book.closed_at, id=position_id,
            )
        self._run(
            """INSERT INTO fills (order_id, broker_trade_id, quantity, price, filled_at,
                                  charges, charge_adjustment)
               VALUES (:order, :trade, :quantity, :price, :at, :charges, :adjustment)
               ON CONFLICT (order_id, broker_trade_id) DO NOTHING""",
            order=order_id, trade=fill.order_id, quantity=fill.quantity, price=fill.price,
            at=fill.timestamp, charges=fill.charges, adjustment=fill.charge_adjustment,
        )
        if book.closed_at is not None:
            self._run(
                """INSERT INTO trade_journal (position_id, strategy_id, nifty_regime, stock_regime,
                                              gross_pnl, costs, planned_risk, exit_reason)
                   VALUES (:position, :strategy, :nifty, :stock, :gross, :costs, :risk, :reason)""",
                position=position_id, strategy=self._strategies[book.signal.strategy],
                nifty=book.signal.nifty_regime, stock=book.signal.stock_regime,
                gross=_money(book.gross_pnl), costs=book.costs,
                risk=book.planned_risk, reason=book.exit_reason,
            )
        self._event_done()

    def day_end(self, result):
        self._run(
            """INSERT INTO daily_pnl (run_id, day, realised, unrealised, costs, closing_capital, trading_stopped)
               VALUES (:run, :day, :realised, :unrealised, :costs, :capital, :stopped)
               ON CONFLICT (run_id, day) DO UPDATE SET
                   realised = EXCLUDED.realised, unrealised = EXCLUDED.unrealised,
                   costs = EXCLUDED.costs, closing_capital = EXCLUDED.closing_capital,
                   trading_stopped = EXCLUDED.trading_stopped""",
            run=self.run_id, day=result.day, realised=_money(result.realised),
            unrealised=_money(result.unrealised), costs=result.costs,
            capital=_money(result.closing_capital), stopped=result.trading_stopped,
        )
        self.connection.commit()

    def finish(self, error=None):
        """End the run. After an error, the unfinished day is discarded first."""
        if error is not None:
            self.connection.rollback()
            self._run(
                """INSERT INTO system_events (run_id, component, level, message)
                   VALUES (:run, 'engine', 'error', :message)""",
                run=self.run_id, message="{}: {}".format(type(error).__name__, error)[:2000],
            )
        self._run("UPDATE runs SET ended_at = now() WHERE run_id = :run", run=self.run_id)
        self.connection.commit()
