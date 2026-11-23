"""Unit tests for the monitoring rules. Tiny hand-made transactions, no database."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from amlens.core.exceptions import MonitoringError
from amlens.modules.monitoring import rules
from amlens.modules.monitoring.rules import RulesConfig

SEP = date(2022, 9, 1)


def _tx(*rows: tuple[str, int, str, int, str, float, str]) -> pd.DataFrame:
    """rows: (timestamp, from_bank, from_account, to_bank, to_account, amount, currency)."""
    records = [
        {
            "transaction_id": i,
            "ts": pd.Timestamp(ts),
            "from_bank": fb,
            "from_account": fa,
            "to_bank": tb,
            "to_account": ta,
            "amount_paid": amount,
            "payment_currency": cur,
            "amount_received": amount,
            "receiving_currency": cur,
        }
        for i, (ts, fb, fa, tb, ta, amount, cur) in enumerate(rows, start=1)
    ]
    return pd.DataFrame(records)


def _payments(sender: str, receivers: list[str], day: int, hour: int = 10) -> list[tuple]:  # type: ignore[type-arg]
    return [
        (f"2022-09-{day:02d} {hour}:{i:02d}", 1, sender, 2, r, 100.0, "Euro") for i, r in enumerate(receivers)
    ]


def _only(alerts: list[rules.AlertCandidate], rule_id: str) -> list[rules.AlertCandidate]:
    return [a for a in alerts if a.rule_id == rule_id]


# --- fan-out / fan-in -----------------------------------------------------------------------


def test_fan_out_rolling_window_catches_slow_fan() -> None:
    # 2 new receivers a day for 4 days: never 8 in one day, 8 in a 4-day window (notes 02 §5)
    rows = [p for d in range(4) for p in _payments("S", [f"r{d}a", f"r{d}b"], day=1 + d)]
    data = rules.prepare(_tx(*rows))

    one_day = rules.fan_out(data, window_days=1, min_receivers=8, first_day=SEP, last_day=date(2022, 9, 4))
    four_day = rules.fan_out(data, window_days=4, min_receivers=8, first_day=SEP, last_day=date(2022, 9, 4))

    assert one_day == []
    assert len(four_day) == 1
    alert = four_day[0]
    assert (alert.bank_id, alert.account_number, alert.metric) == (1, "S", 8.0)
    assert alert.window_start == datetime(2022, 9, 1, tzinfo=UTC)
    assert alert.window_end == datetime(2022, 9, 5, tzinfo=UTC)  # exclusive
    assert alert.transaction_ids == tuple(range(1, 9))


def test_fan_out_counts_distinct_receivers_not_payments() -> None:
    rows = _payments("S", ["same"] * 10, day=1)  # 10 payments, 1 receiver
    data = rules.prepare(_tx(*rows))
    assert rules.fan_out(data, 1, 2, SEP, SEP) == []


def test_fan_out_receiver_is_bank_plus_account() -> None:
    # account number "X" at two different banks = two receivers
    rows = [
        ("2022-09-01 10:00", 1, "S", 2, "X", 10.0, "Euro"),
        ("2022-09-01 11:00", 1, "S", 3, "X", 10.0, "Euro"),
    ]
    data = rules.prepare(_tx(*rows))
    assert len(rules.fan_out(data, 1, 2, SEP, SEP)) == 1


def test_overlapping_rolling_windows_merge_into_one_alert() -> None:
    # 10 receivers on Sep 1 -> every 4-day window ending Sep 1..4 is over the threshold.
    # That's one scheme, so it must be ONE alert covering all those windows.
    rows = _payments("S", [f"r{i}" for i in range(10)], day=1)
    data = rules.prepare(_tx(*rows))
    alerts = rules.fan_out(data, 4, 10, SEP, date(2022, 9, 4))
    assert len(alerts) == 1
    assert alerts[0].window_start == datetime(2022, 8, 29, tzinfo=UTC)  # first window's first day
    assert alerts[0].window_end == datetime(2022, 9, 5, tzinfo=UTC)  # last window's end
    assert alerts[0].transaction_ids == tuple(range(1, 11))


def test_separate_schemes_stay_separate_alerts() -> None:
    # same account, fans on Sep 1 and Sep 9: windows don't overlap -> two alerts
    rows = _payments("S", [f"a{i}" for i in range(10)], day=1) + _payments(
        "S", [f"b{i}" for i in range(10)], day=9
    )
    data = rules.prepare(_tx(*rows))
    alerts = rules.fan_out(data, 2, 10, SEP, date(2022, 9, 10))
    assert len(alerts) == 2
    assert alerts[0].transaction_ids == tuple(range(1, 11))
    assert alerts[1].transaction_ids == tuple(range(11, 21))


def test_fan_out_only_reports_windows_ending_in_range() -> None:
    rows = _payments("S", [f"r{i}" for i in range(10)], day=1)
    data = rules.prepare(_tx(*rows))
    # Sep 1 activity is look-back history here; windows ending Sep 3-4 still contain it
    alerts = rules.fan_out(data, 4, 10, date(2022, 9, 3), date(2022, 9, 4))
    assert [a.window_end.day for a in alerts] == [5]


def test_fan_in_mirrors_fan_out() -> None:
    rows = [(f"2022-09-01 10:0{i}", 1, f"s{i}", 2, "COLLECTOR", 50.0, "Euro") for i in range(5)]
    data = rules.prepare(_tx(*rows))
    alerts = rules.fan_in(data, 1, 5, SEP, SEP)
    assert [(a.bank_id, a.account_number, a.metric) for a in alerts] == [(2, "COLLECTOR", 5.0)]


def test_self_transfers_are_ignored() -> None:
    rows = [(f"2022-09-01 10:0{i}", 1, "S", 1, "S", 10.0, "Euro") for i in range(5)]
    data = rules.prepare(_tx(*rows))
    assert data.empty


# --- pass-through ---------------------------------------------------------------------------


def test_pass_through_needs_forwarding_ratio_and_window() -> None:
    rows = [
        ("2022-09-01 09:00", 1, "A", 2, "MULE", 1000.0, "Euro"),  # 1: in
        ("2022-09-01 15:00", 2, "MULE", 3, "B", 970.0, "Euro"),  # 2: 97% out after 6h -> hit
        ("2022-09-02 09:00", 1, "A", 2, "QUIET", 1000.0, "Euro"),  # 3: in
        ("2022-09-06 09:00", 2, "QUIET", 3, "B", 990.0, "Euro"),  # 4: out after 4 days -> too late
        ("2022-09-02 09:00", 1, "A", 2, "SAVER", 1000.0, "Euro"),  # 5: in
        ("2022-09-02 10:00", 2, "SAVER", 3, "B", 100.0, "Euro"),  # 6: forwards 10% -> no
    ]
    data = rules.prepare(_tx(*rows))
    alerts = rules.pass_through(
        data, window_hours=48, min_ratio=0.95, first_day=SEP, last_day=date(2022, 9, 2)
    )
    assert [(a.account_number, a.transaction_ids) for a in alerts] == [("MULE", (1, 2))]


def test_pass_through_requires_same_currency() -> None:
    rows = [
        ("2022-09-01 09:00", 1, "A", 2, "M", 1000.0, "Euro"),
        ("2022-09-01 10:00", 2, "M", 3, "B", 990.0, "Yen"),
    ]
    data = rules.prepare(_tx(*rows))
    assert rules.pass_through(data, 48, 0.95, SEP, SEP) == []


# --- structuring ----------------------------------------------------------------------------


def test_structuring_band_is_low_inclusive_high_exclusive() -> None:
    rows = [
        ("2022-09-01 09:00", 1, "S", 2, "X", 9000.0, "US Dollar"),  # in band
        ("2022-09-01 10:00", 1, "S", 2, "Y", 9999.99, "US Dollar"),  # in band
        ("2022-09-01 11:00", 1, "S", 2, "Z", 10000.0, "US Dollar"),  # at the limit -> out
        ("2022-09-01 12:00", 1, "S", 2, "W", 9500.0, "Euro"),  # other currency -> out
    ]
    data = rules.prepare(_tx(*rows))
    alerts = rules.structuring(data, "US Dollar", 9000.0, 10000.0, 2, SEP, SEP)
    assert [(a.metric, a.transaction_ids) for a in alerts] == [(2.0, (1, 2))]


# --- run_rules ------------------------------------------------------------------------------


def test_run_rules_combines_all_rules() -> None:
    rows = _payments("S", [f"r{i}" for i in range(10)], day=1)
    alerts = rules.run_rules(_tx(*rows), RulesConfig(), SEP, SEP)
    assert {a.rule_id for a in alerts} == {rules.R1_FAN_OUT}


def test_run_rules_rejects_bad_input() -> None:
    with pytest.raises(MonitoringError, match="missing columns"):
        rules.run_rules(pd.DataFrame({"ts": []}), RulesConfig(), SEP, SEP)
    with pytest.raises(MonitoringError, match="before"):
        rules.run_rules(_tx(), RulesConfig(), date(2022, 9, 2), SEP)


def test_lookback_and_lookahead_follow_config() -> None:
    config = RulesConfig(fan_out_window_days=4, fan_in_window_days=1, pass_through_window_hours=48)
    assert rules.lookback_days(config) == 3
    assert rules.lookahead_hours(config) == 48


def test_config_is_frozen_and_validated() -> None:
    with pytest.raises(ValueError):
        RulesConfig(fan_out_min_receivers=1)
    config = RulesConfig()
    with pytest.raises(ValueError):
        config.version = "hacked"  # type: ignore[misc]
