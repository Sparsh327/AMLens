import pandas as pd
import pytest

from amlens.modules.scoring.fx import USD_PER_UNIT, to_usd


def test_to_usd_converts_per_row_currency() -> None:
    amounts = pd.Series([100.0, 100.0, 1.0])
    currencies = pd.Series(["US Dollar", "Euro", "Bitcoin"], dtype="category")
    usd = to_usd(amounts, currencies)
    assert usd.tolist() == [100.0, 100.0 * USD_PER_UNIT["Euro"], USD_PER_UNIT["Bitcoin"]]


def test_to_usd_rejects_unknown_currency() -> None:
    with pytest.raises(ValueError, match="Dogecoin"):
        to_usd(pd.Series([1.0]), pd.Series(["Dogecoin"]))


def test_rates_cover_the_15_dataset_currencies() -> None:
    assert len(USD_PER_UNIT) == 15
    assert USD_PER_UNIT["US Dollar"] == 1.0
    assert all(rate > 0 for rate in USD_PER_UNIT.values())
