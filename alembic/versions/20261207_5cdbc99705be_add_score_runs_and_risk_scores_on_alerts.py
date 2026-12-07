"""add score runs and risk scores on alerts

Revision ID: 5cdbc99705be
Revises: 352f852f8c05
Create Date: 2026-12-07 16:48:01.243662

The scorer (modules/scoring, ADR 0004) writes here:
- score_runs: one row per scoring run, with the model version and QueueConfig used (audit)
- alerts: risk_score, risk_day, risk_reasons and score_run_id on every alert, plus the
  scorer's own alerts (M1_RISK_SCORE), which have no rule run: run_id becomes nullable.
- alerts.rules_version -> detector_version (it now holds rules-v1 OR scorer-v1).
  A RENAME, written by hand: autogenerate would drop and re-add the column (data loss).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5cdbc99705be"
down_revision: str | Sequence[str] | None = "352f852f8c05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "score_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scorer_version", sa.String(length=40), nullable=False),
        sa.Column("features_version", sa.String(length=40), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=20), nullable=False),
        sa.Column("mlflow_run_id", sa.String(length=64), nullable=False),
        sa.Column("queue_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("n_alerts_scored", sa.Integer(), nullable=True),
        sa.Column("n_alerts_unscored", sa.Integer(), nullable=True),
        sa.Column("n_model_alerts", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    # The unique constraint follows the renamed column automatically (Postgres tracks columns by id).
    op.alter_column("alerts", "rules_version", new_column_name="detector_version")
    op.alter_column("alerts", "run_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column("alerts", sa.Column("score_run_id", sa.Uuid(), nullable=True))
    op.add_column("alerts", sa.Column("risk_score", sa.Float(), nullable=True))
    op.add_column("alerts", sa.Column("risk_day", sa.Date(), nullable=True))
    op.add_column("alerts", sa.Column("risk_reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_foreign_key("fk_alerts_score_run_id", "alerts", "score_runs", ["score_run_id"], ["id"])
    op.create_check_constraint("ck_alerts_source", "alerts", "run_id IS NOT NULL OR score_run_id IS NOT NULL")
    op.create_index("ix_alerts_queue", "alerts", ["status", sa.text("risk_score DESC NULLS LAST")])


def downgrade() -> None:
    """Downgrade schema. Model alerts are deleted: they can't exist without a rule run."""
    op.drop_index("ix_alerts_queue", table_name="alerts")
    op.drop_constraint("ck_alerts_source", "alerts", type_="check")
    op.drop_constraint("fk_alerts_score_run_id", "alerts", type_="foreignkey")
    op.execute("DELETE FROM alerts WHERE run_id IS NULL")
    op.drop_column("alerts", "risk_reasons")
    op.drop_column("alerts", "risk_day")
    op.drop_column("alerts", "risk_score")
    op.drop_column("alerts", "score_run_id")
    op.alter_column("alerts", "run_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("alerts", "detector_version", new_column_name="rules_version")
    op.drop_table("score_runs")
