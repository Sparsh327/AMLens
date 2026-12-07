"""CI eval gate: re-measure the rules and the scorer on a small fixed sample, fail below threshold.

    uv run python evals/ci_gate.py              # check against evals/configs/ci_gate.json (CI does this)
    uv run python evals/ci_gate.py --measure    # print the numbers only (to set thresholds after a change)

Runs in ~15 s with no database, MLflow or network: the sample is committed
(data/golden/ci_sample/, built by scripts/make_ci_sample.py). It uses the PRODUCTION code
(monitoring.rules, scoring.features, scoring.scorer) and the fixed splits:
- rules_tx_recall        laundering payments sent by sampled accounts on the test days that a rule
                         alert on a sampled account covers
- scorer_pr_auc          features -> train (train split, early stop on validation) -> PR-AUC on test
- scorer_tx_recall       laundering payments caught if the top GATE_ALERTS_PER_DAY sender-days a day are
                         worked (a fixed workload: the rules raise only ~12 alerts a day on this sample)

These are NOT the headline numbers (the sample drops the busiest accounts). They only catch
regressions: a code change that makes any metric drop below its `min` fails the build (CLAUDE.md §7).
"""

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
from sklearn.metrics import average_precision_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
from splits import SPLITS

from amlens.modules.monitoring import rules
from amlens.modules.scoring import features, scorer

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "golden" / "ci_sample"
THRESHOLDS = ROOT / "evals" / "configs" / "ci_gate.json"
GATE_ALERTS_PER_DAY = 50  # ~7% of the sample's ~500 sender-days a day


def load_sample() -> tuple[pd.DataFrame, set[str]]:
    tx = pd.read_parquet(SAMPLE / "transactions.parquet")
    accounts = set(pd.read_parquet(SAMPLE / "accounts.parquet")["account"])
    return tx, accounts


def in_split(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    first, last = SPLITS[name]
    days = frame.index.get_level_values("day")
    return frame[(days >= pd.Timestamp(first)) & (days <= pd.Timestamp(last))]


def measure(tx: pd.DataFrame, accounts: set[str]) -> dict[str, float]:
    test_first, test_last = SPLITS["test"]
    sent = features.prepare(tx)
    sent["is_laundering"] = (
        tx.set_index("transaction_id").loc[sent["transaction_id"], "is_laundering"].to_numpy()
    )
    in_test = (sent["day"] >= pd.Timestamp(test_first)) & (sent["day"] <= pd.Timestamp(test_last))
    target = sent[in_test & sent["sender"].isin(accounts) & (sent["is_laundering"] == 1)]
    laundering = set(target["transaction_id"])

    # Rules, as production runs them; only alerts on sampled accounts are complete
    alerts = [
        a
        for a in rules.run_rules(tx[list(rules.TX_COLUMNS)], rules.RulesConfig(), test_first, test_last)
        if f"{a.bank_id}:{a.account_number}" in accounts
    ]
    covered: set[int] = set()
    for a in alerts:
        covered |= laundering.intersection(a.transaction_ids)

    # Scorer: features for sampled senders only (theirs are complete), labels per sender-day
    table = features.build_features(tx[list(features.TX_COLUMNS)], date(2022, 9, 1), test_last)
    table = table[table.index.get_level_values("sender").isin(accounts)]
    n_laundering = sent[sent["is_laundering"] == 1].groupby(features.KEY).size()
    labels = n_laundering.reindex(table.index, fill_value=0).rename("n_laundering_tx").to_frame()
    labels["label"] = (labels["n_laundering_tx"] > 0).astype(int)

    model = scorer.train(
        in_split(table, "train"),
        in_split(labels, "train")["label"],
        in_split(table, "validation"),
        in_split(labels, "validation")["label"],
    )
    x_test, y_test = in_split(table, "test"), in_split(labels, "test")
    scores = scorer.predict(model, x_test)
    capacity = scorer.at_capacity(scores, y_test, GATE_ALERTS_PER_DAY, len(laundering))
    return {
        "rules_tx_recall": round(len(covered) / len(laundering), 4),
        "scorer_pr_auc": round(float(average_precision_score(y_test["label"], scores)), 4),
        "scorer_tx_recall": capacity["tx_recall"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--measure", action="store_true", help="print the metrics, don't check them")
    args = parser.parse_args()
    t0 = time.perf_counter()
    tx, accounts = load_sample()
    metrics = measure(tx, accounts)
    print(
        f"ci sample: {len(accounts):,} accounts, {len(tx):,} transactions ({time.perf_counter() - t0:.0f}s)"
    )
    if args.measure:
        print(json.dumps(metrics, indent=2))
        return

    thresholds = json.loads(THRESHOLDS.read_text())["metrics"]
    failed = []
    for name, value in metrics.items():
        floor = thresholds[name]["min"]
        ok = value >= floor
        failed += [] if ok else [name]
        measured = thresholds[name]["measured"]
        print(
            f"{'PASS' if ok else 'FAIL'}  {name:<18} {value:.4f}  (min {floor:.4f}, measured {measured:.4f})"
        )
    if failed:
        sys.exit(
            f"eval gate failed: {', '.join(failed)} dropped below the threshold (evals/configs/ci_gate.json)"
        )


if __name__ == "__main__":
    main()
