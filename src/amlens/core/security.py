"""Roles. Every permission check (SQL allowlists, agent tools, MCP tools, RAG filters, PII masking)
is decided server-side from the caller's role (CLAUDE.md rule 5). JWT auth comes with F11.
"""

from enum import StrEnum


class Role(StrEnum):
    """The three human roles in the approval chain (L1 -> L2 -> compliance officer)."""

    ANALYST = "analyst"  # L1: works the alert queue, closes clear false positives
    INVESTIGATOR = "investigator"  # L2: investigates escalated alerts, drafts the SAR
    COMPLIANCE_OFFICER = "compliance_officer"  # approves or rejects the SAR
