"""Unit tests for the scorer: the capacity metric, input checks, and a tiny training run."""

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring import scorer
from amlens.modules.scoring.features import FEATURE_COLUMNS


def _index(days: list[str]) -> pd.MultiIndex:
    return pd.MultiIndex.from_arrays(
        [[f"acct{i}" for i in range(len(days))], pd.to_datetime(days)], names=["sender", "day"]
    )


def test_at_capacity_takes_the_top_n_of_each_day() -> None:
    idx = _index(["2022-09-01"] * 3 + ["2022-09-02"] * 3)
    labels = pd.DataFrame({"label": [1, 0, 0, 0, 1, 0], "n_laundering_tx": [2, 0, 0, 0, 3, 0]}, index=idx)
    scores = pd.Series([0.9, 0.1, 0.5, 0.2, 0.8, 0.3], index=idx)

    result = scorer.at_capacity(scores, labels, per_day=1, total_laundering_tx=10)

    # day 1 alerts the 0.9 row (2 laundering tx), day 2 the 0.8 row (3): (2 + 3) / 10, both real
    assert result == {"alerts_per_day": 1, "tx_recall": 0.5, "precision": 1.0}


def _data(n: int, seed: int) -> tuple[pd.DataFrame, pd.Series]:
    """Random features where a high share_ach makes laundering likely, so there is something to learn."""
    rng = np.random.default_rng(seed)
    x = pd.DataFrame(rng.random((n, len(FEATURE_COLUMNS))), columns=list(FEATURE_COLUMNS))
    y = pd.Series((x["share_ach"] > 0.9) & (rng.random(n) < 0.8), name="label").astype(int)
    return x, y


def test_train_and_predict() -> None:
    x_train, y_train = _data(2_000, seed=1)
    x_val, y_val = _data(500, seed=2)
    model = scorer.train(x_train, y_train, x_val, y_val, scorer.ScorerConfig(n_estimators=50))

    scores = scorer.predict(model, x_val)

    assert scores.index.equals(x_val.index)
    assert scores.between(0, 1).all()
    # It learned the pattern: laundering rows are RANKED high (PR-AUC far above the ~8% base rate)
    assert average_precision_score(y_val, scores) > 0.6


def test_predict_rejects_columns_in_the_wrong_order() -> None:
    x, y = _data(300, seed=3)
    model = scorer.train(x, y, x, y, scorer.ScorerConfig(n_estimators=5))
    with pytest.raises(ScoringError, match="in order"):
        scorer.predict(model, x[list(reversed(FEATURE_COLUMNS))])


def test_train_without_laundering_rows_fails() -> None:
    x, _ = _data(100, seed=4)
    no_positives = pd.Series(0, index=x.index)
    with pytest.raises(ScoringError, match="no positive"):
        scorer.train(x, no_positives, x, no_positives)
