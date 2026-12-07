"""The analyst queue: put a risk score on every rule alert, and let the model add its own alerts.

Pure pandas (no database), so the eval (evals/alert_queue_eval.py) and production
(scripts/score_alerts.py) build the queue with the same code. Design: ADR 0004.

- A rule alert's score is the HIGHEST score of its account on any day its window touches
  (scores are per sender-day; a fan-out alert spans up to 4 days).
- An account that sent nothing in the window has no feature row, so its alert gets no score
  (None), never a made-up one. It stays in the queue; the eval reports how many there are.
- Model alerts (M1_RISK_SCORE): the top `per_day` account-days each day that no rule alert
  already covers. A covered account-day doesn't need a second alert: its score goes on the rule alert.

The score sets PRIORITY. Nothing is closed or dropped (CLAUDE.md rule 1).
"""

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

MODEL_RULE_ID = "M1_RISK_SCORE"
ALERT_COLUMNS = ["alert_id", "bank_id", "account_number", "window_start", "window_end"]


class QueueConfig(BaseModel):
    """How the queue is built. Changing any value means bumping `version`."""

    model_config = ConfigDict(frozen=True)

    version: str = "queue-v1"
    model_alerts_per_day: int = Field(default=500, ge=0)  # chosen on validation (ADR 0004)
    n_reasons: int = Field(default=3, ge=1)  # SHAP reasons stored per alert


def account_key(bank_id: pd.Series, account_number: pd.Series) -> pd.Series:
    """The `sender` key used by features.py: '<bank>:<account>'."""
    return bank_id.astype(str) + ":" + account_number.astype(str)


def alert_days(alerts: pd.DataFrame) -> pd.DataFrame:
    """One row per (alert, day its window touches): columns alert_id, sender, day.

    Windows are [start, end) in UTC; days are naive midnights like the feature index.
    """
    start = _naive_utc(alerts["window_start"]).dt.normalize()
    last = (_naive_utc(alerts["window_end"]) - pd.Timedelta(microseconds=1)).dt.normalize()
    rows = pd.DataFrame(
        {
            "alert_id": alerts["alert_id"].to_numpy(),
            "sender": account_key(alerts["bank_id"], alerts["account_number"]).to_numpy(),
            "day": [pd.date_range(a, b, freq="D") for a, b in zip(start, last, strict=True)],
        }
    )
    return rows.explode("day").astype({"day": "datetime64[ns]"}).reset_index(drop=True)


def score_alerts(alerts: pd.DataFrame, scores: pd.Series) -> pd.DataFrame:
    """Per alert: the highest score of its account inside the window, and the day it came from.

    scores: index (sender, day). Returns index alert_id, columns risk_score, risk_day
    (NaN / NaT when the account sent nothing in the window).
    """
    days = alert_days(alerts[ALERT_COLUMNS])
    scored = days.join(scores.rename("risk_score"), on=["sender", "day"], how="inner")
    best = scored.sort_values("risk_score", ascending=False).drop_duplicates("alert_id")
    best = best.set_index("alert_id")[["risk_score", "day"]].rename(columns={"day": "risk_day"})
    return best.reindex(pd.Index(alerts["alert_id"], name="alert_id"))


def covered_account_days(alerts: pd.DataFrame) -> pd.MultiIndex:
    """Every (sender, day) that some rule alert already covers."""
    days = alert_days(alerts[ALERT_COLUMNS])
    return pd.MultiIndex.from_frame(days[["sender", "day"]].drop_duplicates())


def pick_model_alerts(scores: pd.Series, covered: pd.MultiIndex, per_day: int) -> pd.Series:
    """The `per_day` highest-scoring account-days each day that no rule alert covers yet."""
    if per_day <= 0:
        return scores.iloc[:0]
    free = scores[~scores.index.isin(covered)]
    return free.sort_values(ascending=False).groupby(level="day").head(per_day).sort_index()


def prioritise(queue: pd.DataFrame, capacity: int) -> pd.DataFrame:
    """The `capacity` alerts analysts work first: highest risk_score first, unscored alerts last.

    A total, not a daily cap: rule alerts arrive in lumps (1,085 to 3,182 a day on Sep 1-10),
    and in practice the backlog carries over to the next day.
    """
    return queue.sort_values("risk_score", ascending=False, na_position="last", kind="stable").head(capacity)


def _naive_utc(col: pd.Series) -> pd.Series:
    col = pd.to_datetime(col)
    return col.dt.tz_convert("UTC").dt.tz_localize(None) if col.dt.tz is not None else col
