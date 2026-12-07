"""Unit tests for the SHAP reasons: they must add up to the score, and read like sentences."""

import numpy as np
import pandas as pd
import pytest

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring import reasons, scorer
from amlens.modules.scoring.features import FEATURE_COLUMNS


@pytest.fixture(scope="module")
def trained() -> tuple[scorer.xgb.XGBClassifier, pd.DataFrame]:
    """A small model where a high share_ach means laundering, early-stopped (fewer trees used than stored)."""
    rng = np.random.default_rng(1)
    x = pd.DataFrame(rng.random((2_000, len(FEATURE_COLUMNS))), columns=list(FEATURE_COLUMNS))
    y = ((x["share_ach"] > 0.9) & (rng.random(2_000) < 0.8)).astype(int)
    x_val, y_val = x.iloc[1_500:], y.iloc[1_500:]
    config = scorer.ScorerConfig(n_estimators=300, early_stopping_rounds=5)
    model = scorer.train(x.iloc[:1_500], y.iloc[:1_500], x_val, y_val, config)
    assert model.best_iteration + 1 < 300  # the case that broke the first version of the reasons
    return model, x_val


def test_contributions_add_up_to_the_score(trained: tuple[scorer.xgb.XGBClassifier, pd.DataFrame]) -> None:
    model, x = trained
    contrib = reasons.contributions(model, x)
    booster_bias = model.get_booster().predict(
        reasons.xgb.DMatrix(x), pred_contribs=True, iteration_range=(0, model.best_iteration + 1)
    )[:, -1]
    log_odds = contrib.sum(axis=1).to_numpy() + booster_bias
    assert np.allclose(1 / (1 + np.exp(-log_odds)), scorer.predict(model, x), atol=1e-5)


def test_top_reasons_are_the_biggest_positive_pushes(
    trained: tuple[scorer.xgb.XGBClassifier, pd.DataFrame],
) -> None:
    model, x = trained
    riskiest = x.loc[[scorer.predict(model, x).idxmax()]]
    [why] = reasons.top_reasons(model, riskiest, k=3)

    assert 1 <= len(why) <= 3
    assert why[0]["feature"] == "share_ach"  # the only real signal in this data
    assert all(r["contribution"] > 0 for r in why)
    assert [r["contribution"] for r in why] == sorted((r["contribution"] for r in why), reverse=True)
    assert why[0]["text"].endswith("of payments by ACH")


def test_describe_reads_like_a_sentence() -> None:
    assert reasons.describe("share_ach", 1.0) == "100% of payments by ACH"
    assert reasons.describe("usd_out_sum", 12_345.6) == "sent $12,346 in total that day"
    assert reasons.describe("r1_fan_out", 1.0) == "fan-out (R1) rule fired"
    assert reasons.describe("hours_since_inflow", float("nan")) == "no money came in during the 7 days before"


def test_every_feature_has_a_sentence() -> None:
    for name in FEATURE_COLUMNS:
        assert reasons.describe(name, 1.0)


def test_wrong_columns_raise(trained: tuple[scorer.xgb.XGBClassifier, pd.DataFrame]) -> None:
    model, x = trained
    with pytest.raises(ScoringError):
        reasons.contributions(model, x[list(reversed(FEATURE_COLUMNS))])
