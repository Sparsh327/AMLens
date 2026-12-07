"""Unit tests for the analyst queue: scores on rule alerts, model alerts, priority order. No database."""

import uuid
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from amlens.modules.scoring import queue, service
from amlens.modules.scoring.models import ScoreRun


def _alerts(*rows: tuple[int, str, str, str]) -> pd.DataFrame:
    """(bank, account, window_start, window_end) in UTC, like rows from the alerts table."""
    return pd.DataFrame(
        {
            "alert_id": range(len(rows)),
            "bank_id": [r[0] for r in rows],
            "account_number": [r[1] for r in rows],
            "window_start": [pd.Timestamp(r[2], tz=UTC) for r in rows],
            "window_end": [pd.Timestamp(r[3], tz=UTC) for r in rows],
        }
    )


def _scores(values: dict[tuple[str, str], float]) -> pd.Series:
    idx = pd.MultiIndex.from_tuples([(s, pd.Timestamp(d)) for s, d in values], names=["sender", "day"])
    return pd.Series(list(values.values()), index=idx, name="score")


def test_alert_days_cover_the_window_and_end_is_exclusive() -> None:
    a = _alerts((1, "A", "2022-09-01", "2022-09-05"), (2, "B", "2022-09-03 10:00", "2022-09-03 14:00"))
    days = queue.alert_days(a)
    assert days[days["alert_id"] == 0]["day"].dt.day.tolist() == [1, 2, 3, 4]  # Sep 5 00:00 not included
    assert days[days["alert_id"] == 1][["sender", "day"]].values.tolist() == [
        ["2:B", pd.Timestamp("2022-09-03")]
    ]


def test_rule_alert_gets_the_highest_score_in_its_window() -> None:
    a = _alerts((1, "A", "2022-09-01", "2022-09-05"), (2, "B", "2022-09-01", "2022-09-02"))
    s = _scores({("1:A", "2022-09-02"): 0.3, ("1:A", "2022-09-04"): 0.8, ("1:A", "2022-09-06"): 0.99})

    scored = queue.score_alerts(a, s)

    assert scored.loc[0, "risk_score"] == 0.8  # Sep 6 is outside the window
    assert scored.loc[0, "risk_day"] == pd.Timestamp("2022-09-04")
    assert np.isnan(scored.loc[1, "risk_score"])  # 2:B sent nothing: no score, not a made-up one


def test_model_alerts_skip_covered_account_days_and_take_top_n_per_day() -> None:
    s = _scores(
        {
            ("1:A", "2022-09-01"): 0.9,  # covered by a rule alert below
            ("1:B", "2022-09-01"): 0.7,
            ("1:C", "2022-09-01"): 0.6,
            ("1:D", "2022-09-02"): 0.5,
        }
    )
    covered = queue.covered_account_days(_alerts((1, "A", "2022-09-01", "2022-09-02")))

    picked = queue.pick_model_alerts(s, covered, per_day=1)

    assert list(picked.index) == [("1:B", pd.Timestamp("2022-09-01")), ("1:D", pd.Timestamp("2022-09-02"))]
    assert queue.pick_model_alerts(s, covered, per_day=0).empty


def test_prioritise_works_highest_score_first_and_unscored_last() -> None:
    q = pd.DataFrame({"risk_score": [0.2, np.nan, 0.9, 0.5], "name": ["low", "none", "high", "mid"]})
    assert queue.prioritise(q, 3)["name"].tolist() == ["high", "mid", "low"]
    assert queue.prioritise(q, 10)["name"].tolist()[-1] == "none"


def test_model_alert_rows_carry_the_days_payments_as_evidence() -> None:
    run = ScoreRun(id=uuid.uuid4(), scorer_version="scorer-v1")
    picked = _scores({("70:ABC", "2022-09-02"): 0.97})
    sent = pd.DataFrame(
        {
            "sender": ["70:ABC", "70:ABC", "70:ABC", "1:X"],
            "day": pd.to_datetime(["2022-09-02", "2022-09-02", "2022-09-03", "2022-09-02"]),
            "transaction_id": [12, 11, 13, 14],
        }
    )

    [row] = service.model_alert_rows(run, picked, sent)

    assert (row["rule_id"], row["detector_version"], row["run_id"]) == ("M1_RISK_SCORE", "scorer-v1", None)
    assert (row["bank_id"], row["account_number"]) == (70, "ABC")
    assert row["window_start"] == datetime(2022, 9, 2, tzinfo=UTC)
    assert row["evidence_transaction_ids"] == [11, 12]  # that account, that day only
    assert row["metric"] == pytest.approx(0.97)


def test_bad_model_uri_is_rejected() -> None:
    from amlens.core.config import Settings
    from amlens.core.exceptions import ScoringError

    with pytest.raises(ScoringError, match="models:/"):
        service.load_model(Settings(), "s3://somewhere/model")
