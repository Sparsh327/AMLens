"""Features for the XGBoost risk scorer (features-v1): transactions in, one row per sender-day out.

Ported from notebooks/04_scoring_features.ipynb (evidence, toy checks and signal analysis there).
The SAME code builds the training table and scores new days, so training and production can't
drift apart (training/serving skew).

- One row = one sender account on one day, scored at the END of that day.
- Point-in-time: the row for day d uses only transactions up to 23:59 on day d.
  tests/test_scoring_features.py::test_no_leakage proves it.
- Labels are never read here.
- Amounts are float, converted to USD (fx.py): features are analysis, not money (CLAUDE.md §5).

features-v1 is frozen. Changing any feature or threshold means a new FEATURES_VERSION.
"""

from datetime import date

import numpy as np
import pandas as pd

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring.fx import to_usd

FEATURES_VERSION = "features-v1"

TX_COLUMNS = (
    "transaction_id",
    "ts",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_paid",
    "payment_currency",
    "receiving_currency",
    "payment_format",
)
KEY = ["sender", "day"]  # one feature row = one sender account on one day

WINDOW_DAYS = 4  # the n_*_4d features: the 4 days ending on the scored day
INFLOW_LOOKBACK = pd.Timedelta(days=7)  # hours_since_inflow looks back at most 7 days
HISTORY_DAYS = 7  # the input must start this many days before the first scored day

FORMATS = ["ACH", "Cash", "Bitcoin", "Cheque", "Credit Card", "Wire"]

# The rule flags use the rules-v1 thresholds (src/amlens/modules/monitoring/rules.py), copied on
# purpose: features-v1 must not change when a later rules version changes.
FAN_OUT_MIN_RECEIVERS = 10
FAN_IN_MIN_SENDERS = 5
STRUCTURING_CURRENCY = "US Dollar"
STRUCTURING_LOW, STRUCTURING_HIGH = 9_000.0, 10_000.0
STRUCTURING_MIN_COUNT = 2

# The model sees exactly these columns, in exactly this order.
FEATURE_COLUMNS: tuple[str, ...] = (
    "n_out",
    "n_receivers",
    "usd_out_sum",
    "usd_out_max",
    "usd_out_median",
    "share_cross_bank",
    "share_ach",
    "share_cash",
    "share_bitcoin",
    "share_cheque",
    "share_credit_card",
    "share_wire",
    "n_formats",
    "n_currencies_out",
    "share_cross_currency",
    "n_structuring",
    "n_in",
    "n_senders",
    "usd_in_sum",
    "flow_ratio",
    "n_receivers_4d",
    "n_out_4d",
    "days_active_4d",
    "hours_since_inflow",
    "r1_fan_out",
    "r2_fan_in",
    "r4_structuring",
)


def build_features(tx: pd.DataFrame, first_day: date, last_day: date) -> pd.DataFrame:
    """Features for every account that sent money on a day in [first_day, last_day].

    `tx` must start HISTORY_DAYS before first_day (the look-back windows) and may end at
    last_day: nothing later is needed or used. Returns index (sender, day), FEATURE_COLUMNS
    as float; NaN means "unknown" (e.g. no inflow to measure from) and XGBoost handles it.
    """
    if last_day < first_day:
        raise ScoringError(f"last_day {last_day} is before first_day {first_day}")
    data = prepare(tx)
    f = _out_today(data)
    f = f.join(_formats(data)).join(_currencies(data)).join(_in_today(data, f.index))
    f["flow_ratio"] = (f["usd_out_sum"] / f["usd_in_sum"]).replace(np.inf, np.nan)  # nothing in -> unknown
    f = f.join(_lookback(data), how="left").join(_since_inflow(data), how="left")
    f["r1_fan_out"] = f["n_receivers_4d"] >= FAN_OUT_MIN_RECEIVERS
    f["r2_fan_in"] = f["n_senders"] >= FAN_IN_MIN_SENDERS
    f["r4_structuring"] = f["n_structuring"] >= STRUCTURING_MIN_COUNT
    f = f.loc[:, list(FEATURE_COLUMNS)].astype(float)
    days = f.index.get_level_values("day")
    return f[(days >= pd.Timestamp(first_day)) & (days <= pd.Timestamp(last_day))].sort_index()


