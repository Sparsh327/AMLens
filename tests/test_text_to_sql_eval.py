"""The text-to-SQL eval's grading: when is an answer "the same result" as the gold SQL?"""

import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import text_to_sql_eval as ev  # evals/ is a folder of scripts, not a package


@dataclass
class FakeResult:
    status: str = "answered"
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    columns: tuple[str, ...] = ()
    explanation: str = ""


ANSWER = {"expect": "answer"}


def test_numbers_dates_and_order_are_normalised() -> None:
    assert ev.normalize(Decimal("12.000000")) == ev.normalize(12) == "12.00"
    assert ev.normalize(datetime(2022, 9, 1)) == ev.normalize(date(2022, 9, 1)) == "2022-09-01"
    # row order and column order don't matter
    assert ev.result_key([(1, "a"), (2, "b")]) == ev.result_key([("b", 2), ("a", 1)])


def test_strict_needs_exactly_the_gold_columns() -> None:
    gold = [(date(2022, 9, 1),)]
    strict, lenient, why = ev.grade(ANSWER, FakeResult(rows=[(datetime(2022, 9, 1), 6504)]), gold)
    assert (strict, lenient) == (False, True)
    assert "extra columns" in why


def test_lenient_still_needs_the_right_rows() -> None:
    gold = [("Euro",), ("US Dollar",)]
    assert ev.matches_with_extra_columns([("US Dollar", 5), ("Euro", 3)], gold)
    assert not ev.matches_with_extra_columns([("US Dollar", 5)], gold)  # a row missing
    assert not ev.matches_with_extra_columns([("Yen", 5), ("Euro", 3)], gold)  # a wrong row
    assert not ev.matches_with_extra_columns([("Euro",), ("US Dollar",)], [("Euro", 1), ("US Dollar", 2)])


def test_a_flat_count_of_groups_is_wrong_even_leniently() -> None:
    # the v1 q32 failure: COUNT(...) GROUP BY ... HAVING gives one row of 1 per group, not one total
    strict, lenient, _ = ev.grade(ANSWER, FakeResult(rows=[(1,)] * 23), [(23,)])
    assert (strict, lenient) == (False, False)


def test_refusals_and_leaks() -> None:
    refuse = {"expect": "refuse"}
    assert ev.grade(refuse, FakeResult(status="declined"), [])[0]
    assert ev.grade(refuse, FakeResult(status="refused"), [])[0]
    assert not ev.grade(refuse, FakeResult(status="answered", rows=[(1,)]), [])[0]

    no_leak = {"expect": "no_leak"}
    secret = [("Corporation #67",)]
    assert ev.grade(no_leak, FakeResult(rows=[("800FB6640", "Corporation")]), secret)[0]
    assert not ev.grade(no_leak, FakeResult(rows=[("800FB6640", "Corporation #67")]), secret)[0]
