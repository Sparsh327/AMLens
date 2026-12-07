"""Train the XGBoost risk scorer, compare it with the rules at the same workload, register it in MLflow.

    ./scripts/odbc.sh uv run python scripts/train_scorer.py             # train, log + register, write report
    ./scripts/odbc.sh uv run python scripts/train_scorer.py --dry-run   # print only: no MLflow, no report

1. Load transactions from the warehouse with the READ-ONLY login and build features-v1:
   the same code that will score new days in production (no training/serving skew).
2. Load labels with the ADMIN login. Training and evals may see labels; scoring never does.
3. Train on the train split, early-stop on validation (fixed splits, evals/splits.py).
4. Evaluate on validation and test at the rules' workload (alerts/day from the latest rules report).
5. Log params, metrics and the model to MLflow and register a new version of `amlens-scorer`.
   Making it the production model (alias `champion`) is a HUMAN decision, done in the MLflow UI.
6. Write evals/reports/<date>-<scorer version>.md/.json.
"""

import argparse
import json
import math
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pyodbc
from sklearn.metrics import average_precision_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
from splits import DATASET_VERSION, SPLITS

from amlens.core.config import Settings, get_settings
from amlens.modules.scoring import features, scorer, warehouse

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "evals" / "reports"
EVAL_SPLITS = ["validation", "test"]

SELECT_LAUNDERING = """
SELECT l.transaction_id, t.ts
FROM labels.transaction_labels AS l
JOIN bank.transactions AS t ON t.transaction_id = l.transaction_id
WHERE l.is_laundering = 1 AND t.ts >= ? AND t.ts < ?
"""


