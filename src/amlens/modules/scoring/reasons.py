"""Why did the model give this account-day a high score? Top reasons in plain words (SHAP).

XGBoost can split every score into one contribution per feature (SHAP values, `pred_contribs`):
    bias + contribution(n_out) + ... + contribution(r4_structuring) = the score in log-odds
A positive contribution pushed the score UP. The top positive ones are the "reasons".

Reasons explain the MODEL, not the truth: "share_ach = 100% pushed the score up" is why the
model ranked this account high, not proof of laundering. The agent must check the transactions.
"""

import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import xgboost as xgb

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring.features import FEATURE_COLUMNS

N_REASONS = 3
MIN_CONTRIBUTION = 0.001  # log-odds; a smaller push rounds to 0.000 and explains nothing


def _pct(v: float) -> str:
    return f"{v:.0%}"


def _usd(v: float) -> str:
    return f"${v:,.0f}"


def _n(v: float) -> str:
    return f"{v:,.0f}"


def _flag(name: str) -> Callable[[float], str]:
    return lambda v: f"{name} rule {'fired' if v >= 1 else 'did not fire'}"


# feature -> sentence for its value. NaN values get their own sentence (_MISSING) or "unknown".
_TEXT: dict[str, Callable[[float], str]] = {
    "n_out": lambda v: f"{_n(v)} payments sent that day",
    "n_receivers": lambda v: f"paid {_n(v)} different accounts that day",
    "usd_out_sum": lambda v: f"sent {_usd(v)} in total that day",
    "usd_out_max": lambda v: f"largest payment {_usd(v)}",
    "usd_out_median": lambda v: f"typical payment {_usd(v)}",
    "share_cross_bank": lambda v: f"{_pct(v)} of payments went to other banks",
    "share_ach": lambda v: f"{_pct(v)} of payments by ACH",
    "share_cash": lambda v: f"{_pct(v)} of payments in cash",
    "share_bitcoin": lambda v: f"{_pct(v)} of payments in Bitcoin",
    "share_cheque": lambda v: f"{_pct(v)} of payments by cheque",
    "share_credit_card": lambda v: f"{_pct(v)} of payments by credit card",
    "share_wire": lambda v: f"{_pct(v)} of payments by wire",
    "n_formats": lambda v: f"used {_n(v)} payment formats",
    "n_currencies_out": lambda v: f"paid in {_n(v)} currencies",
    "share_cross_currency": lambda v: f"{_pct(v)} of payments changed currency",
    "n_structuring": lambda v: f"{_n(v)} payments just under $10,000",
    "n_in": lambda v: f"{_n(v)} payments received that day",
    "n_senders": lambda v: f"received from {_n(v)} different accounts that day",
    "usd_in_sum": lambda v: f"received {_usd(v)} that day",
    "flow_ratio": lambda v: f"sent out {_pct(v)} of what came in that day",
    "n_receivers_4d": lambda v: f"paid {_n(v)} different accounts in 4 days",
    "n_out_4d": lambda v: f"{_n(v)} payments sent in 4 days",
    "days_active_4d": lambda v: f"sent money on {_n(v)} of the last 4 days",
    "hours_since_inflow": lambda v: f"first payment out {v:.1f} h after money came in",
    "r1_fan_out": _flag("fan-out (R1)"),
    "r2_fan_in": _flag("fan-in (R2)"),
    "r4_structuring": _flag("structuring (R4)"),
}
_MISSING = {
    "flow_ratio": "nothing came in that day to compare with",
    "hours_since_inflow": "no money came in during the 7 days before",
}
assert set(_TEXT) == set(FEATURE_COLUMNS), "every feature needs a sentence"


def describe(feature: str, value: float) -> str:
    """One feature value as a short sentence, e.g. ('share_ach', 1.0) -> '100% of payments by ACH'."""
    if math.isnan(value):
        return _MISSING.get(feature, f"{feature} unknown")
    return _TEXT[feature](value)


def contributions(model: xgb.XGBClassifier, features: pd.DataFrame) -> pd.DataFrame:
    """SHAP contribution of every feature for every row (log-odds), same index and columns as `features`.

    Uses exactly the trees the model predicts with (early stopping kept fewer than it stored).
    Without the iteration range, XGBoost explains ALL stored trees, and the reasons would not
    add up to the score.
    """
    if tuple(features.columns) != FEATURE_COLUMNS:
        raise ScoringError("features must be the features-v1 columns in order")
    n_trees = model.best_iteration + 1 if _early_stopped(model) else 0  # 0 = all trees
    raw = model.get_booster().predict(xgb.DMatrix(features), pred_contribs=True, iteration_range=(0, n_trees))
    return pd.DataFrame(raw[:, :-1], index=features.index, columns=list(FEATURE_COLUMNS))  # last = bias


def top_reasons(
    model: xgb.XGBClassifier, features: pd.DataFrame, k: int = N_REASONS
) -> list[list[dict[str, Any]]]:
    """For each row, the k features that pushed its score up the most, biggest first.

    Each reason: {"feature", "value" (None if unknown), "contribution" (log-odds), "text"}.
    Only real pushes up count (>= MIN_CONTRIBUTION): a row can have fewer than k reasons.
    """
    contrib = contributions(model, features).to_numpy()
    values = features.to_numpy(dtype=float)
    names = list(FEATURE_COLUMNS)
    out = []
    for c_row, f_row in zip(contrib, values, strict=True):
        top = [i for i in np.argsort(-c_row, kind="stable")[:k] if c_row[i] >= MIN_CONTRIBUTION]
        out.append(
            [
                {
                    "feature": names[i],
                    "value": None if math.isnan(f_row[i]) else round(float(f_row[i]), 4),
                    "contribution": round(float(c_row[i]), 3),
                    "text": describe(names[i], float(f_row[i])),
                }
                for i in top
            ]
        )
    return out


def _early_stopped(model: xgb.XGBClassifier) -> bool:
    try:
        model.best_iteration  # noqa: B018 - raises AttributeError if early stopping wasn't used
    except AttributeError:
        return False
    return True
