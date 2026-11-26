"""Exchange rates to US dollars, for comparing amounts across currencies in ML features.

The dataset has no rate table, so these rates are DERIVED FROM THE DATA: for every
cross-currency payment, amount_received / amount_paid is the rate the generator used.
- Median of USD -> X payments, inverted (at least 757 payments per currency).
- The X -> USD direction agrees within 0.1%, so the generator used fixed rates.

Float on purpose: features are analysis, not money movement (CLAUDE.md §5). Never use these
for anything that is stored or shown as an amount.
"""

import pandas as pd

USD_PER_UNIT: dict[str, float] = {
    "US Dollar": 1.0,
    "Euro": 1.171783,
    "UK Pound": 1.291656,
    "Swiss Franc": 1.092896,
    "Canadian Dollar": 0.757978,
    "Australian Dollar": 0.707814,
    "Saudi Riyal": 0.266588,
    "Shekel": 0.296121,
    "Brazil Real": 0.177101,
    "Yuan": 0.149307,
    "Mexican Peso": 0.047297,
    "Rupee": 0.013616,
    "Ruble": 0.012853,
    "Yen": 0.009488,
    "Bitcoin": 11874.402456,
}


def to_usd(amount: pd.Series, currency: pd.Series) -> pd.Series:
    """amount * rate. Fails loudly on a currency without a rate instead of returning NaN."""
    rate = currency.astype(str).map(USD_PER_UNIT)
    unknown = sorted(set(currency.astype(str)[rate.isna()]))
    if unknown:
        raise ValueError(f"no USD rate for currencies: {unknown}")
    return amount * rate
