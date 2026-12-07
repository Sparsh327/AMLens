"""XGBoost risk scorer (PRD F3): train it, score with it, measure it at analyst capacity.

Evidence and the logistic-regression comparison: notebooks/05_train_scorer.ipynb.
Design: docs/decisions/0003-xgboost-scorer.md.

The score sets PRIORITY. It never closes or opens a case on its own (CLAUDE.md rule 1).
"""

import pandas as pd
import xgboost as xgb
from pydantic import BaseModel, ConfigDict, Field

from amlens.core.exceptions import ScoringError
from amlens.modules.scoring.features import FEATURE_COLUMNS, FEATURES_VERSION

REGISTERED_MODEL = "amlens-scorer"  # name in the MLflow model registry


class ScorerConfig(BaseModel):
    """All training settings in one versioned object. Changing any value means bumping `version`."""

    model_config = ConfigDict(frozen=True)

    version: str = "scorer-v1"
    features_version: str = FEATURES_VERSION
    n_estimators: int = Field(default=1000, ge=1)  # the MAXIMUM; early stopping picks the real number
    learning_rate: float = Field(default=0.05, gt=0, le=1)  # small correction per tree
    max_depth: int = Field(default=6, ge=1)  # questions per tree
    subsample: float = Field(default=0.8, gt=0, le=1)  # random 80% of rows per tree
    colsample_bytree: float = Field(default=0.8, gt=0, le=1)  # random 80% of columns per tree
    early_stopping_rounds: int = Field(default=50, ge=1)  # stop after 50 trees without improvement
    random_state: int = 42


def train(
    x_train: pd.DataFrame,
    y_train: pd.Series,
    x_val: pd.DataFrame,
    y_val: pd.Series,
    config: ScorerConfig | None = None,
) -> xgb.XGBClassifier:
    """Fit on train, early-stop on validation PR-AUC. Never pass the test split here."""
    config = config or ScorerConfig()
    _check_columns(x_train)
    _check_columns(x_val)
    pos = int(y_train.sum())
    if pos == 0:
        raise ScoringError("training data has no positive (laundering) rows")
    model = xgb.XGBClassifier(
        **config.model_dump(exclude={"version", "features_version"}),
        scale_pos_weight=(len(y_train) - pos) / pos,  # one laundering row counts as much as ~395 normal ones
        eval_metric="aucpr",  # XGBoost's name for PR-AUC
        n_jobs=-1,
    )
    model.fit(x_train, y_train, eval_set=[(x_val, y_val)], verbose=False)
    return model


def predict(model: xgb.XGBClassifier, features: pd.DataFrame) -> pd.Series:
    """Risk score 0-1 per row, same index as `features`. Higher = riskier.

    For RANKING only: class weighting (scale_pos_weight) inflates it, so it is not a calibrated
    probability (evals/error_analysis/scorer.md #1).
    """
    _check_columns(features)
    return pd.Series(model.predict_proba(features)[:, 1], index=features.index, name="score")


def at_capacity(
    scores: pd.Series, labels: pd.DataFrame, per_day: int, total_laundering_tx: int
) -> dict[str, float]:
    """If analysts review the top `per_day` account-days every day, what do they find?

    scores: index (sender, day). labels: same index, columns `label` (0/1) and `n_laundering_tx`.
    tx_recall = laundering transactions inside the alerts / all laundering transactions in the split.
    """
    d = labels.join(scores.rename("score"), how="inner").reset_index()
    top = d.sort_values("score", ascending=False).groupby("day").head(per_day)
    return {
        "alerts_per_day": per_day,
        "tx_recall": round(float(top["n_laundering_tx"].sum() / total_laundering_tx), 4),
        "precision": round(float(top["label"].mean()), 4),
    }


def _check_columns(features: pd.DataFrame) -> None:
    """Fail early, with a clear message, if the input isn't exactly the features-v1 columns in order."""
    if tuple(features.columns) != FEATURE_COLUMNS:
        raise ScoringError(
            f"expected the {FEATURES_VERSION} columns in order: {list(FEATURE_COLUMNS)}, "
            f"got {list(features.columns)}"
        )
