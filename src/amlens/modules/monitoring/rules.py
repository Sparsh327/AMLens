"""Transaction-monitoring rules (PRD F2). Pure functions: transactions DataFrame in, alert candidates out.

Evidence for every rule and threshold: notebooks/02_rules_fan_out.ipynb, notebooks/03_rules_more.ipynb.
Design: docs/decisions/0002-rules-engine.md.

- R1 fan-out        sender pays >= N distinct accounts in a rolling W-day window
- R2 fan-in         account receives from >= N distinct accounts in a rolling W-day window
- R3 pass-through   an inflow is followed within H hours by an outflow forwarding >= ratio of it
- R4 structuring    >= N payments just under a reporting limit in one day

Rules never see labels. Amounts are float here: rules only compare and divide them, and
alerts don't store amounts (CLAUDE.md §5 allows float for analysis, kept separate).
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import cast

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from amlens.core.exceptions import MonitoringError

TX_COLUMNS = (
    "transaction_id",
    "ts",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_paid",
    "payment_currency",
    "amount_received",
    "receiving_currency",
)

R1_FAN_OUT = "R1_FAN_OUT"
R2_FAN_IN = "R2_FAN_IN"
R3_PASS_THROUGH = "R3_PASS_THROUGH"
R4_STRUCTURING = "R4_STRUCTURING"


class RulesConfig(BaseModel):
    """All thresholds in one versioned object. Changing any value means bumping `version`."""

    model_config = ConfigDict(frozen=True)

    version: str = "rules-v1"
    fan_out_window_days: int = Field(default=4, ge=1)
    fan_out_min_receivers: int = Field(default=10, ge=2)
    fan_in_window_days: int = Field(default=1, ge=1)
    fan_in_min_senders: int = Field(default=5, ge=2)
    pass_through_window_hours: int = Field(default=48, ge=1)
    pass_through_min_ratio: float = Field(default=0.95, gt=0, le=1)
    structuring_currency: str = "US Dollar"
    structuring_low: float = 9_000.0
    structuring_high: float = 10_000.0
    structuring_min_count: int = Field(default=2, ge=1)


@dataclass(frozen=True)
class AlertCandidate:
    """One alert, before it is stored. Times are UTC; window_end is exclusive."""

    rule_id: str
    bank_id: int
    account_number: str
    window_start: datetime
    window_end: datetime
    metric: float  # the value that crossed the threshold (receivers, senders, pairs, payments)
    transaction_ids: tuple[int, ...]  # ALL evidence (warehouse transaction_id), sorted


def run_rules(tx: pd.DataFrame, config: RulesConfig, first_day: date, last_day: date) -> list[AlertCandidate]:
    """Evaluate every rule for alerts whose window ENDS on a day in [first_day, last_day].

    `tx` must also contain the look-back history (fan-out needs W-1 earlier days) and,
    for pass-through, the hours after last_day. See `lookback_days` / `lookahead_hours`.
    """
    if last_day < first_day:
        raise MonitoringError(f"last_day {last_day} is before first_day {first_day}")
    data = prepare(tx)
    return [
        *fan_out(data, config.fan_out_window_days, config.fan_out_min_receivers, first_day, last_day),
        *fan_in(data, config.fan_in_window_days, config.fan_in_min_senders, first_day, last_day),
        *pass_through(
            data, config.pass_through_window_hours, config.pass_through_min_ratio, first_day, last_day
        ),
        *structuring(
            data,
            config.structuring_currency,
            config.structuring_low,
            config.structuring_high,
            config.structuring_min_count,
            first_day,
            last_day,
        ),
    ]


def lookback_days(config: RulesConfig) -> int:
    """How many days before first_day the input must start."""
    return max(config.fan_out_window_days, config.fan_in_window_days) - 1


def lookahead_hours(config: RulesConfig) -> int:
    """How many hours after last_day the input must reach (pass-through looks forward)."""
    return config.pass_through_window_hours


def prepare(tx: pd.DataFrame) -> pd.DataFrame:
    """Check columns, drop self-transfers (not counterparties, notebook 01 §5.3), add `day`."""
    missing = set(TX_COLUMNS) - set(tx.columns)
    if missing:
        raise MonitoringError(f"transactions are missing columns: {sorted(missing)}")
    self_transfer = (tx["from_bank"] == tx["to_bank"]) & (tx["from_account"] == tx["to_account"])
    data = tx.loc[~self_transfer, list(TX_COLUMNS)].copy()
    data["payment_currency"] = data["payment_currency"].astype(str)
    data["receiving_currency"] = data["receiving_currency"].astype(str)
    data["day"] = data["ts"].dt.normalize()
    return data


def fan_out(
    data: pd.DataFrame, window_days: int, min_receivers: int, first_day: date, last_day: date
) -> list[AlertCandidate]:
    return _fan(data, R1_FAN_OUT, ("from_bank", "from_account"), ("to_bank", "to_account"),
                window_days, min_receivers, first_day, last_day)  # fmt: skip


def fan_in(
    data: pd.DataFrame, window_days: int, min_senders: int, first_day: date, last_day: date
) -> list[AlertCandidate]:
    return _fan(data, R2_FAN_IN, ("to_bank", "to_account"), ("from_bank", "from_account"),
                window_days, min_senders, first_day, last_day)  # fmt: skip


def _fan(
    data: pd.DataFrame,
    rule_id: str,
    account: tuple[str, str],
    counterparty: tuple[str, str],
    window_days: int,
    min_count: int,
    first_day: date,
    last_day: date,
) -> list[AlertCandidate]:
    """Distinct counterparties per (account, rolling window). Shared by fan-out and fan-in.

    Rolling window trick (docs/notes/archive/02-rules-more.ipynb §5): copy every transaction
    into the W windows it belongs to (window end = its day + 0..W-1), then one groupby counts
    every window at once.
    """
    base = pd.DataFrame(
        {
            "bank": data[account[0]],
            "acct": data[account[1]],
            # (bank, account) -> one int: cheaper than strings when copied W times
            "cp": data.groupby(list(counterparty), sort=False).ngroup(),
            "day": data["day"],
            "tx": data["transaction_id"],
        }
    )
    first, last = pd.Timestamp(first_day), pd.Timestamp(last_day)
    copies = pd.concat([base.assign(end=base["day"] + pd.Timedelta(days=k)) for k in range(window_days)])
    copies = copies[(copies["end"] >= first) & (copies["end"] <= last)]

    counts = copies.groupby(["bank", "acct", "end"], sort=False)["cp"].nunique()
    hits = counts[counts >= min_count].rename("metric").reset_index()
    if hits.empty:
        return []
    episodes = _merge_overlapping(hits, window_days)

    # Evidence = every transaction of the account inside the episode's days
    span = base.merge(episodes[["bank", "acct", "start", "last_end"]], on=["bank", "acct"])
    span = span[(span["day"] >= span["start"]) & (span["day"] <= span["last_end"])]
    ids: dict[tuple[int, str, pd.Timestamp], tuple[int, ...]] = {}
    for key, group in span.groupby(["bank", "acct", "start"], sort=False)["tx"]:
        bank, acct, start = cast(tuple[int, str, pd.Timestamp], key)
        ids[(int(bank), str(acct), pd.Timestamp(start))] = tuple(sorted({int(t) for t in group}))

    alerts = []
    for bank, acct, start, last_end, metric in zip(
        episodes["bank"].astype(int).tolist(),
        episodes["acct"].astype(str).tolist(),
        episodes["start"].tolist(),
        episodes["last_end"].tolist(),
        episodes["metric"].astype(float).tolist(),
        strict=True,
    ):
        alerts.append(
            AlertCandidate(
                rule_id=rule_id,
                bank_id=bank,
                account_number=acct,
                window_start=_utc(pd.Timestamp(start)),
                window_end=_utc(pd.Timestamp(last_end) + pd.Timedelta(days=1)),
                metric=metric,
                transaction_ids=ids[(bank, acct, pd.Timestamp(start))],
            )
        )
    return alerts


def _merge_overlapping(hits: pd.DataFrame, window_days: int) -> pd.DataFrame:
    """Rolling windows overlap, so one scheme fires on several consecutive days. Merge the
    hits of one account whose windows overlap into ONE alert (an "episode") covering all of
    them. Dropping the repeats instead would hide the later days of the scheme.

    Returns one row per episode: bank, acct, start (first window's first day),
    last_end (last window's last day), metric (the highest count in the episode).
    """
    hits = hits.sort_values(["bank", "acct", "end"]).reset_index(drop=True)
    same_account = (hits["bank"] == hits["bank"].shift()) & (hits["acct"] == hits["acct"].shift())
    overlaps = (hits["end"] - hits["end"].shift()) < pd.Timedelta(days=window_days)
    hits["episode"] = (~(same_account & overlaps)).cumsum()
    episodes = hits.groupby("episode").agg(
        bank=("bank", "first"), acct=("acct", "first"), first_end=("end", "min"),
        last_end=("end", "max"), metric=("metric", "max"),
    )  # fmt: skip
    episodes["start"] = episodes["first_end"] - pd.Timedelta(days=window_days - 1)
    return episodes.reset_index(drop=True)


def pass_through(
    data: pd.DataFrame, window_hours: int, min_ratio: float, first_day: date, last_day: date
) -> list[AlertCandidate]:
    """For every inflow, the NEXT outflow of the same account and currency within the window
    (merge_asof). A pair counts if it forwards min_ratio..100% of the inflow. One alert per
    (account, day of the inflow)."""
    inflow = pd.DataFrame(
        {
            "tx_in": data["transaction_id"],
            "bank": data["to_bank"],
            "acct": data["to_account"],
            "cur": data["receiving_currency"],
            "t": data["ts"],
            "amt_in": data["amount_received"],
        }
    ).sort_values(["t", "tx_in"])
    outflow = pd.DataFrame(
        {
            "tx_out": data["transaction_id"],
            "bank": data["from_bank"],
            "acct": data["from_account"],
            "cur": data["payment_currency"],
            "t": data["ts"],
            "t_out": data["ts"],
            "amt_out": data["amount_paid"],
        }
    ).sort_values(["t", "tx_out"])  # ties in the same minute: lowest id first, so runs are deterministic
    pairs = pd.merge_asof(
        inflow,
        outflow,
        on="t",
        by=["bank", "acct", "cur"],
        direction="forward",
        tolerance=pd.Timedelta(hours=window_hours),
    ).dropna(subset=["tx_out"])
    pairs = pairs[pairs["amt_in"] > 0]
    ratio = pairs["amt_out"] / pairs["amt_in"]
    pairs = pairs[(ratio >= min_ratio) & (ratio <= 1.0)].copy()
    pairs["day"] = pairs["t"].dt.normalize()
    pairs = pairs[(pairs["day"] >= pd.Timestamp(first_day)) & (pairs["day"] <= pd.Timestamp(last_day))]

    alerts = []
    for key, group in pairs.groupby(["bank", "acct", "day"]):
        bank, acct, _day = cast(tuple[int, str, pd.Timestamp], key)
        ids = set(group["tx_in"].astype(int)) | set(group["tx_out"].astype(int))
        alerts.append(
            AlertCandidate(
                rule_id=R3_PASS_THROUGH,
                bank_id=int(bank),
                account_number=str(acct),
                window_start=_utc(group["t"].min()),
                window_end=_utc(group["t_out"].max() + pd.Timedelta(minutes=1)),
                metric=float(len(group)),
                transaction_ids=tuple(sorted(ids)),
            )
        )
    return alerts


def structuring(
    data: pd.DataFrame,
    currency: str,
    low: float,
    high: float,
    min_count: int,
    first_day: date,
    last_day: date,
) -> list[AlertCandidate]:
    """>= min_count payments in [low, high) of `currency` by one sender in one day."""
    near = data[
        (data["payment_currency"] == currency) & (data["amount_paid"] >= low) & (data["amount_paid"] < high)
    ]
    near = near[(near["day"] >= pd.Timestamp(first_day)) & (near["day"] <= pd.Timestamp(last_day))]
    alerts = []
    for key, group in near.groupby(["from_bank", "from_account", "day"]):
        if len(group) < min_count:
            continue
        bank, acct, day = cast(tuple[int, str, pd.Timestamp], key)
        start = pd.Timestamp(day)
        alerts.append(
            AlertCandidate(
                rule_id=R4_STRUCTURING,
                bank_id=int(bank),
                account_number=str(acct),
                window_start=_utc(start),
                window_end=_utc(start + pd.Timedelta(days=1)),
                metric=float(len(group)),
                transaction_ids=tuple(sorted(group["transaction_id"].astype(int))),
            )
        )
    return alerts


def _utc(ts: pd.Timestamp) -> datetime:
    """Warehouse timestamps are naive UTC (ADR 0001 decision 11) -> aware UTC datetime."""
    return ts.to_pydatetime().replace(tzinfo=UTC)
