"""features-v1 is frozen: the same transactions must always give the same feature values.

The snapshot (data/golden/ci_sample/features-v1.parquet) was built from the committed CI sample.
If this test fails, a code change altered features-v1. Either undo it, or make it a new version:
bump FEATURES_VERSION, retrain the scorer, and regenerate the snapshot. Otherwise a model trained
on the old features would be fed different numbers in production (training/serving skew).
"""

from datetime import date
from pathlib import Path

import pandas as pd

from amlens.modules.scoring import features

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "golden" / "ci_sample"


def test_features_v1_match_the_snapshot() -> None:
    assert features.FEATURES_VERSION == "features-v1", "new version: regenerate the snapshot"
    tx = pd.read_parquet(SAMPLE / "transactions.parquet")
    accounts = set(pd.read_parquet(SAMPLE / "accounts.parquet")["account"])
    expected = pd.read_parquet(SAMPLE / "features-v1.parquet")

    table = features.build_features(tx[list(features.TX_COLUMNS)], date(2022, 9, 1), date(2022, 9, 10))
    table = table[table.index.get_level_values("sender").isin(accounts)]

    pd.testing.assert_frame_equal(table, expected, rtol=1e-9)
