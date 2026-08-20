from __future__ import annotations
from typing import Any, TypedDict

from models.api import ChartConfig, ChatMessage, ColumnInfo, ColumnStats
from models.db import DocumentChunk


class DatasetSchemaInfo(TypedDict):
    """Column schema + per-column statistics — the lightweight, JSONB-backed
    view of a dataset (see models/db/dataset.py's Dataset.column_schema),
    not the full row-level data. Nodes that need actual rows (chart
    validation/data generation) load them on demand via dataset_id instead
    of carrying them through state the whole time."""

    columns: list[ColumnInfo]
    summary: dict[str, ColumnStats]


class AnalysisState(TypedDict):
    """Shared state threaded through every node in the analysis graph
    (services/agent/graph.py). Each node reads whatever fields it needs and
    returns a partial dict of the fields it updates — LangGraph merges that
    into the running state (last-write-wins per key; nothing here needs a
    custom reducer since no field is updated by more than one node in the
    same step).
    """

    # Identifiers — set once at entry, never modified by a node.
    user_id: str
    dataset_id: str
    thread_id: str

    # The question being answered this turn, plus prior turns in the same
    # thread for follow-up context (same shape as
    # gemini.get_contextual_suggestions's recent_chats).
    question: str
    conversation_history: list[ChatMessage]

    # Populated by the retrieve node (services/retrieval_service.py) — may
    # be empty, either because the dataset has no supporting documents or
    # because retrieval hasn't run yet.
    retrieved_chunks: list[DocumentChunk]

    # Fetched once at entry, alongside the identifiers above.
    dataset_schema: DatasetSchemaInfo

    # Populated by the analyze node.
    written_analysis: str

    # Populated by the chart-proposal node — raw, unvalidated chart specs
    # straight from Gemini (plain dicts, since they haven't been checked
    # against the dataset's actual columns yet).
    proposed_chart_configs: list[dict[str, Any]]

    # Populated by the validate node — the charts that passed validation,
    # with their data arrays already computed against the real dataset.
    validated_charts: list[ChartConfig]

    # Populated on a failed validation pass; read by the retry edge to
    # decide whether (and how) to loop back to chart proposal.
    validation_errors: list[str]
    retry_count: int
