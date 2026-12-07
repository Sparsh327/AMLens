"""Unit tests for the scorer features (features-v1). Hand-checkable toy data + leakage tests, no database.

The toy is the one from notebooks/04_scoring_features.ipynb, so every expected value can be
worked out by hand there.
"""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring import features
from amlens.modules.scoring.features import FEATURE_COLUMNS, HISTORY_DAYS, build_features

SEP_1, SEP_10 = date(2022, 9, 1), date(2022, 9, 10)

# (time, from_bank, from_account, to_bank, to_account, amount_paid, paid_in, received_in, format)
TOY_ROWS = [
    ("2022-09-01 07:00", 2, "X", 1, "A", 1000.0, "US Dollar", "US Dollar", "Cash"),
    ("2022-09-01 08:00", 1, "A", 2, "X", 100.0, "US Dollar", "US Dollar", "ACH"),
    ("2022-09-01 09:00", 1, "A", 2, "Y", 200.0, "Euro", "Euro", "Cheque"),
    ("2022-09-01 10:00", 1, "A", 1, "Z", 9500.0, "US Dollar", "US Dollar", "ACH"),
    ("2022-09-01 11:00", 1, "A", 3, "X", 9900.0, "US Dollar", "Euro", "ACH"),
    ("2022-09-02 12:00", 2, "B", 1, "A", 500.0, "US Dollar", "US Dollar", "Cash"),
    ("2022-09-03 10:00", 1, "A", 2, "W", 50.0, "US Dollar", "US Dollar", "Credit Card"),
    ("2022-09-04 09:00", 3, "C", 2, "X", 70.0, "US Dollar", "US Dollar", "Wire"),
    ("2022-09-04 10:00", 1, "A", 2, "X", 60.0, "US Dollar", "US Dollar", "Credit Card"),
]


def _tx(rows: list[tuple[str, int, str, int, str, float, str, str, str]]) -> pd.DataFrame:
    df = pd.DataFrame([r[1:] for r in rows], columns=list(features.TX_COLUMNS[2:]))  # after id, ts
    df.insert(0, "ts", pd.to_datetime([r[0] for r in rows]))
    df.insert(0, "transaction_id", range(1, len(rows) + 1))
    return df


@pytest.fixture
def toy() -> pd.DataFrame:
    return build_features(_tx(TOY_ROWS), SEP_1, SEP_10)


def _row(f: pd.DataFrame, sender: str, day: str) -> pd.Series:
    return f.loc[(sender, pd.Timestamp(day))]


def test_shape_and_column_order(toy: pd.DataFrame) -> None:
    assert toy.shape == (6, 27)  # 6 sender-days in the toy
    assert tuple(toy.columns) == FEATURE_COLUMNS
    assert all(pd.api.types.is_float_dtype(t) for t in toy.dtypes)


def test_what_was_sent_today(toy: pd.DataFrame) -> None:
    a = _row(toy, "1:A", "2022-09-01")
    assert (a["n_out"], a["n_receivers"], a["share_cross_bank"]) == (4, 4, 0.75)
    assert a["usd_out_sum"] == pytest.approx(100 + 200 * 1.171783 + 9500 + 9900)  # Euro converted to USD


def test_formats_and_currencies(toy: pd.DataFrame) -> None:
    a = _row(toy, "1:A", "2022-09-01")
    assert (a["share_ach"], a["share_cheque"], a["share_cash"], a["n_formats"]) == (0.75, 0.25, 0, 2)
    assert (a["n_currencies_out"], a["share_cross_currency"], a["n_structuring"]) == (2, 0.25, 2)
    assert _row(toy, "3:C", "2022-09-04")["share_wire"] == 1.0


def test_money_in_same_day_is_zero_not_missing(toy: pd.DataFrame) -> None:
    assert tuple(_row(toy, "1:A", "2022-09-01")[["n_in", "n_senders", "usd_in_sum"]]) == (1, 1, 1000)
    assert tuple(_row(toy, "1:A", "2022-09-03")[["n_in", "usd_in_sum"]]) == (0, 0)  # nothing in: a real 0
    assert _row(toy, "2:X", "2022-09-01")["usd_in_sum"] == 100  # inflow later the same day still counts