def prepare(tx: pd.DataFrame) -> pd.DataFrame:
    """Check columns, drop self-transfers, add day / sender / receiver / usd."""
    missing = set(TX_COLUMNS) - set(tx.columns)
    if missing:
        raise ScoringError(f"transactions are missing columns: {sorted(missing)}")
    self_transfer = (tx["from_bank"] == tx["to_bank"]) & (tx["from_account"] == tx["to_account"])
    data = tx.loc[~self_transfer, list(TX_COLUMNS)].copy()
    for col in ["payment_currency", "receiving_currency", "payment_format"]:
        data[col] = data[col].astype(str)
    data["day"] = data["ts"].dt.normalize()  # midnight of that day; stays a datetime, so day + 1 day works
    data["sender"] = data["from_bank"].astype(str) + ":" + data["from_account"].astype(str)
    data["receiver"] = data["to_bank"].astype(str) + ":" + data["to_account"].astype(str)
    data["usd"] = to_usd(data["amount_paid"], data["payment_currency"])  # one currency, so amounts add up
    return data


def _out_today(tx: pd.DataFrame) -> pd.DataFrame:
    """What the account sent today: counts, amounts, share going to other banks."""
    tx = tx.assign(cross_bank=tx["from_bank"] != tx["to_bank"])
    return tx.groupby(KEY).agg(
        n_out=("transaction_id", "size"),
        n_receivers=("receiver", "nunique"),
        usd_out_sum=("usd", "sum"),
        usd_out_max=("usd", "max"),
        usd_out_median=("usd", "median"),
        share_cross_bank=("cross_bank", "mean"),  # mean of True/False = share of True
    )


def _formats(tx: pd.DataFrame) -> pd.DataFrame:
    """Share of each payment format per sender-day, plus how many formats were used."""
    shares = pd.crosstab([tx["sender"], tx["day"]], tx["payment_format"], normalize="index")
    shares = shares.reindex(columns=FORMATS, fill_value=0.0)  # a format nobody used -> 0.0 column
    shares.columns = ["share_" + c.lower().replace(" ", "_") for c in shares.columns]
    shares["n_formats"] = tx.groupby(KEY)["payment_format"].nunique()
    return shares


def _currencies(tx: pd.DataFrame) -> pd.DataFrame:
    """Distinct currencies, share of cross-currency payments, count in the R4 structuring band."""
    tx = tx.assign(
        cross_currency=tx["payment_currency"] != tx["receiving_currency"],
        in_band=(tx["payment_currency"] == STRUCTURING_CURRENCY)
        & tx["amount_paid"].between(STRUCTURING_LOW, STRUCTURING_HIGH, inclusive="left"),
    )
    return tx.groupby(KEY).agg(
        n_currencies_out=("payment_currency", "nunique"),
        share_cross_currency=("cross_currency", "mean"),
        n_structuring=("in_band", "sum"),
    )


def _in_today(tx: pd.DataFrame, index: pd.Index) -> pd.DataFrame:
    """Inflows on the same day, for the sender-days in `index`."""
    inc = tx.groupby(["receiver", "day"]).agg(
        n_in=("transaction_id", "size"), n_senders=("sender", "nunique"), usd_in_sum=("usd", "sum")
    )
    inc.index.names = KEY  # the receiver here is the same account as the sender in our table
    return inc.reindex(index).fillna(0)  # "received nothing" is a real, known 0


def _lookback(tx: pd.DataFrame) -> pd.DataFrame:
    """Counts over the WINDOW_DAYS days ending on each day (each payment copied into its windows)."""
    base = tx[["sender", "receiver", "day"]]
    copies = [base.assign(end=base["day"] + pd.Timedelta(days=k)) for k in range(WINDOW_DAYS)]
    win = pd.concat(copies, ignore_index=True)
    out = win.groupby(["sender", "end"]).agg(
        n_receivers_4d=("receiver", "nunique"),
        n_out_4d=("receiver", "size"),
        days_active_4d=("day", "nunique"),
    )
    out.index.names = KEY  # the window's end day is the day we score
    return out


def _since_inflow(tx: pd.DataFrame) -> pd.Series:
    """Hours from the latest EARLIER inflow (max 7 days back) to the day's first outflow. NaN if none."""
    first_out = tx.groupby(KEY)["ts"].min().reset_index().sort_values("ts")  # columns: sender, day, ts
    inflows = (
        tx[["receiver", "ts"]]
        .rename(columns={"receiver": "sender", "ts": "t_in"})  # the same account, seen as receiver
        .sort_values("t_in")
    )
    m = pd.merge_asof(
        first_out,
        inflows,
        left_on="ts",
        right_on="t_in",
        by="sender",
        direction="backward",  # the latest inflow BEFORE the outflow; "forward" would leak the future
        allow_exact_matches=False,
        tolerance=INFLOW_LOOKBACK,
    )
    m["hours_since_inflow"] = (m["ts"] - m["t_in"]).dt.total_seconds() / 3600
    return m.set_index(KEY)["hours_since_inflow"]
