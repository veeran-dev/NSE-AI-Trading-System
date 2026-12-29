from decimal import Decimal

import pytest

from trader.risk import (
    AccountState,
    Limits,
    TradeRequest,
    check_risk,
    position_size,
)


D = Decimal


def limits(**overrides):
    values = {
        "risk_pct": D("0.5"),
        "daily_loss_limit_pct": D("2"),
        "max_open_positions": 3,
        "max_position_pct": D("33"),
        "max_positions_per_sector": 1,
        "min_target_stop_ratio": D("2"),
        "min_profit_cost_ratio": D("4"),
    }
    values.update(overrides)
    return Limits(**values)


def request(**overrides):
    values = {
        "symbol": "RELIANCE",
        "sector": "Energy",
        "side": "long",
        "entry": D("250"),
        "stop": D("246"),
        "target": D("258"),
        "size_factor": D("1"),
    }
    values.update(overrides)
    return TradeRequest(**values)


def account(**overrides):
    values = {
        "capital": D("200000"),
        "daily_loss": D("0"),
        "open_risk": D("0"),
        "open_positions": 0,
        "sector_positions": {},
        "open_symbols": frozenset(),
    }
    values.update(overrides)
    return AccountState(**values)


def estimate_cost(quantity, _request):
    return D("10")


def test_position_size_matches_readme_example():
    assert position_size(D("250"), D("246"), D("200000"), D("0.5"), D("1"), D("0")) == 250


def test_limits_load_strategy_risk_from_database_setting_names():
    settings = {
        "risk_pct.breakout": D("0.75"),
        "daily_loss_limit_pct": D("2"),
        "max_open_positions": D("3"),
        "max_position_pct": D("33"),
        "max_positions_per_sector": D("1"),
        "min_target_stop_ratio": D("2"),
        "min_profit_cost_ratio": D("4"),
    }

    loaded = Limits.from_settings(settings, "breakout")

    assert loaded.risk_pct == D("0.75")


def test_limits_report_missing_database_settings():
    with pytest.raises(ValueError, match="missing risk settings"):
        Limits.from_settings({}, "breakout")


def test_position_size_applies_half_risk_and_stock_value_cap():
    assert position_size(D("250"), D("246"), D("200000"), D("0.5"), D("0.5"), D("0")) == 125
    assert position_size(D("100"), D("99"), D("200000"), D("1"), D("1"), D("0")) == 660


def test_position_size_blocks_new_risk_over_daily_limit():
    assert position_size(D("250"), D("246"), D("200000"), D("0.5"), D("1"), D("3001")) == 0
    assert position_size(D("250"), D("246"), D("200000"), D("0.5"), D("1"), D("3000")) == 250


@pytest.mark.parametrize(
    "values",
    [
        (D("0"), D("1"), D("1000"), D("0.5"), D("1"), D("0")),
        (D("100"), D("100"), D("1000"), D("0.5"), D("1"), D("0")),
        (D("100"), D("99"), D("1000"), D("0.5"), D("0"), D("0")),
        (D("100"), D("99"), D("1000"), D("0.5"), D("1"), D("-1")),
    ],
)
def test_position_size_rejects_invalid_inputs(values):
    with pytest.raises(ValueError):
        position_size(*values)


def test_check_risk_approves_valid_long_and_short_requests():
    long_result = check_risk(request(), account(), limits(), estimate_cost)
    short_result = check_risk(
        request(
            side="short",
            entry=D("100"),
            stop=D("104"),
            target=D("92"),
        ),
        account(),
        limits(),
        estimate_cost,
    )

    assert long_result.approved
    assert long_result.quantity == 250
    assert long_result.amount_at_risk == D("1000")
    assert long_result.estimated_cost == D("10")
    assert short_result.approved
    assert short_result.quantity == 250


def test_check_risk_rejects_wrong_price_ordering():
    with pytest.raises(ValueError, match="long"):
        request(stop=D("251"))
    with pytest.raises(ValueError, match="short"):
        request(side="short", stop=D("249"))


@pytest.mark.parametrize(
    ("state", "failure"),
    [
        (account(open_positions=3), "max_open_positions"),
        (account(sector_positions={"Energy": 1}), "max_positions_per_sector"),
        (account(open_symbols=frozenset({"RELIANCE"})), "duplicate_open_position"),
        (account(daily_loss=D("3500")), "daily_loss_limit"),
    ],
)
def test_check_risk_blocks_account_limits(state, failure):
    result = check_risk(request(), state, limits(), estimate_cost)
    assert not result.approved
    assert failure in result.failed_rules


def test_check_risk_blocks_insufficient_reward_to_stop_ratio():
    result = check_risk(request(target=D("257")), account(), limits(), estimate_cost)
    assert not result.approved
    assert "target_stop_ratio" in result.failed_rules


def test_check_risk_blocks_insufficient_profit_to_cost_ratio():
    result = check_risk(
        request(),
        account(),
        limits(min_profit_cost_ratio=D("250")),
        lambda quantity, _trade: D("10") * quantity,
    )
    assert not result.approved
    assert "profit_cost_ratio" in result.failed_rules


def test_check_risk_reports_sizing_failure_when_position_limit_is_below_one_share():
    result = check_risk(
        request(entry=D("100000"), stop=D("99999"), target=D("100002")),
        account(),
        limits(),
        estimate_cost,
    )
    assert not result.approved
    assert result.quantity == 0
    assert "zero_quantity" in result.failed_rules


def test_pending_entries_count_towards_all_account_limits():
    from trader.risk import PendingEntry

    pending = PendingEntry("INFY", "Energy", D("100"), D("96"), 250)
    state = account(
        open_positions=2,
        open_risk=D("2100"),
        pending_entries=(pending,),
    )
    result = check_risk(request(), state, limits(), estimate_cost)
    assert {"max_open_positions", "max_positions_per_sector", "daily_loss_limit"} <= set(result.failed_rules)


def test_partially_filled_entry_is_not_counted_as_two_positions():
    from trader.risk import PendingEntry

    state = account(
        open_positions=1,
        open_symbols=frozenset({"INFY"}),
        sector_positions={"IT": 1},
        pending_entries=(PendingEntry("INFY", "IT", D("100"), D("96"), 10),),
    )
    result = check_risk(request(), state, limits(max_open_positions=2), estimate_cost)
    assert result.approved
