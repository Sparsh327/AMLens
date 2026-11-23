"""Fixed, time-based evaluation splits for HI-Small (ADR 0002). Never change them silently.

Time-based, not random: laundering schemes span several days, and a random split would put
parts of the same scheme in train and test (leakage). Sep 11-18 is excluded (ADR 0001: a
run-off tail that is 57-73% laundering).
"""

from datetime import date

DATASET_VERSION = "ibm-amlworld-hi-small (synthetic), warehouse ADR 0001"

SPLITS: dict[str, tuple[date, date]] = {  # (first day, last day), inclusive
    "train": (date(2022, 9, 1), date(2022, 9, 6)),
    "validation": (date(2022, 9, 7), date(2022, 9, 8)),
    "test": (date(2022, 9, 9), date(2022, 9, 10)),
}
