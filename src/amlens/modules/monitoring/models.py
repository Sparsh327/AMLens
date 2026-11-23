"""Postgres tables for the rules engine: one row per rules run, one row per alert."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from amlens.core.db import Base

# Alerts can be huge for busy accounts (26k transactions in a day for one bank-70 account).
# The alert stores the first MAX_EVIDENCE ids; the full set is re-derivable from the warehouse
# (rule + account + window), and n_transactions always holds the true count.
MAX_EVIDENCE = 1_000

ALERT_STATUSES = ("open", "closed_false_positive", "escalated")


class RuleRun(Base):
    """One execution of the rules engine over a date range (audit: what ran, with which config)."""

    __tablename__ = "rule_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    rules_version: Mapped[str] = mapped_column(String(40))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the full RulesConfig used
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # inclusive
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # exclusive
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    n_candidates: Mapped[int | None] = mapped_column(Integer)
    n_inserted: Mapped[int | None] = mapped_column(Integer)  # new alerts (re-runs skip duplicates)


class Alert(Base):
    """A rule fired for one account over one time window. Humans decide what happens next."""

    __tablename__ = "alerts"
    __table_args__ = (
        # Re-running the same period must not create duplicate alerts (idempotent runs)
        UniqueConstraint(
            "rule_id", "rules_version", "bank_id", "account_number", "window_start", name="uq_alerts_natural"
        ),
        CheckConstraint(f"status IN {ALERT_STATUSES}", name="ck_alerts_status"),
        CheckConstraint("window_end > window_start", name="ck_alerts_window"),
        Index("ix_alerts_account", "bank_id", "account_number"),
        Index("ix_alerts_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_runs.id"))
    rule_id: Mapped[str] = mapped_column(String(40))
    rules_version: Mapped[str] = mapped_column(String(40))
    # The account as the warehouse knows it (source ids kept as given, ADR 0001)
    bank_id: Mapped[int] = mapped_column(Integer)
    account_number: Mapped[str] = mapped_column(String(20))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metric: Mapped[float] = mapped_column(Float)  # a count or ratio, never money
    n_transactions: Mapped[int] = mapped_column(Integer)
    evidence_transaction_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))
    evidence_truncated: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(30), default="open", server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
