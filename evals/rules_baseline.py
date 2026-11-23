"""Rules-only baseline: how much laundering do the monitoring rules catch, and at what alert cost?

    ./scripts/odbc.sh uv run python evals/rules_baseline.py            # all splits, writes a report
    ./scripts/odbc.sh uv run python evals/rules_baseline.py --no-report

Every later component (XGBoost, agents) must beat these numbers (CLAUDE.md §7).

Metrics per split, per rule and for all rules together:
- alerts, alerts per day                 analyst workload
- alert precision                        share of alerts with >= 1 laundering transaction in the evidence
- transaction recall                     laundering transactions covered by >= 1 alert / all laundering
                                         transactions in the split (self-transfers included)
- recall per typology                    from the patterns file (labels.transaction_attempts)

Reads transactions with the read-only login (like production) and labels with the admin
login: evals may see labels, rules may not.
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from splits import DATASET_VERSION, SPLITS

from amlens.core.config import Settings, get_settings
from amlens.modules.monitoring import rules, warehouse
from amlens.modules.monitoring.service import day_start

REPORTS = Path(__file__).resolve().parent / "reports"

SELECT_LABELS = """
SELECT l.transaction_id, COALESCE(a.typology, '(no pattern)') AS typology
FROM labels.transaction_labels AS l
JOIN bank.transactions AS t ON t.transaction_id = l.transaction_id
LEFT JOIN labels.transaction_attempts AS ta ON ta.transaction_id = l.transaction_id
LEFT JOIN labels.laundering_attempts AS a ON a.attempt_id = ta.attempt_id
WHERE l.is_laundering = 1 AND t.ts >= ? AND t.ts < ?
"""


@dataclass
class SplitResult:
    name: str
    first_day: date
    last_day: date
    laundering_tx: int
    by_rule: pd.DataFrame
    by_typology: pd.DataFrame
    seconds: float
    notes: list[str] = field(default_factory=list)


def load_laundering(settings: Settings, first: date, last: date) -> pd.Series:
    """transaction_id -> typology for every laundering transaction in the split (admin login)."""
    conn = pyodbc.connect(settings.mssql_conn_str(settings.mssql_warehouse_db), readonly=True, timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(SELECT_LABELS, _naive(day_start(first)), _naive(day_start(last + timedelta(days=1))))
        rows = [tuple(r) for r in cur.fetchall()]
    finally:
        conn.close()
    labels = pd.DataFrame.from_records(rows, columns=["transaction_id", "typology"])
    # a transaction can belong to 2 attempts; keep one typology per transaction
    return labels.drop_duplicates("transaction_id").set_index("transaction_id")["typology"]


def evaluate_split(
    settings: Settings, config: rules.RulesConfig, name: str, first: date, last: date
) -> SplitResult:
    t0 = time.perf_counter()
    load_from = day_start(first - timedelta(days=rules.lookback_days(config)))
    load_to = day_start(last + timedelta(days=1)) + timedelta(hours=rules.lookahead_hours(config))
    tx = warehouse.load_transactions(settings, _naive(load_from), _naive(load_to))
    alerts = rules.run_rules(tx, config, first, last)
    laundering = load_laundering(settings, first, last)
    laundering_ids = set(laundering.index)
    days = (last - first).days + 1

    rows, covered_by = [], {}
    for rule_id in [rules.R1_FAN_OUT, rules.R2_FAN_IN, rules.R3_PASS_THROUGH, rules.R4_STRUCTURING, "ALL"]:
        subset = alerts if rule_id == "ALL" else [a for a in alerts if a.rule_id == rule_id]
        covered = set().union(*(a.transaction_ids for a in subset)) & laundering_ids
        true_alerts = sum(1 for a in subset if not laundering_ids.isdisjoint(a.transaction_ids))
        covered_by[rule_id] = covered
        rows.append(
            {
                "rule": rule_id,
                "alerts": len(subset),
                "alerts_per_day": round(len(subset) / days),
                "true_alerts": true_alerts,
                "alert_precision": round(true_alerts / len(subset), 4) if subset else 0.0,
                "laundering_tx_covered": len(covered),
                "tx_recall": round(len(covered) / len(laundering_ids), 4) if laundering_ids else 0.0,
            }
        )

    typology = laundering.rename("typology").to_frame()
    typology["covered"] = typology.index.isin(covered_by["ALL"])
    by_typology = (
        typology.groupby("typology")
        .agg(laundering_tx=("covered", "size"), covered=("covered", "sum"))
        .assign(recall=lambda d: (d["covered"] / d["laundering_tx"]).round(3))
        .sort_values("laundering_tx", ascending=False)
    )
    return SplitResult(
        name, first, last, len(laundering_ids), pd.DataFrame(rows), by_typology, time.perf_counter() - t0
    )


def _naive(ts: datetime) -> datetime:
    """The warehouse stores naive UTC."""
    return ts.astimezone(UTC).replace(tzinfo=None)


def to_markdown(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def write_report(config: rules.RulesConfig, results: list[SplitResult]) -> Path:
    today = datetime.now(UTC).date().isoformat()
    stem = REPORTS / f"{today}-rules-baseline"
    payload = {
        "date": today,
        "component": "monitoring rules",
        "rules_version": config.version,
        "config": config.model_dump(),
        "dataset_version": DATASET_VERSION,
        "splits": {r.name: [r.first_day.isoformat(), r.last_day.isoformat()] for r in results},
        "cost": {"llm_usd": 0, "seconds": {r.name: round(r.seconds, 1) for r in results}},
        "metrics": {
            r.name: {
                "laundering_tx": r.laundering_tx,
                "by_rule": r.by_rule.to_dict(orient="records"),
                "by_typology": r.by_typology.reset_index().to_dict(orient="records"),
            }
            for r in results
        },
    }
    stem.with_suffix(".json").write_text(json.dumps(payload, indent=2, default=str) + "\n")

    md = [f"# Rules-only baseline: {today}", ""]
    md += [
        f"- **Rules version:** `{config.version}` (`src/amlens/modules/monitoring/rules.py`)",
        f"- **Dataset:** {DATASET_VERSION}",
        "- **Splits:** " + ", ".join(f"{r.name} {r.first_day:%b %d} to {r.last_day:%b %d}" for r in results),
        "- **Cost:** no model calls; "
        + ", ".join(f"{r.name} {r.seconds:.0f}s" for r in results)
        + " (load + rules)",
        f"- **Raw numbers:** `{stem.with_suffix('.json').name}`",
        "",
    ]
    for r in results:
        md += [f"## {r.name} ({r.laundering_tx:,} laundering transactions)", "", to_markdown(r.by_rule), ""]
        md += ["**Recall by typology (all rules):**", "", to_markdown(r.by_typology.reset_index()), ""]
    stem.with_suffix(".md").write_text("\n".join(md))
    return stem.with_suffix(".md")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--no-report", action="store_true", help="print only, don't write evals/reports/")
    args = parser.parse_args()

    settings, config = get_settings(), rules.RulesConfig()
    results = []
    for name, (first, last) in SPLITS.items():
        result = evaluate_split(settings, config, name, first, last)
        results.append(result)
        print(f"\n== {name} {first} → {last}: {result.laundering_tx:,} laundering tx ({result.seconds:.0f}s)")
        print(result.by_rule.to_string(index=False))
        print(result.by_typology.to_string())
    if not args.no_report:
        print(f"\nreport: {write_report(config, results)}")


if __name__ == "__main__":
    main()
