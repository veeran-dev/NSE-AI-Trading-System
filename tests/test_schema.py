from pathlib import Path


def test_initial_schema_contains_core_safety_constraints():
    source = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "0001_initial_schema.py"
    ).read_text()

    assert "one_active_live_run" in source
    assert "one_open_position" in source
    assert "one_live_entry" in source
    assert "kill_switch" in source
    assert "risk_check_id" in source