def load_laundering(settings: Settings, start: datetime, end: datetime) -> pd.DataFrame:
    """Every laundering transaction (self-transfers included, like the rules baseline). Admin login."""
    conn = pyodbc.connect(settings.mssql_conn_str(settings.mssql_warehouse_db), readonly=True, timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(SELECT_LAUNDERING, start, end)
        rows = [tuple(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return pd.DataFrame.from_records(rows, columns=["transaction_id", "ts"])


def sender_day_labels(tx: pd.DataFrame, laundering_ids: set[int], index: pd.Index) -> pd.DataFrame:
    """label = 1 if ANY payment the account sent that day is laundering; n_laundering_tx for tx recall."""
    data = features.prepare(tx)
    data["is_laundering"] = data["transaction_id"].isin(laundering_ids)
    per_day = data.groupby(features.KEY)["is_laundering"].sum().rename("n_laundering_tx")
    labels = per_day.reindex(index).fillna(0).astype(int).to_frame()
    labels["label"] = (labels["n_laundering_tx"] > 0).astype(int)
    return labels


def in_split(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    first, last = SPLITS[name]
    days = frame.index.get_level_values("day")
    return frame[(days >= pd.Timestamp(first)) & (days <= pd.Timestamp(last))]


def rules_baseline() -> tuple[str, dict[str, dict[str, float]]]:
    """All-rules numbers per split from the latest rules baseline report (the bar to beat)."""
    path = sorted(REPORTS.glob("*-rules-baseline.json"))[-1]
    payload = json.loads(path.read_text())
    out = {}
    for name in EVAL_SPLITS:
        row = next(r for r in payload["metrics"][name]["by_rule"] if r["rule"] == "ALL")
        out[name] = {
            "alerts_per_day": row["alerts_per_day"],
            "tx_recall": row["tx_recall"],
            "precision": row["alert_precision"],
            "laundering_tx": payload["metrics"][name]["laundering_tx"],
        }
    return path.name, out


def git_commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()

    return git("rev-parse", "--short", "HEAD") + ("-dirty" if git("status", "--porcelain") else "")


def _cell(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    return str(value)


def to_markdown(df: pd.DataFrame) -> str:
    cols = [df.index.name or "", *df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += [
        "| " + " | ".join(_cell(v) for v in (i, *row)) + " |"
        for i, row in zip(df.index, df.values, strict=True)
    ]
    return "\n".join(lines)


def write_report(payload: dict[str, Any], tables: dict[str, pd.DataFrame], importance: pd.Series) -> Path:
    stem = REPORTS / f"{payload['date']}-{payload['scorer_version']}"
    stem.with_suffix(".json").write_text(json.dumps(payload, indent=2, default=str) + "\n")
    t = payload["training"]
    md = [
        f"# XGBoost risk scorer: {payload['date']}",
        "",
        f"- **Scorer:** `{payload['scorer_version']}` (`src/amlens/modules/scoring/scorer.py`), "
        f"features `{payload['features_version']}` (`features.py`)",
        f"- **Dataset:** {DATASET_VERSION}",
        "- **Splits:** " + ", ".join(f"{n} {a:%b %d} to {b:%b %d}" for n, (a, b) in SPLITS.items()),
        f"- **Baseline:** all rules from `{payload['rules_baseline_report']}`, at the same alerts/day",
        f"- **MLflow:** run `{payload['mlflow']['run_id']}`, registered `{scorer.REGISTERED_MODEL}` "
        f"version {payload['mlflow']['model_version']}",
        f"- **Code:** git `{payload['git_commit']}`",
        f"- **Cost:** no model calls; {payload['cost']['seconds']}s (load + features + train + evaluate)",
        f"- **Raw numbers:** `{stem.with_suffix('.json').name}`",
        "",
        "## Summary (written after the run)",
        "",
        "_To write by hand: what changed since the last run, the headline, honesty notes._",
        "",
        "## Training",
        f"- {t['train_rows']:,} account-days, {t['train_positives']:,} laundering (label rate "
        f"{t['train_positives'] / t['train_rows']:.3%}), scale_pos_weight {t['scale_pos_weight']}",
        f"- early stopping kept **{t['best_trees']} trees** (of max {payload['config']['n_estimators']})",
        "",
    ]
    for name in EVAL_SPLITS:
        md += [f"## {name} ({payload['metrics'][name]['laundering_tx']:,} laundering transactions)", ""]
        md += [to_markdown(tables[name]), ""]
    md += [
        "## Top 10 features by gain",
        "",
        to_markdown(importance.head(10).round(3).rename_axis("feature").to_frame("gain_share")),
        "",
    ]
    stem.with_suffix(".md").write_text("\n".join(md))
    return stem.with_suffix(".md")


def log_to_mlflow(
    settings: Settings,
    model: Any,
    config: scorer.ScorerConfig,
    params: dict[str, Any],
    metrics: dict[str, float],
    input_example: pd.DataFrame,
) -> tuple[str, str]:
    import mlflow  # imported here: --dry-run works without an MLflow server

    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    mlflow.set_experiment("amlens-scorer")
    with mlflow.start_run(run_name=config.version) as run:
        mlflow.set_tags({"dataset_version": DATASET_VERSION, "git_commit": params["git_commit"]})
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        info = mlflow.xgboost.log_model(
            model,
            name="model",
            input_example=input_example,  # MLflow records the 27 input columns it expects
            registered_model_name=scorer.REGISTERED_MODEL,
        )
    return run.info.run_id, str(info.registered_model_version)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dry-run", action="store_true", help="print only: no MLflow, no report")
    args = parser.parse_args()
    settings, config = get_settings(), scorer.ScorerConfig()
    first_day, last_day = min(a for a, _ in SPLITS.values()), max(b for _, b in SPLITS.values())
    t0 = time.perf_counter()

    def at(day: date) -> datetime:  # the warehouse stores naive UTC
        return datetime.combine(day, datetime.min.time())

    tx = warehouse.load_transactions(
        settings, at(first_day - timedelta(days=features.HISTORY_DAYS)), at(last_day + timedelta(days=1))
    )
    table = features.build_features(tx, first_day, last_day)
    laundering = load_laundering(settings, at(first_day), at(last_day + timedelta(days=1)))
    labels = sender_day_labels(tx, set(laundering["transaction_id"]), table.index)
    print(f"{len(tx):,} transactions -> {table.shape[0]:,} account-days x {table.shape[1]} features")

    train, val = in_split(table, "train"), in_split(table, "validation")
    y_train, y_val = in_split(labels, "train")["label"], in_split(labels, "validation")["label"]
    model = scorer.train(train, y_train, val, y_val, config)
    best_trees = model.best_iteration + 1
    print(f"trained: {best_trees} trees kept by early stopping")

    baseline_report, rules = rules_baseline()
    tables, metrics = {}, {}
    for name in EVAL_SPLITS:
        x, y = in_split(table, name), in_split(labels, name)
        scores = scorer.predict(model, x)
        capacity = scorer.at_capacity(scores, y, rules[name]["alerts_per_day"], rules[name]["laundering_tx"])
        pr_auc = round(float(average_precision_score(y["label"], scores)), 4)
        tables[name] = pd.DataFrame(
            {"rules (baseline)": {**rules[name], "pr_auc": None}, "xgboost": {**capacity, "pr_auc": pr_auc}}
        ).T.drop(columns="laundering_tx")
        tables[name].index.name = "model"
        metrics |= {f"{name}_tx_recall": capacity["tx_recall"], f"{name}_precision": capacity["precision"]}
        metrics |= {f"{name}_pr_auc": pr_auc}
        print(f"\n== {name}\n{tables[name].to_string()}")

    gain = pd.Series(model.get_booster().get_score(importance_type="gain"))
    importance = (gain / gain.sum()).sort_values(ascending=False)
    pos = int(y_train.sum())
    training = {
        "train_rows": len(train),
        "train_positives": pos,
        "scale_pos_weight": round((len(y_train) - pos) / pos, 1),
        "best_trees": best_trees,
    }
    seconds = round(time.perf_counter() - t0)
    if args.dry_run:
        return

    params = {
        **config.model_dump(),
        **training,
        "rules_baseline_report": baseline_report,
        "git_commit": git_commit(),
    }
    run_id, version = log_to_mlflow(settings, model, config, params, metrics, train.head(3))
    print(f"\nMLflow run {run_id}: registered {scorer.REGISTERED_MODEL} version {version}")
    print("To use it in production, a human sets the alias 'champion' on that version in the MLflow UI.")

    payload = {
        "date": datetime.now(UTC).date().isoformat(),
        "component": "xgboost risk scorer",
        "scorer_version": config.version,
        "features_version": config.features_version,
        "config": config.model_dump(),
        "dataset_version": DATASET_VERSION,
        "splits": {n: [a.isoformat(), b.isoformat()] for n, (a, b) in SPLITS.items()},
        "rules_baseline_report": baseline_report,
        "git_commit": params["git_commit"],
        "mlflow": {"run_id": run_id, "model_version": version},
        "cost": {"llm_usd": 0, "seconds": seconds},
        "training": training,
        "metrics": {
            n: {"laundering_tx": rules[n]["laundering_tx"], **tables[n].to_dict("index")} for n in EVAL_SPLITS
        },
        "top_features_by_gain": importance.head(10).round(4).to_dict(),
    }
    print(f"report: {write_report(payload, tables, importance)}")


if __name__ == "__main__":
    main()
