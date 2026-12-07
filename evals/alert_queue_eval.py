"""The analyst queue: rule alerts + model alerts, ranked by risk score. How much laundering gets worked?

    ./scripts/odbc.sh uv run python evals/alert_queue_eval.py --model models:/amlens-scorer/1
    ./scripts/odbc.sh uv run python evals/alert_queue_eval.py --model ... --no-report

Builds the queue with the production code (modules/scoring/queue.py) for the validation and
test splits, then compares, per split:
- rules only                          the baseline (must match the rules report exactly)
- model only, top K a day             the scorer report's number (K = rules' alerts/day)
- rules + N model alerts a day        every alert worked: what model alerts add, and what they cost
- the same queues, ranked by score    if analysts only have the rules' workload, highest score first

N is chosen on VALIDATION (queue.QueueConfig); test is reported, never tuned on (CLAUDE.md §7).
Also: recall per typology, rule alerts the model can't score, and the misses (error analysis).

Transactions come through the read-only login; labels through the admin login (evals only).
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rules_baseline import load_laundering
from splits import DATASET_VERSION, SPLITS

from amlens.core.config import Settings, get_settings
from amlens.modules.monitoring import rules
from amlens.modules.monitoring import warehouse as rules_warehouse
from amlens.modules.scoring import features, queue, reasons, scorer, service
from amlens.modules.scoring import warehouse as scoring_warehouse

REPORTS = Path(__file__).resolve().parent / "reports"
EVAL_SPLITS = ["validation", "test"]
N_GRID = [0, 100, 250, 500, 1000, 2000]
RANK_BANDS = [0, 500, 2_500, 10_000, 50_000, float("inf")]
RANK_LABELS = ["top 500", "501-2.5k", "2.5k-10k", "10k-50k", "below 50k"]


@dataclass
class SplitData:
    name: str
    days: int
    laundering: pd.Series  # transaction_id -> typology
    alerts: pd.DataFrame  # rule alerts, with `laundering`: the laundering ids in their evidence
    scores: pd.Series  # index (sender, day)
    day_laundering: pd.Series  # (sender, day) -> frozenset of laundering ids it sent that day
    features: pd.DataFrame


def at(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time())  # the warehouse stores naive UTC


def load_split(
    name: str, settings: Settings, model: Any, rules_tx: pd.DataFrame, feat_tx: pd.DataFrame
) -> SplitData:
    first, last = SPLITS[name]
    laundering = load_laundering(settings, first, last)
    ids = set(laundering.index)

    candidates = rules.run_rules(rules_tx, rules.RulesConfig(), first, last)
    alerts = pd.DataFrame(
        {
            "alert_id": range(len(candidates)),
            "rule_id": [c.rule_id for c in candidates],
            "bank_id": [c.bank_id for c in candidates],
            "account_number": [c.account_number for c in candidates],
            "window_start": [c.window_start for c in candidates],
            "window_end": [c.window_end for c in candidates],
            "laundering": [frozenset(ids.intersection(c.transaction_ids)) for c in candidates],
        }
    )
    table = features.build_features(feat_tx, first, last)
    scores = scorer.predict(model, table)

    sent = features.prepare(feat_tx)
    sent = sent[sent["transaction_id"].isin(ids)]
    day_laundering = sent.groupby(features.KEY)["transaction_id"].agg(frozenset)
    return SplitData(name, (last - first).days + 1, laundering, alerts, scores, day_laundering, table)


def build_queue(data: SplitData, per_day: int) -> pd.DataFrame:
    """Rule alerts with their scores + `per_day` model alerts a day, exactly as production builds it."""
    scored = data.alerts.join(queue.score_alerts(data.alerts, data.scores), on="alert_id")
    picked = queue.pick_model_alerts(data.scores, queue.covered_account_days(data.alerts), per_day)
    model_rows = pd.DataFrame(
        {
            "rule_id": queue.MODEL_RULE_ID,
            "risk_score": picked.to_numpy(),
            # a model alert's evidence = every payment the account sent that day
            "laundering": [data.day_laundering.get(k, frozenset()) for k in picked.index],
        }
    )
    cols = ["rule_id", "risk_score", "laundering"]
    return pd.concat([scored[cols], model_rows], ignore_index=True)


def measure(worked: pd.DataFrame, data: SplitData) -> dict[str, float]:
    covered = frozenset().union(*worked["laundering"])
    return {
        "alerts_per_day": round(len(worked) / data.days),
        "tx_recall": round(len(covered) / len(data.laundering), 4),
        "precision": round(float((worked["laundering"].map(len) > 0).mean()), 4),
    }


def model_only(data: SplitData, per_day: int) -> dict[str, float]:
    top = data.scores.sort_values(ascending=False).groupby(level="day").head(per_day)
    worked = pd.DataFrame({"laundering": [data.day_laundering.get(k, frozenset()) for k in top.index]})
    return measure(worked, data)


def evaluate(data: SplitData) -> pd.DataFrame:
    capacity = len(data.alerts)  # the rules' workload over the split
    per_day = round(capacity / data.days)
    rows = [{"queue": f"model only, top {per_day:,}/day", **model_only(data, per_day)}]
    for n in N_GRID:
        q = build_queue(data, n)
        label = "rules only" if n == 0 else f"rules + {n:,} model/day"
        rows.append({"queue": label, **measure(q, data)})
        if n:
            ranked = queue.prioritise(q, capacity)
            rows.append({"queue": f"{label}, ranked, rules' workload", **measure(ranked, data)})
    return pd.DataFrame(rows).set_index("queue")


def by_typology(worked: pd.DataFrame, data: SplitData) -> pd.Series:
    covered = frozenset().union(*worked["laundering"])
    hit = data.laundering.index.isin(covered)
    return pd.Series(hit, index=data.laundering.index).groupby(data.laundering).mean().round(3)


def unscored(data: SplitData) -> pd.DataFrame:
    a = data.alerts.join(queue.score_alerts(data.alerts, data.scores), on="alert_id")
    a["unscored"] = a["risk_score"].isna()
    a["unscored_with_laundering"] = a["unscored"] & (a["laundering"].map(len) > 0)
    return a.groupby("rule_id").agg(
        alerts=("alert_id", "size"),
        unscored=("unscored", "sum"),
        unscored_with_laundering=("unscored_with_laundering", "sum"),
    )


def misses(data: SplitData, worked: pd.DataFrame, model: Any) -> dict[str, Any]:
    """The laundering the queue didn't reach, and why (input for evals/error_analysis/scorer.md)."""
    covered = frozenset().union(*worked["laundering"])
    missed = data.laundering[~data.laundering.index.isin(covered)]
    sent = data.day_laundering.explode().rename("transaction_id").reset_index()
    missed_sent = sent[sent["transaction_id"].isin(missed.index)]

    rank = data.scores.groupby(level="day").rank(ascending=False)
    keys = pd.MultiIndex.from_frame(missed_sent[["sender", "day"]].drop_duplicates())
    ranks = rank.reindex(keys).sort_values()
    bands = pd.cut(ranks, RANK_BANDS, labels=RANK_LABELS).value_counts().reindex(RANK_LABELS)
    examples = []
    for key in [*ranks.index[:3], *ranks.index[-3:]]:  # the 3 closest misses and the 3 hardest
        typology = data.laundering.loc[list(data.day_laundering.loc[key])].mode().iat[0]
        examples.append(
            {
                "account_day": f"{key[0]} {key[1]:%b %d}",
                "rank_that_day": int(rank.loc[key]),
                "score": round(float(data.scores.loc[key]), 4),
                "typology": typology,
                "top_reasons": [r["text"] for r in reasons.top_reasons(model, data.features.loc[[key]])[0]],
            }
        )
    return {
        "missed_tx": len(missed),
        "missed_without_sender_row": len(missed) - len(missed_sent),  # e.g. laundering self-transfers
        "missed_by_typology": missed.value_counts().to_dict(),
        "missed_account_days_by_rank_that_day": {str(k): int(v) for k, v in bands.items()},
        "examples": examples,
    }