def test_four_day_window(toy: pd.DataFrame) -> None:
    cols = ["n_receivers_4d", "n_out_4d", "days_active_4d"]
    assert tuple(_row(toy, "1:A", "2022-09-01")[cols]) == (4, 4, 1)
    assert tuple(_row(toy, "1:A", "2022-09-04")[cols]) == (5, 6, 3)  # 2:X was paid twice


def test_hours_since_inflow_looks_backward_only(toy: pd.DataFrame) -> None:
    assert _row(toy, "1:A", "2022-09-01")["hours_since_inflow"] == 1.0  # in 07:00, first out 08:00
    assert _row(toy, "1:A", "2022-09-04")["hours_since_inflow"] == 46.0  # in Sep 2 12:00
    assert np.isnan(_row(toy, "2:X", "2022-09-01")["hours_since_inflow"])  # its inflow came AFTER


def test_rule_flags_and_flow_ratio(toy: pd.DataFrame) -> None:
    a = _row(toy, "1:A", "2022-09-01")
    assert (a["r1_fan_out"], a["r2_fan_in"], a["r4_structuring"]) == (0, 0, 1)
    assert a["flow_ratio"] == pytest.approx(a["usd_out_sum"] / 1000)
    assert np.isnan(_row(toy, "1:A", "2022-09-03")["flow_ratio"])  # nothing came in: unknown, not infinity


def test_only_requested_days_are_returned() -> None:
    f = build_features(_tx(TOY_ROWS), date(2022, 9, 3), date(2022, 9, 4))
    assert sorted({d.day for d in f.index.get_level_values("day")}) == [3, 4]


def test_missing_columns_raise() -> None:
    with pytest.raises(ScoringError, match="payment_format"):
        build_features(_tx(TOY_ROWS).drop(columns="payment_format"), SEP_1, SEP_10)


# --- leakage: the most important tests in this file ------------------------------------------


def _random_tx(seed: int = 7, n: int = 3_000) -> pd.DataFrame:
    """Seeded random payments between 40 accounts over Sep 1-10, with mixed formats and currencies."""
    rng = np.random.default_rng(seed)
    accounts = [(1 + i % 3, f"acc{i}") for i in range(40)]  # (bank, account)
    pick = rng.integers(0, len(accounts), size=(n, 2))
    currencies = ["US Dollar", "Euro", "Yen"]
    rows = [
        (
            (pd.Timestamp("2022-09-01") + pd.Timedelta(minutes=int(m))).strftime("%Y-%m-%d %H:%M"),
            *accounts[s],
            *accounts[r],
            float(rng.choice([50.0, 950.0, 9500.0, 25_000.0])),
            currencies[int(rng.integers(3))],
            currencies[int(rng.integers(3))],
            features.FORMATS[int(rng.integers(len(features.FORMATS)))],
        )
        for m, (s, r) in zip(rng.integers(0, 10 * 24 * 60, size=n), pick, strict=True)
    ]
    return _tx(rows)


@pytest.mark.parametrize("day", [3, 5, 8])
def test_no_leakage(day: int) -> None:
    """Features for day d built WITHOUT the future must equal the ones built with all 10 days."""
    tx = _random_tx()
    d = date(2022, 9, day)
    future_cut = tx[tx["ts"] < pd.Timestamp(d) + pd.Timedelta(days=1)]
    pd.testing.assert_frame_equal(build_features(future_cut, d, d), build_features(tx, d, d))


@pytest.mark.parametrize("day", [8, 10])
def test_history_days_is_enough(day: int) -> None:
    """Loading HISTORY_DAYS before the scored day gives the same features as loading everything."""
    tx = _random_tx()
    d = date(2022, 9, day)
    short = tx[tx["ts"] >= pd.Timestamp(d) - pd.Timedelta(days=HISTORY_DAYS)]
    pd.testing.assert_frame_equal(build_features(short, d, d), build_features(tx, d, d))