def to_markdown(df: pd.DataFrame) -> str:
    cols = [df.index.name or "", *df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += [
        "| " + " | ".join(f"{v:,}" if isinstance(v, int) else str(v) for v in (i, *row)) + " |"
        for i, row in zip(df.index, df.astype(object).values, strict=True)
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", help="MLflow model URI (default: settings.scorer_model_uri)")
    parser.add_argument("--no-report", action="store_true", help="print only, don't write evals/reports/")
    args = parser.parse_args()
    settings, config = get_settings(), queue.QueueConfig()
    uri = args.model or settings.scorer_model_uri
    loaded = service.load_model(settings, uri)
    model, model_version = loaded.model, loaded.version
    t0 = time.perf_counter()

    first = min(SPLITS[n][0] for n in EVAL_SPLITS)
    last = max(SPLITS[n][1] for n in EVAL_SPLITS)
    history = timedelta(days=max(features.HISTORY_DAYS, rules.lookback_days(rules.RulesConfig())))
    lookahead = timedelta(hours=rules.lookahead_hours(rules.RulesConfig()))
    end = at(last + timedelta(days=1))
    rules_tx = rules_warehouse.load_transactions(settings, at(first) - history, end + lookahead)
    feat_tx = scoring_warehouse.load_transactions(settings, at(first) - history, end)
    print(f"loaded {len(rules_tx):,} + {len(feat_tx):,} transactions in {time.perf_counter() - t0:.0f}s")

    results: dict[str, Any] = {}
    for name in EVAL_SPLITS:
        data = load_split(name, settings, model, rules_tx, feat_tx)
        chosen = build_queue(data, config.model_alerts_per_day)
        typology = pd.DataFrame(
            {
                "laundering_tx": data.laundering.value_counts(),
                "rules_only": by_typology(build_queue(data, 0), data),
                "chosen_queue": by_typology(chosen, data),
            }
        ).sort_values("laundering_tx", ascending=False)
        typology.index.name = "typology"
        results[name] = {
            "laundering_tx": len(data.laundering),
            "rules_per_day": round(len(data.alerts) / data.days),
            "table": evaluate(data),
            "typology": typology,
            "unscored": unscored(data),
            "misses": misses(data, chosen, model),
        }
        r = results[name]
        print(f"\n== {name}: {r['laundering_tx']:,} laundering tx, rules {r['rules_per_day']:,}/day")
        print(r["table"].to_string(), r["typology"].to_string(), r["unscored"].to_string(), sep="\n\n")
        print(json.dumps(r["misses"], indent=1, default=str))
    seconds = round(time.perf_counter() - t0)
    if not args.no_report:
        print(f"\nreport: {write_report(uri, model_version, config, results, seconds)}")


def write_report(
    uri: str, model_version: str, config: queue.QueueConfig, results: dict[str, Any], seconds: int
) -> Path:
    today = datetime.now(UTC).date().isoformat()
    stem = REPORTS / f"{today}-alert-queue"
    payload = {
        "date": today,
        "component": "alert queue (rules + scorer)",
        "queue_config": config.model_dump(),
        "model_uri": uri,
        "model_version": model_version,
        "dataset_version": DATASET_VERSION,
        "splits": {n: [SPLITS[n][0].isoformat(), SPLITS[n][1].isoformat()] for n in EVAL_SPLITS},
        "cost": {"llm_usd": 0, "seconds": seconds},
        "metrics": {
            n: {
                "laundering_tx": r["laundering_tx"],
                "rules_per_day": r["rules_per_day"],
                "queues": r["table"].reset_index().to_dict("records"),
                "typology": r["typology"].reset_index().to_dict("records"),
                "unscored_rule_alerts": r["unscored"].reset_index().to_dict("records"),
                "misses": r["misses"],
            }
            for n, r in results.items()
        },
    }
    stem.with_suffix(".json").write_text(json.dumps(payload, indent=2, default=str) + "\n")
    n = config.model_alerts_per_day
    md = [
        f"# Alert queue (rules + scorer): {today}",
        "",
        f"- **Queue:** `{config.version}` (`src/amlens/modules/scoring/queue.py`): every rule alert gets "
        f"a risk score + {config.n_reasons} reasons; the model adds {n:,} alerts/day",
        f"- **Model:** `{uri}` (registered version {model_version})",
        f"- **Dataset:** {DATASET_VERSION}",
        "- **Splits:** "
        + ", ".join(f"{s} {SPLITS[s][0]:%b %d} to {SPLITS[s][1]:%b %d}" for s in EVAL_SPLITS),
        f"- **Cost:** no model calls; {seconds}s",
        f"- **Raw numbers:** `{stem.with_suffix('.json').name}`",
        "",
        "## Summary (written after the run)",
        "",
        "_To write by hand: what changed, the headline, honesty notes._",
        "",
    ]
    for name, r in results.items():
        md += [
            f"## {name} ({r['laundering_tx']:,} laundering transactions, "
            f"rules {r['rules_per_day']:,} alerts/day)",
            "",
            to_markdown(r["table"]),
            "",
            f"**Recall by typology:** rules only vs the chosen queue (rules + {n:,} model/day, all worked)",
            "",
            to_markdown(r["typology"]),
            "",
            "**Rule alerts the model can't score** (the account sent nothing in the window):",
            "",
            to_markdown(r["unscored"]),
            "",
        ]
    stem.with_suffix(".md").write_text("\n".join(md))
    return stem.with_suffix(".md")


if __name__ == "__main__":
    main()
